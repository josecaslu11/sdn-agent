import pytest

from sdnctl.guard import CommandNotAllowed, check_command


@pytest.mark.parametrize("cmd", [
    "show ip ospf neighbor",
    "  SHOW   ip route ",
    "ping 172.16.4.10",
    "traceroute 172.16.4.10",
    "show running-config | section router ospf",
])
def test_allows_read_only(cmd):
    assert check_command(cmd)


@pytest.mark.parametrize("cmd", [
    "configure terminal",
    "reload",
    "write memory",
    "copy running-config startup-config",
    "debug ip ospf events",
    "clear ip ospf process",
    "show ip route\nconfigure terminal",
    "show run | include username ; reload",
])
def test_blocks_dangerous(cmd):
    with pytest.raises(CommandNotAllowed):
        check_command(cmd)


def test_keeps_original_case():
    assert check_command("show access-lists  FILTRO-LAN") == "show access-lists FILTRO-LAN"


def test_uppercase_forbidden_words_still_blocked():
    with pytest.raises(CommandNotAllowed):
        check_command("SHOW run | include USERNAME")
