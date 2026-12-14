"""Minimal SNMP trap receiver for lab Cisco link, stack, and power traps."""

import asyncio
import ipaddress
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from dotenv import load_dotenv
from pysnmp.carrier.asyncio.dgram import udp
from pysnmp.entity import config, engine
from pysnmp.entity.rfc3413 import ntfrcv
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.session import SessionLocal
from app.models import Device
from app.services import alertmanager

logger = logging.getLogger(__name__)

SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
TRAP_OID = "1.3.6.1.6.3.1.1.4.1.0"
IF_DESCR = "1.3.6.1.2.1.2.2.1.2"
IF_INDEX = "1.3.6.1.2.1.2.2.1.1"
LINK_DOWN = "1.3.6.1.6.3.1.1.5.3"
LINK_UP = "1.3.6.1.6.3.1.1.5.4"
STACK_PREFIXES = (
    "1.3.6.1.4.1.9.9.719",
    "1.3.6.1.4.1.9.9.500",
)
POWER_PREFIX = "1.3.6.1.4.1.9.9.13"

TrapProcessor = Callable[["TrapEvent", str], Awaitable[None]]


@dataclass(frozen=True)
class TrapEvent:
    kind: str
    trap_oid: str
    interface: str | None
    description: str


@dataclass(frozen=True)
class _AlertSpec:
    name: str
    severity: str
    summary: str
    resolved: bool = False
    active_for: timedelta | None = None


_SPECS = {
    "link_down": _AlertSpec(
        "TrapLinkDown", "warning", "{device} {interface} link down"
    ),
    "link_up": _AlertSpec(
        "TrapLinkDown", "warning", "{device} {interface} link up", resolved=True
    ),
    "stack": _AlertSpec(
        "TrapStackChange",
        "critical",
        "{device} stack change",
        active_for=timedelta(minutes=5),
    ),
    "power": _AlertSpec(
        "TrapPowerChange",
        "critical",
        "{device} power change",
        active_for=timedelta(minutes=5),
    ),
}


def _value_text(value: Any) -> str:
    pretty = getattr(value, "prettyPrint", None)
    return str(pretty()) if callable(pretty) else str(value)


def parse_varbinds(varbinds: list[tuple[Any, Any]]) -> TrapEvent | None:
    pairs = [(str(oid), _value_text(value)) for oid, value in varbinds]
    trap_oid = next((value for oid, value in pairs if oid == TRAP_OID), None)
    if trap_oid is None:
        return None
    if trap_oid == LINK_DOWN:
        kind = "link_down"
    elif trap_oid == LINK_UP:
        kind = "link_up"
    elif trap_oid.startswith(STACK_PREFIXES):
        kind = "stack"
    elif trap_oid.startswith(POWER_PREFIX):
        kind = "power"
    else:
        return None

    interface = next(
        (value for oid, value in pairs if oid.startswith(IF_DESCR + ".")), None
    )
    if interface is None:
        index = next(
            (value for oid, value in pairs if oid.startswith(IF_INDEX + ".")), None
        )
        interface = f"ifIndex {index}" if index is not None else None
    description = "; ".join(
        f"{oid}={value}" for oid, value in pairs if oid not in {SYS_UPTIME, TRAP_OID}
    )
    return TrapEvent(
        kind=kind,
        trap_oid=trap_oid,
        interface=interface,
        description=description[:1000] or f"trap {trap_oid}",
    )


def _stamp(value: datetime) -> str:
    current = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return current.astimezone(UTC).isoformat().replace("+00:00", "Z")


