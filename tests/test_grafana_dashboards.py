import json
from pathlib import Path

DASHBOARD_DIR = Path(__file__).resolve().parents[1] / "deploy" / "grafana" / "dashboards"

REQUIRED_PANELS = {
    "router-health.json": {
        "Availability",
        "CPU %",
        "Memory %",
        "Interface traffic (Mbps)",
        "Interface utilization %",
        "Packet loss %",
        "Errors and discards",
        "Temperature",
    },
    "switch-health.json": {
        "Ports up / total",
        "Port and admin status (admin 1=up 2=down, oper 1=up 2=down)",
        "Per-port traffic",
        "Per-port utilization %",
        "Errors",
        "CRC errors",
        "Discards",
        "Port speed",
        "Hardware health (fan/PSU 1 ok, 0 alert, -1 n/a · temperature °C)",
    },
    "host-health.json": {
        "CPU temperature",
        "CPU temperature history",
        "All temperature sensors",
        "Exporter status",
        "Last successful read",
    },
}


def _load(name: str) -> dict:
    return json.loads((DASHBOARD_DIR / name).read_text(encoding="utf-8"))


def test_every_dashboard_is_valid_json() -> None:
    for path in DASHBOARD_DIR.glob("*.json"):
        body = json.loads(path.read_text(encoding="utf-8"))
        assert body["title"]
        assert body["uid"].startswith("mgkk-")
        variables = {item["name"] for item in body["templating"]["list"]}
        assert "datasource" in variables
        if path.name != "host-health.json":
            assert "device" in variables


def test_required_dashboards_have_required_panels() -> None:
    for name, titles in REQUIRED_PANELS.items():
        body = _load(name)
        panels = {panel["title"]: panel for panel in body["panels"]}
        assert titles <= set(panels)
        for title in titles:
            targets = panels[title]["targets"]
            assert targets, title
            for target in targets:
                assert target["expr"].strip(), title
                assert "${datasource}" == panels[title]["datasource"]["uid"]


def test_switch_dashboard_table_queries_are_instant() -> None:
    body = _load("switch-health.json")
    panel = next(
        panel for panel in body["panels"] if panel["type"] == "table"
    )
    assert panel["targets"]
    assert all(target["instant"] is True for target in panel["targets"])
