"""Prometheus exporter for Windows CPU and board temperatures.

Containers cannot read motherboard sensors on Docker Desktop, so this script
runs on the Windows host next to LibreHardwareMonitor. LibreHardwareMonitor
must be running as administrator with its web server enabled (Options >
Remote Web Server > Run); this exporter reads ``http://127.0.0.1:8085/data.json``
and serves the temperatures as Prometheus metrics. LibreHardwareMonitor 0.9.5
removed its WMI provider, so the web server is the supported source.

Usage::

    uv run python deploy/host-metrics/lhm_exporter.py --once
    uv run python deploy/host-metrics/lhm_exporter.py --bind 0.0.0.0 --port 9877

Run ``--once`` first to confirm that readings are available. See
``docs/host-metrics.md`` for the full setup, including the firewall rule that
limits the listening port to the Docker/WSL subnets.
"""

from __future__ import annotations

import argparse
import json
import logging
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from prometheus_client import CollectorRegistry, Gauge, start_http_server

logger = logging.getLogger("lhm_exporter")

DEFAULT_URL = "http://127.0.0.1:8085"
DEFAULT_PORT = 9877
DEFAULT_INTERVAL_SECONDS = 5.0

# Hardware image names used by LibreHardwareMonitor's data.json.
HARDWARE_TYPES = {
    "cpu.png": "Cpu",
    "mainboard.png": "Motherboard",
    "chip.png": "SuperIO",
    "gpu.png": "Gpu",
    "nvidia.png": "GpuNvidia",
    "ati.png": "GpuAmd",
    "intel.png": "GpuIntel",
    "ram.png": "Memory",
    "hdd.png": "Storage",
    "nic.png": "Network",
    "fan.png": "Cooler",
    "power-supply.png": "Psu",
    "battery.png": "Battery",
}

# Aggregate CPU sensors first; per-core sensors are only a fallback.
CPU_TEMPERATURE_MARKERS = ("package", "tctl", "tdie", "average", "max")


@dataclass(frozen=True)
class Temperature:
    """One temperature reading published by LibreHardwareMonitor."""

    hardware: str
    hardware_type: str
    sensor: str
    value: float


class SensorReadError(RuntimeError):
    """LibreHardwareMonitor could not be read."""


def _field(record: Mapping[str, Any], name: str) -> Any:
    """Read a JSON field case-insensitively."""
    wanted = name.casefold()
    for key, value in record.items():
        if str(key).casefold() == wanted:
            return value
    return None


def _as_items(value: Any) -> tuple[Mapping[str, Any], ...]:
    """Normalise a JSON value that may be a scalar or an array."""
    if isinstance(value, Mapping):
        return (value,)
    if isinstance(value, list):
        return tuple(item for item in value if isinstance(item, Mapping))
    return ()


def _temperature_value(node: Mapping[str, Any]) -> float | None:
    """Prefer the unformatted RawValue, then parse the formatted Value."""
    for field in ("RawValue", "Value"):
        raw = _field(node, field)
        if raw is None:
            continue
        text = str(raw).strip().replace(",", ".")
        if not text:
            continue
        try:
            return float(text)
        except ValueError:
            number = "".join(
                character
                for character in text.split(" ")[0]
                if character.isdigit() or character in ".-"
            )
            try:
                return float(number)
            except ValueError:
                continue
    return None


def _hardware_type(image_url: str) -> str:
    name = image_url.rsplit("/", 1)[-1].casefold()
    return HARDWARE_TYPES.get(name, "")