def build_alert(
    event: TrapEvent,
    device: Device | None,
    source_ip: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    spec = _SPECS.get(event.kind)
    if spec is None:
        return None
    current = now or datetime.now(UTC)
    name = device.name if device is not None else source_ip
    labels = {
        "alertname": spec.name,
        "severity": spec.severity,
        "device": name,
        "source": "snmp_trap",
    }
    if event.interface is not None:
        labels["interface"] = event.interface
    if device is not None:
        labels["device_id"] = str(device.public_id)
        if device.site is not None:
            labels["site"] = device.site.code
        if device.parent is not None:
            labels["parent_device_id"] = str(device.parent.public_id)

    alert: dict[str, Any] = {
        "labels": labels,
        "annotations": {
            "summary": spec.summary.format(
                device=name, interface=event.interface or "interface"
            ),
            "description": event.description,
        },
        "startsAt": _stamp(current),
    }
    if spec.resolved:
        alert["endsAt"] = _stamp(current)
    elif spec.active_for is not None:
        alert["endsAt"] = _stamp(current + spec.active_for)
    return alert


async def _match_device(session: AsyncSession, source_ip: str) -> Device | None:
    try:
        address = ipaddress.ip_address(source_ip)
    except ValueError:
        return None
    return await session.scalar(
        select(Device)
        .where(Device.mgmt_ip == address)
        .options(selectinload(Device.site), selectinload(Device.parent))
    )


async def process_trap(event: TrapEvent, source_ip: str) -> None:
    async with SessionLocal() as session:
        device = await _match_device(session, source_ip)
        alert = build_alert(event, device, source_ip)
    if alert is None:
        return
    try:
        await alertmanager.post_alerts([alert])
    except alertmanager.AlertmanagerError as exc:
        logger.warning("Could not post SNMP trap alert: %s", exc)


class TrapListener:
    def __init__(
        self,
        host: str,
        port: int,
        community: str,
        *,
        processor: TrapProcessor | None = None,
        max_concurrent: int = 20,
    ) -> None:
        self.host = host
        self.port = port
        self.community = community
        self.processor = processor
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._tasks: set[asyncio.Task[None]] = set()
        self._engine = engine.SnmpEngine()

    def _on_trap(
        self,
        _snmp_engine: Any,
        state_reference: Any,
        _context_engine_id: Any,
        _context_name: Any,
        var_binds: list[tuple[Any, Any]],
        _cb_ctx: Any,
    ) -> None:
        event = parse_varbinds(var_binds)
        if event is None:
            return
        source_ip = ""
        info = self._engine.message_dispatcher.get_transport_info(state_reference)
        if info is not None:
            source_ip = str(info[1][0])
        task = asyncio.create_task(self._process(event, source_ip))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _process(self, event: TrapEvent, source_ip: str) -> None:
        async with self._semaphore:
            try:
                if self.processor is not None:
                    await self.processor(event, source_ip)
                else:
                    await process_trap(event, source_ip)
            except Exception as exc:  # noqa: BLE001 - keep the listener running
                logger.warning(
                    "Failed to process trap from %s: %s",
                    source_ip,
                    type(exc).__name__,
                )

    async def start(self) -> None:
        transport = udp.UdpTransport().open_server_mode((self.host, self.port))
        config.add_transport(self._engine, udp.DOMAIN_NAME, transport)
        if self.community:
            config.add_v1_system(self._engine, "mgkk-traps", self.community)
        ntfrcv.NotificationReceiver(self._engine, self._on_trap)
        logger.info("SNMP trap receiver listening on %s:%d (v2c)", self.host, self.port)

    async def serve_forever(self) -> None:
        await self.start()
        try:
            await asyncio.Event().wait()
        finally:
            await self.stop()

    async def stop(self) -> None:
        self._engine.close_dispatcher()
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


async def serve() -> None:
    load_dotenv()
    host = os.getenv("TRAP_HOST", "0.0.0.0")
    port = int(os.getenv("TRAP_PORT", "162"))
    community = os.getenv("TRAP_SNMP_COMMUNITY", "")
    if not community:
        logger.warning("TRAP_SNMP_COMMUNITY is empty; all v2c traps will be dropped")
    listener = TrapListener(host, port, community)
    await listener.serve_forever()


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
