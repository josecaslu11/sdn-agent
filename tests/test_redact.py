from sdnctl.redact import MASK, redact

RUNNING_CONFIG = """hostname R1
enable secret 9 $9$abcdefSECRETO
username admin privilege 15 secret 9 $9$xyzOTROSECRETO
snmp-server community publico RO
interface Ethernet0/0
 ip address 10.10.12.1 255.255.255.252
 ip ospf authentication-key 7 0822455D0A16
line vty 0 4
 password 7 060506324F41
"""


def test_hides_secrets():
    out = redact(RUNNING_CONFIG)
    for leaked in ("SECRETO", "OTROSECRETO", "publico", "0822455D0A16", "060506324F41"):
        assert leaked not in out
    assert out.count(MASK) == 5


def test_keeps_useful_lines():
    out = redact(RUNNING_CONFIG)
    assert "hostname R1" in out
    assert "ip address 10.10.12.1 255.255.255.252" in out
    assert "username admin privilege 15 secret" in out
