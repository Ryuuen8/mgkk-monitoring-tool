"""Prometheus series contract: names, labels, types and reset handling."""

from app.telemetry import TelemetryCollector, TelemetryStore


def _samples(store: TelemetryStore) -> dict[str, object]:
    return {
        sample.name: sample
        for family in TelemetryCollector(store).collect()
        for sample in family.samples
    }


def _family(store: TelemetryStore, sample_name: str) -> object:
    return next(
        family
        for family in TelemetryCollector(store).collect()
        if any(sample.name == sample_name for sample in family.samples)
    )


def test_interface_and_device_metrics_keep_the_agreed_labels() -> None:
    store = TelemetryStore()
    store.set_interface_counter(
        "interface_in_octets_total", "r1", "Gi0/1", "HQ", 123
    )
    store.set_interface_gauge("interface_oper_status", "r1", "Gi0/1", "HQ", 1)
    store.set_device_gauge("device_cpu_usage_percent", "r1", "HQ", 37)

    samples = _samples(store)

    counter = samples["interface_in_octets_total"]
    assert _family(store, "interface_in_octets_total").type == "counter"  # type: ignore[attr-defined]
    assert counter.labels == {  # type: ignore[attr-defined]
        "device": "r1",
        "interface": "Gi0/1",
        "site": "HQ",
    }
    assert counter.value == 123  # type: ignore[attr-defined]

    gauge = samples["interface_oper_status"]
    assert _family(store, "interface_oper_status").type == "gauge"  # type: ignore[attr-defined]
    assert gauge.labels == {  # type: ignore[attr-defined]
        "device": "r1",
        "interface": "Gi0/1",
        "site": "HQ",
    }

    device = samples["device_cpu_usage_percent"]
    assert device.labels == {"device": "r1", "site": "HQ"}  # type: ignore[attr-defined]
    assert device.value == 37  # type: ignore[attr-defined]


def test_counter_reset_is_exported_as_the_new_absolute_value() -> None:
    store = TelemetryStore()
    store.set_interface_counter(
        "interface_in_octets_total", "r1", "Gi0/1", "HQ", 123_456
    )
    before = _samples(store)["interface_in_octets_total"].value  # type: ignore[attr-defined]

    store.set_interface_counter(
        "interface_in_octets_total", "r1", "Gi0/1", "HQ", 20
    )
    after = _samples(store)["interface_in_octets_total"].value  # type: ignore[attr-defined]

    assert before == 123_456
    assert after == 20


def test_retain_and_remove_drop_stale_series() -> None:
    store = TelemetryStore()
    store.set_interface_counter(
        "interface_in_octets_total", "r1", "Gi0/1", "HQ", 1
    )
    store.set_interface_gauge("interface_speed_bps", "r1", "Gi0/1", "HQ", 1e9)
    store.set_device_gauge("snmp_up", "r1", "HQ", 1)

    store.retain_interfaces("r1", "HQ", {"Gi0/2"})
    counters, gauges, _ = store.snapshot()
    assert counters["interface_in_octets_total"] == {}
    assert gauges["interface_speed_bps"] == {}

    store.set_device_gauge("snmp_up", "r1", "HQ", 1)
    store.remove_device("r1", "HQ")
    _, _, devices = store.snapshot()
    assert devices["snmp_up"] == {}
