import pytest

from sdnctl import devices
from sdnctl.guard import CommandNotAllowed


class FakeConnection:
    """Conexión Netmiko simulada: registra los comandos que recibe."""

    def __init__(self):
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def send_command(self, cmd, read_timeout=60):
        self.sent.append(cmd)
        return "2.2.2.2  1  FULL/DR  00:00:35  10.10.12.2  Ethernet0/0"


@pytest.fixture
def fake_conn(monkeypatch):
    conn = FakeConnection()
    monkeypatch.setattr(devices, "connect", lambda name: conn)
    return conn


def test_inventory_has_four_routers():
    assert set(devices.load_inventory()) == {"R1", "R2", "R3", "R4"}


def test_run_show_compacts_spaces(fake_conn):
    out = devices.run_show("r1", "  show ip ospf   neighbor ")
    assert "FULL" in out
    assert fake_conn.sent == ["show ip ospf neighbor"]


def test_run_show_keeps_acl_name_case(fake_conn):
    """Los nombres de ACL distinguen mayúsculas en IOS: no se deben pasar a minúsculas."""
    devices.run_show("R1", "show access-lists FILTRO-LAN")
    assert fake_conn.sent == ["show access-lists FILTRO-LAN"]


def test_run_show_blocks_config_before_connecting(fake_conn):
    with pytest.raises(CommandNotAllowed):
        devices.run_show("R1", "configure terminal")
    assert fake_conn.sent == []


def test_unknown_router(fake_conn):
    with pytest.raises(devices.UnknownRouter):
        devices.run_show("R9", "show ip route")
