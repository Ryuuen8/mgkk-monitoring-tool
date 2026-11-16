"""Cisco lab startup config grants read-only SSH and restricts management."""

import asyncio

import pytest
from scripts import render_cisco_lab_config, verify_lab


def _lab_env(monkeypatch: pytest.MonkeyPatch) -> None:
    values = {
        "LAB_SNMP_V3_USER": "lab-monitor",
        "LAB_SNMP_V3_AUTH_PASSPHRASE": "auth-passphrase-1",
        "LAB_SNMP_V3_PRIV_PASSPHRASE": "priv-passphrase-1",
        "LAB_CISCO_RESTCONF_USER": "lab-restconf",
        "LAB_CISCO_RESTCONF_PASSWORD": "restconf-password-1",
        "LAB_CISCO_SSH_USER": "lab-ssh",
        "LAB_CISCO_SSH_PASSWORD": "ssh-password-1",
        "LAB_CISCO_SUBNET": "172.31.50.0/24",
        "LAB_TRAP_SNMP_COMMUNITY": "trap-community-1",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def test_rendered_config_uses_read_only_ssh_and_management_acl(
    tmp_path, monkeypatch
) -> None:
    _lab_env(monkeypatch)
    output = tmp_path / "cisco-lab-startup.cfg"
    monkeypatch.setattr(render_cisco_lab_config, "OUTPUT", output)

    render_cisco_lab_config.main()

    rendered = output.read_text(encoding="utf-8")
    assert "username lab-ssh privilege 1 secret ssh-password-1" in rendered
    assert "username lab-restconf privilege 15 secret restconf-password-1" in rendered
    assert "permit 172.31.50.0 0.0.0.255" in rendered
    assert "snmp-server group MGKK v3 priv read MGKK access MGKK-MGMT" in rendered
    assert "ip http access-class MGKK-MGMT" in rendered
    assert "access-class MGKK-MGMT in" in rendered
    assert "__" not in rendered


def test_render_requires_an_ssh_password(monkeypatch) -> None:
    _lab_env(monkeypatch)
    monkeypatch.delenv("LAB_CISCO_SSH_PASSWORD")

    with pytest.raises(ValueError, match="LAB_CISCO_SSH_PASSWORD"):
        render_cisco_lab_config.main()


class _FakeConnection:
    def __init__(self, output: str) -> None:
        self.output = output

    def __enter__(self):
        return self

    def __exit__(self, *exc_info) -> None:
        return None

    def send_command(self, command: str, *, read_timeout: int) -> str:
        assert command == "show privilege"
        assert read_timeout == 20
        return self.output


def test_verify_lab_accepts_only_privilege_one(monkeypatch) -> None:
    _lab_env(monkeypatch)
    monkeypatch.setattr(
        verify_lab,
        "ConnectHandler",
        lambda **kwargs: _FakeConnection("Current privilege level is 1"),
    )

    asyncio.run(verify_lab.verify_cisco_ssh())

    monkeypatch.setattr(
        verify_lab,
        "ConnectHandler",
        lambda **kwargs: _FakeConnection("Current privilege level is 15"),
    )
    with pytest.raises(OSError, match="not privilege 1"):
        asyncio.run(verify_lab.verify_cisco_ssh())

