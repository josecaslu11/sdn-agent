from sdnctl import parsers

BRIEF = """Interface              IP-Address      OK? Method Status                Protocol
Ethernet0/0            10.10.12.2      YES NVRAM  up                    up
Ethernet0/2            unassigned      YES NVRAM  administratively down down
Ethernet0/3            10.99.99.12     YES NVRAM  up                    up
Loopback0              2.2.2.2         YES manual up                    up
"""

NEIGHBORS = """
Neighbor ID     Pri   State           Dead Time   Address         Interface
4.4.4.4           1   FULL/DR         00:00:31    10.10.24.2      Ethernet0/1
1.1.1.1           1   FULL/BDR        00:00:39    10.10.12.1      Ethernet0/0
3.3.3.3           0   FULL/  -        00:00:35    10.10.13.2      Ethernet0/1
"""


def test_interfaces_only_iface_ip_status():
    rows = parsers.interfaces(BRIEF)
    assert rows[0] == {"iface": "Ethernet0/0", "ip": "10.10.12.2", "status": "up"}
    assert rows[1] == {"iface": "Ethernet0/2", "ip": "unassigned", "status": "down"}
    assert len(rows) == 4


def test_ospf_without_dead_time():
    rows = parsers.ospf_neighbors(NEIGHBORS)
    assert rows[0] == {"neighbor": "4.4.4.4", "pri": "1", "state": "FULL/DR",
                       "address": "10.10.24.2", "iface": "Ethernet0/1"}
    assert rows[2]["state"] == "FULL/-"
    assert all("00:00" not in str(r) for r in rows)


def test_no_neighbors_is_empty_list():
    assert parsers.ospf_neighbors("") == []
    assert parsers.ospf_neighbors("Neighbor ID     Pri   State   Dead Time   Address   Interface\n") == []


def test_unparseable_returns_none():
    assert parsers.interfaces("Error: TimeoutError: router no responde") is None
    assert parsers.ospf_neighbors("Error: TimeoutError") is None
