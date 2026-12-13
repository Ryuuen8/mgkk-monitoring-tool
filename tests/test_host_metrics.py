import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

from prometheus_client import CollectorRegistry, generate_latest

SCRIPT = (
    Path(__file__).resolve().parents[1] / "deploy" / "host-metrics" / "lhm_exporter.py"
)


def _load_exporter() -> ModuleType:
    if "lhm_exporter" in sys.modules:
        return sys.modules["lhm_exporter"]
    spec = importlib.util.spec_from_file_location("lhm_exporter", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["lhm_exporter"] = module
    spec.loader.exec_module(module)
    return module


exporter = _load_exporter()


def _sensor(
    text: str,
    sensor_type: str,
    value: str,
    raw_value: str,
) -> dict[str, object]:
    return {
        "Text": text,
        "Type": sensor_type,
        "Value": value,
        "RawValue": raw_value,
        "Children": [],
    }


def _payload() -> dict[str, object]:
    return {
        "Text": "Sensor",
        "Children": [
            {
                "Text": "Computer",
                "Children": [
                    {
                        "Text": "AMD Ryzen 5 3600",
                        "HardwareId": "/amdcpu/0",
                        "ImageURL": "images_icon/cpu.png",
                        "Children": [
                            {
                                "Text": "Temperatures",
                                "ImageURL": "images_icon/temperature.png",
                                "Children": [
                                    _sensor(
                                        "Core (Tctl/Tdie)",
                                        "Temperature",
                                        "43.5 °C",
                                        "43.5",
                                    ),
                                    _sensor(
                                        "Absent",
                                        "Temperature",
                                        "",
                                        "",
                                    ),
                                    _sensor(
                                        "Unsupported",
                                        "Temperature",
                                        "0.0 °C",
                                        "0",
                                    ),
                                    _sensor(
                                        "Text",
                                        "Temperature",
                                        "n/a",
                                        "n/a",
                                    ),
                                ],
                            },
                            {
                                "Text": "Load",
                                "ImageURL": "images_icon/load.png",
                                "Children": [
                                    _sensor("CPU Total", "Load", "12.0 %", "12.0")
                                ],
                            },
                        ],
                    },
                    {
                        "Text": "Nuvoton NCT6797D",
                        "HardwareId": "/lpc/nct6797",
                        "ImageURL": "images_icon/chip.png",
                        "Children": [
                            {
                                "Text": "Temperatures",
                                "Children": [
                                    _sensor("System", "Temperature", "34.0 °C", "34.0")
                                ],
                            }
                        ],
                    },
                ],
            }
        ],
    }


def _temperature(
    sensor: str,
    value: float,
    hardware: str = "AMD Ryzen 5 3600",
    hardware_type: str = "Cpu",
) -> object:
    return exporter.Temperature(
        hardware=hardware,
        hardware_type=hardware_type,
        sensor=sensor,
        value=value,
    )


def test_parse_readings_walks_hardware_tree() -> None:
    readings = exporter.parse_readings(json.dumps(_payload()))

    assert [item.sensor for item in readings] == ["Core (Tctl/Tdie)", "System"]
    assert readings[0].hardware == "AMD Ryzen 5 3600"
    assert readings[0].hardware_type == "Cpu"
    assert readings[0].value == 43.5
    assert readings[1].hardware == "Nuvoton NCT6797D"
    assert readings[1].hardware_type == "SuperIO"


def test_parse_readings_accepts_a_mapping() -> None:
    readings = exporter.parse_readings(_payload())

    assert len(readings) == 2


def test_parse_readings_parses_formatted_value_without_raw() -> None:
    payload = {
        "Text": "Computer",
        "Children": [
            {
                "Text": "Intel Core i7",
                "HardwareId": "/intelcpu/0",
                "ImageURL": "images_icon/cpu.png",
                "Children": [
                    {
                        "Text": "CPU Package",
                        "Type": "Temperature",
                        "Value": "55.0 °C",
                        "Children": [],
                    }
                ],
            }
        ],
    }

    readings = exporter.parse_readings(payload)

    assert len(readings) == 1
    assert readings[0].sensor == "CPU Package"
    assert readings[0].value == 55.0


def test_select_cpu_temperature_prefers_package_sensor() -> None:
    readings = (
        _temperature("Core #1", 61.0),
        _temperature("Core Max", 68.0),
        _temperature("CPU Package", 63.0),
        _temperature("System", 40.0, hardware="Nuvoton", hardware_type="SuperIO"),
    )

    selected = exporter.select_cpu_temperature(readings)

    assert selected is not None
    assert selected.sensor == "CPU Package"


def test_select_cpu_temperature_falls_back_to_tctl() -> None:
    readings = (
        _temperature("Core #1", 70.0),
        _temperature("Core (Tctl/Tdie)", 64.0),
    )

    selected = exporter.select_cpu_temperature(readings)

    assert selected is not None
    assert selected.sensor == "Core (Tctl/Tdie)"


def test_select_cpu_temperature_uses_hottest_cpu_sensor() -> None:
    readings = (
        _temperature("Core #1", 55.0),
        _temperature("Core #2", 58.0),
        _temperature("System", 41.0, hardware="Nuvoton", hardware_type="SuperIO"),
    )

    selected = exporter.select_cpu_temperature(readings)

    assert selected is not None
    assert selected.sensor == "Core #2"


def test_select_cpu_temperature_falls_back_to_any_sensor() -> None:
    readings = (
        _temperature("System", 35.0, hardware="Nuvoton", hardware_type="SuperIO"),
    )

    selected = exporter.select_cpu_temperature(readings)

    assert selected is not None
    assert selected.sensor == "System"


def test_select_cpu_temperature_without_sensors_returns_none() -> None:
    assert exporter.select_cpu_temperature(()) is None


class _FakeReader:
    def __init__(self, readings: tuple[object, ...] = ()) -> None:
        self.readings = readings
        self.error: str | None = None

    def read(self) -> tuple[object, ...]:
        if self.error is not None:
            raise exporter.SensorReadError(self.error)
        return self.readings


def test_refresh_publishes_temperature_metrics() -> None:
    reader = _FakeReader(
        (
            _temperature("CPU Package", 62.5),
            _temperature(
                "System",
                34.0,
                hardware="Nuvoton NCT6797D",
                hardware_type="SuperIO",
            ),
        )
    )
    registry = CollectorRegistry()
    exporter_instance = exporter.Exporter(
        reader, registry=registry, hostname="mgkk-pc", addresses=["10.0.0.5"]
    )

    assert exporter_instance.refresh() is True
    text = generate_latest(registry).decode("utf-8")

    assert (
        'host_cpu_temperature_celsius{hardware="AMD Ryzen 5 3600",'
        'hostname="mgkk-pc",sensor="CPU Package"} 62.5'
    ) in text
    assert (
        'host_temperature_celsius{hardware="Nuvoton NCT6797D",'
        'hostname="mgkk-pc",sensor="System"} 34.0'
    ) in text
    assert 'host_hardware_reader_ok{hostname="mgkk-pc"} 1.0' in text
    assert "host_hardware_last_read_timestamp_seconds" in text
    assert 'host_info{hostname="mgkk-pc",ip="10.0.0.5"} 1.0' in text


def test_exporter_publishes_one_identity_series_per_address() -> None:
    registry = CollectorRegistry()
    exporter.Exporter(
        _FakeReader(),
        registry=registry,
        hostname="mgkk-pc",
        addresses=["10.0.0.5", "10.1.0.5"],
    )

    text = generate_latest(registry).decode("utf-8")

    assert text.count("host_info{") == 2
    assert 'host_info{hostname="mgkk-pc",ip="10.0.0.5"} 1.0' in text
    assert 'host_info{hostname="mgkk-pc",ip="10.1.0.5"} 1.0' in text


def test_refresh_marks_reader_unavailable_on_error() -> None:
    reader = _FakeReader()
    reader.error = "LibreHardwareMonitor web server is not reachable"
    registry = CollectorRegistry()
    exporter_instance = exporter.Exporter(
        reader, registry=registry, hostname="mgkk-pc", addresses=["10.0.0.5"]
    )

    assert exporter_instance.refresh() is False
    text = generate_latest(registry).decode("utf-8")

    assert 'host_hardware_reader_ok{hostname="mgkk-pc"} 0.0' in text
    assert "host_cpu_temperature_celsius{" not in text


def test_refresh_drops_sensors_that_disappear() -> None:
    reader = _FakeReader(
        (
            _temperature("CPU Package", 50.0),
            _temperature(
                "System",
                30.0,
                hardware="Nuvoton NCT6797D",
                hardware_type="SuperIO",
            ),
        )
    )
    registry = CollectorRegistry()
    exporter_instance = exporter.Exporter(
        reader, registry=registry, hostname="mgkk-pc", addresses=["10.0.0.5"]
    )

    assert exporter_instance.refresh() is True
    reader.readings = (_temperature("CPU Package", 51.0),)
    assert exporter_instance.refresh() is True
    text = generate_latest(registry).decode("utf-8")

    assert "Nuvoton NCT6797D" not in text
    assert 'sensor="CPU Package"} 51.0' in text