def parse_readings(payload: str | Mapping[str, Any]) -> tuple[Temperature, ...]:
    """Walk the data.json tree and return temperature readings.

    Hardware nodes carry a ``HardwareId``; their temperature sensor children
    carry ``Type: Temperature``. Non-temperature sensors, sensors without a
    value, and implausible values are skipped.
    """
    if isinstance(payload, str):
        try:
            document: Any = json.loads(payload or "{}")
        except json.JSONDecodeError as exc:
            raise SensorReadError(
                f"unexpected sensor payload: {payload[:200]!r}"
            ) from exc
    else:
        document = payload
    if not isinstance(document, Mapping):
        raise SensorReadError("unexpected sensor payload: expected an object")

    readings: list[Temperature] = []

    def walk(node: Mapping[str, Any], hardware: str, hardware_type: str) -> None:
        if _field(node, "HardwareId") is not None:
            hardware = str(_field(node, "Text") or hardware or "unknown hardware")
            hardware_type = _hardware_type(str(_field(node, "ImageURL") or ""))
        sensor_type = str(_field(node, "Type") or "")
        if (
            sensor_type.casefold() == "temperature"
            and hardware
            and (value := _temperature_value(node)) is not None
            # LibreHardwareMonitor reports 0 (or negative) for unsupported
            # sensors, and anything near 150 C is not a live CPU reading.
            and 0 < value < 150
        ):
            sensor = str(_field(node, "Text") or _field(node, "SensorId") or "unknown")
            readings.append(
                Temperature(
                    hardware=hardware,
                    hardware_type=hardware_type,
                    sensor=sensor,
                    value=value,
                )
            )
        for child in _as_items(_field(node, "Children")):
            walk(child, hardware, hardware_type)

    walk(document, "", "")
    return tuple(readings)


def select_cpu_temperature(
    temperatures: Iterable[Temperature],
) -> Temperature | None:
    """Pick one representative CPU temperature.

    Preference order: an aggregate package sensor, a Tctl/Tdie/average/max
    sensor on CPU hardware, the hottest CPU sensor, then the hottest sensor of
    any hardware as a last resort.
    """
    candidates = tuple(temperatures)
    cpu = [item for item in candidates if item.hardware_type.casefold() == "cpu"]
    if not cpu:
        cpu = [
            item
            for item in candidates
            if "cpu" in item.hardware.casefold() or "cpu" in item.sensor.casefold()
        ]
    pool = cpu or list(candidates)
    if not pool:
        return None
    for marker in CPU_TEMPERATURE_MARKERS:
        matches = [item for item in pool if marker in item.sensor.casefold()]
        if matches:
            return max(matches, key=lambda item: item.value)
    return max(pool, key=lambda item: item.value)


def _local_ipv4_addresses() -> list[str]:
    """Return the host's non-loopback IPv4 addresses.

    The UDP ``connect`` sends no packets; it only asks the routing table which
    local address would be used. That catches adapters (Wi-Fi, VPN) that
    ``gethostbyname_ex`` does not list on Windows.
    """
    addresses: set[str] = set()
    try:
        for address in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not address.startswith(("127.", "169.254.")):
                addresses.add(address)
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            address = probe.getsockname()[0]
        if not address.startswith(("127.", "169.254.")):
            addresses.add(address)
    except OSError:
        pass
    return sorted(addresses)


