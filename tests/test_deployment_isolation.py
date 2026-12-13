"""Compose isolation: only Caddy (and loopback syslog) publishes host ports."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
LAB = yaml.safe_load(
    (ROOT / "deploy" / "docker-compose.lab.yml").read_text(encoding="utf-8")
)


def test_only_proxy_and_loopback_syslog_publish_ports() -> None:
    published = {
        name
        for name, service in COMPOSE["services"].items()
        if service.get("ports")
    }

    assert published == {"caddy", "syslog"}
    for mapping in COMPOSE["services"]["syslog"]["ports"]:
        assert str(mapping).startswith("${SYSLOG_BIND:-127.0.0.1}:")


def test_internal_services_have_no_host_ports() -> None:
    for name in (
        "postgres",
        "redis",
        "prometheus",
        "alertmanager",
        "api",
        "poller-worker",
    ):
        service = COMPOSE["services"][name]
        assert not service.get("ports"), f"{name} must not publish a host port"
        assert "internal" in service["networks"], f"{name} must join internal"


def test_data_and_alerting_services_stay_off_the_edge_network() -> None:
    for name in ("postgres", "redis"):
        assert COMPOSE["services"][name]["networks"] == ["internal"]

    prometheus = COMPOSE["services"]["prometheus"]
    assert prometheus["networks"] == ["internal", "hostmetrics"]
    assert "edge" not in prometheus["networks"]

    alertmanager = COMPOSE["services"]["alertmanager"]
    assert alertmanager["networks"] == ["internal", "egress"]
    assert "edge" not in alertmanager["networks"]


def test_only_prometheus_joins_the_host_metrics_bridge() -> None:
    network = COMPOSE["networks"]["hostmetrics"]
    assert network["driver"] == "bridge"
    assert not network.get("internal")

    attached = {
        name
        for name, service in COMPOSE["services"].items()
        if "hostmetrics" in service.get("networks", [])
    }
    assert attached == {"prometheus"}


def test_internal_network_has_no_default_route() -> None:
    assert COMPOSE["networks"]["internal"]["internal"] is True


def test_caddy_only_joins_the_edge_network() -> None:
    assert COMPOSE["services"]["caddy"]["networks"] == ["edge"]


def test_lab_override_ports_are_loopback_only() -> None:
    for name, service in LAB["services"].items():
        for mapping in service.get("ports", []):
            assert str(mapping).startswith("127.0.0.1:"), (
                f"{name} publishes {mapping} beyond loopback"
            )


def test_caddy_routes_only_to_edge_services() -> None:
    caddyfile = (ROOT / "deploy" / "caddy" / "Caddyfile").read_text(
        encoding="utf-8"
    )

    assert "reverse_proxy api:8000" in caddyfile
    assert "reverse_proxy keycloak:8080" in caddyfile
    assert "reverse_proxy grafana:3000" in caddyfile
    for internal in ("postgres:5432", "redis:6379", "prometheus:9090", "alertmanager:9093"):
        assert internal not in caddyfile
