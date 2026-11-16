"""Replay recorded walks through snmpsim, the way profile tests will."""

import asyncio
from typing import Any

from app.lab.walks import WalkRecord, encode_value, oid_text, render_walk
from pysnmp.hlapi.v3arch import asyncio as hlapi
from pysnmp.proto import rfc1902


async def _walk(agent: Any, oid: str) -> dict[str, Any]:
    engine = hlapi.SnmpEngine()
    try:
        target = await hlapi.UdpTransportTarget.create(
            (agent.host, agent.port), timeout=0.5, retries=0
        )
        found: dict[str, Any] = {}
        async for indication, error_status, _, var_binds in hlapi.walk_cmd(
            engine,
            hlapi.CommunityData(agent.community, mpModel=1),
            target,
            hlapi.ContextData(),
            hlapi.ObjectType(hlapi.ObjectIdentity(oid)),
            lexicographicMode=False,
        ):
            if indication:
                raise OSError(str(indication))
            if error_status:
                raise OSError(error_status.prettyPrint())
            for name, value in var_binds:
                found[oid_text(name)] = value
        return found
    finally:
        engine.close_dispatcher()


async def _walk_until_ready(
    agent: Any, oid: str, attempts: int = 20
) -> dict[str, Any]:
    last_error: Exception | None = None
    for _ in range(attempts):
        try:
            found = await _walk(agent, oid)
        except OSError as exc:
            last_error = exc
        else:
            if found:
                return found
        await asyncio.sleep(0.25)
    raise AssertionError(f"snmpsim did not answer: {last_error}")


async def test_replays_recorded_walk(snmpsim_agent: Any) -> None:
    agent = snmpsim_agent("synthetic.snmprec")

    found = await _walk_until_ready(agent, "1.3.6.1.2.1.1")

    assert found["1.3.6.1.2.1.1.1.0"].prettyPrint() == (
        "MGKK synthetic snmpsim agent"
    )
    assert oid_text(found["1.3.6.1.2.1.1.2.0"]).startswith("1.3.6.1.4.1.9.")
    assert found["1.3.6.1.2.1.1.3.0"].prettyPrint() == "123456"
    assert found["1.3.6.1.2.1.1.5.0"].prettyPrint() == "synthetic-lab"


async def test_rendered_walk_round_trips_through_snmpsim(
    snmpsim_agent: Any, tmp_path: Any
) -> None:
    values = {
        "1.3.6.1.2.1.1.1.0": rfc1902.OctetString("Cisco IOS XE Software"),
        "1.3.6.1.2.1.1.2.0": rfc1902.ObjectIdentifier(
            "1.3.6.1.4.1.9.1.2494"
        ),
        "1.3.6.1.2.1.1.4.0": rfc1902.OctetString("lab|owner"),
        "1.3.6.1.2.1.1.6.0": rfc1902.OctetString(""),
        "1.3.6.1.2.1.1.3.0": rfc1902.TimeTicks(987654),
        "1.3.6.1.2.1.31.1.1.1.6.1": rfc1902.Counter64(2**64 - 1),
        "1.3.6.1.2.1.2.2.1.10.1": rfc1902.Counter32(42),
    }
    records = [
        WalkRecord(oid, *encode_value(value)) for oid, value in values.items()
    ]
    path = tmp_path / "rendered.snmprec"
    path.write_text(
        render_walk(
            records,
            platform="cisco-iosxe",
            catalog_name="cisco-iosxe",
        ),
        encoding="utf-8",
    )

    agent = snmpsim_agent(path)
    found = await _walk_until_ready(agent, "1.3.6.1.2.1")

    assert found["1.3.6.1.2.1.1.1.0"].prettyPrint() == "Cisco IOS XE Software"
    assert oid_text(found["1.3.6.1.2.1.1.2.0"]) == "1.3.6.1.4.1.9.1.2494"
    assert found["1.3.6.1.2.1.1.4.0"].prettyPrint() == "lab|owner"
    assert found["1.3.6.1.2.1.1.6.0"].prettyPrint() == ""
    assert found["1.3.6.1.2.1.1.3.0"].prettyPrint() == "987654"
    assert found["1.3.6.1.2.1.2.2.1.10.1"].prettyPrint() == "42"
    assert found["1.3.6.1.2.1.31.1.1.1.6.1"].prettyPrint() == str(2**64 - 1)