class LhmReader:
    """Read temperatures from LibreHardwareMonitor's web server."""

    def __init__(self, url: str = DEFAULT_URL, timeout: float = 10.0) -> None:
        self._url = url.rstrip("/")
        self._timeout = timeout

    def read(self) -> tuple[Temperature, ...]:
        endpoint = f"{self._url}/data.json"
        try:
            with urllib.request.urlopen(endpoint, timeout=self._timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise SensorReadError(
                "LibreHardwareMonitor web server is not reachable at "
                f"{endpoint}; start LibreHardwareMonitor as administrator and "
                "enable Options > Remote Web Server > Run "
                f"({exc})"
            ) from exc
        return parse_readings(body)


class Exporter:
    """Prometheus metrics backed by an :class:`LhmReader`."""

    def __init__(
        self,
        reader: LhmReader,
        registry: CollectorRegistry | None = None,
        *,
        hostname: str | None = None,
        addresses: Iterable[str] | None = None,
    ) -> None:
        self._reader = reader
        self.registry = registry or CollectorRegistry()
        self._lock = threading.Lock()
        self._hostname = hostname or socket.gethostname()
        self._addresses = tuple(
            addresses if addresses is not None else _local_ipv4_addresses()
        )
        self._temperatures = Gauge(
            "host_temperature_celsius",
            "Temperature reported by a host hardware sensor.",
            ["hostname", "hardware", "sensor"],
            registry=self.registry,
        )
        self._cpu_temperature = Gauge(
            "host_cpu_temperature_celsius",
            "Best available CPU temperature reading.",
            ["hostname", "hardware", "sensor"],
            registry=self.registry,
        )
        self._reader_ok = Gauge(
            "host_hardware_reader_ok",
            "1 when the last LibreHardwareMonitor read succeeded.",
            ["hostname"],
            registry=self.registry,
        )
        self._last_read = Gauge(
            "host_hardware_last_read_timestamp_seconds",
            "Unix time of the last successful LibreHardwareMonitor read.",
            ["hostname"],
            registry=self.registry,
        )
        self._info = Gauge(
            "host_info",
            "Identity of the Windows host that reports these metrics.",
            ["hostname", "ip"],
            registry=self.registry,
        )
        for address in self._addresses or ("",):
            self._info.labels(self._hostname, address).set(1)
        self._reader_ok.labels(self._hostname).set(0)

    def refresh(self) -> bool:
        """Read the sensors once and update all gauges."""
        try:
            temperatures = self._reader.read()
        except SensorReadError as exc:
            logger.warning("sensor read failed: %s", exc)
            self._reader_ok.labels(self._hostname).set(0)
            return False

        cpu_temperature = select_cpu_temperature(temperatures)
        with self._lock:
            self._temperatures.clear()
            for item in temperatures:
                self._temperatures.labels(
                    self._hostname, item.hardware, item.sensor
                ).set(item.value)
            self._cpu_temperature.clear()
            if cpu_temperature is not None:
                self._cpu_temperature.labels(
                    self._hostname,
                    cpu_temperature.hardware,
                    cpu_temperature.sensor,
                ).set(cpu_temperature.value)
            self._reader_ok.labels(self._hostname).set(1)
            self._last_read.labels(self._hostname).set(time.time())
        logger.debug("read %d temperature sensors", len(temperatures))
        return True


def _readings_as_json(
    temperatures: tuple[Temperature, ...],
    cpu_temperature: Temperature | None,
) -> str:
    payload = {
        "cpu_temperature": (
            {
                "hardware": cpu_temperature.hardware,
                "sensor": cpu_temperature.sensor,
                "value": cpu_temperature.value,
            }
            if cpu_temperature is not None
            else None
        ),
        "sensors": [
            {
                "hardware": item.hardware,
                "hardware_type": item.hardware_type,
                "sensor": item.sensor,
                "value": item.value,
            }
            for item in temperatures
        ],
    }
    return json.dumps(payload, indent=2)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--url",
        default=DEFAULT_URL,
        help="LibreHardwareMonitor web server URL (default: %(default)s)",
    )
    parser.add_argument(
        "--bind",
        default="0.0.0.0",
        help="address to listen on (default: %(default)s)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help="port for /metrics (default: %(default)s)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL_SECONDS,
        help="seconds between sensor reads (default: %(default)s)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="web server timeout in seconds (default: %(default)s)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="print current readings as JSON and exit",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        help="log verbosity (default: %(default)s)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    logging.basicConfig(
        level=args.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    reader = LhmReader(url=args.url, timeout=args.timeout)

    if args.once:
        try:
            temperatures = reader.read()
        except SensorReadError as exc:
            logger.error("%s", exc)
            return 1
        print(_readings_as_json(temperatures, select_cpu_temperature(temperatures)))
        return 0

    exporter = Exporter(reader)
    exporter.refresh()
    start_http_server(args.port, addr=args.bind, registry=exporter.registry)
    logger.info("serving host metrics on http://%s:%d/metrics", args.bind, args.port)
    try:
        while True:
            time.sleep(args.interval)
            exporter.refresh()
    except KeyboardInterrupt:
        logger.info("stopping")
        return 0


if __name__ == "__main__":
    sys.exit(main())
