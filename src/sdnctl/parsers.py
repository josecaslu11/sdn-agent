"""Convierte salidas de IOS en filas para mostrarlas como tablas en la web.

Si una salida no se puede interpretar, las funciones devuelven None y la web muestra el texto original.
"""
import re

_IP = r"\d{1,3}(?:\.\d{1,3}){3}"

# Ethernet0/2   172.16.1.1   YES NVRAM  administratively down down
_INTF = re.compile(
    r"^(?P<iface>\S+)\s+(?P<ip>\S+)\s+(?:YES|NO)\s+\S+\s+"
    r"(?P<status>administratively down|up|down|deleted|reset)\s+(?P<proto>up|down)\s*$",
    re.I,
)

# 3.3.3.3   1   FULL/DR   00:00:33   10.10.13.2   Ethernet0/1   (State puede ser "FULL/  -")
_NBR = re.compile(
    rf"^(?P<nid>{_IP})\s+(?P<pri>\d+)\s+(?P<state>.+?)\s+\d{{1,2}}:\d{{2}}:\d{{2}}\s+"
    rf"(?P<addr>{_IP})\s+(?P<iface>\S+)\s*$"
)


def interfaces(text: str) -> list[dict] | None:
    """show ip interface brief -> [{"iface", "ip", "status"}]. Status: "up" o "down"."""
    if "Interface" not in text or "IP-Address" not in text:
        return None
    rows = []
    for line in text.splitlines():
        m = _INTF.match(line.strip())
        if m:
            status = "up" if m["status"].lower() == "up" else "down"
            rows.append({"iface": m["iface"], "ip": m["ip"], "status": status})
    return rows


def ospf_neighbors(text: str) -> list[dict] | None:
    """show ip ospf neighbor -> [{"neighbor", "pri", "state", "address", "iface"}] (sin Dead Time)."""
    if text.strip().startswith(("Error", "%")):
        return None
    rows = []
    for line in text.splitlines():
        m = _NBR.match(line.strip())
        if m:
            rows.append({"neighbor": m["nid"], "pri": m["pri"], "state": re.sub(r"\s+", "", m["state"]),
                         "address": m["addr"], "iface": m["iface"]})
    if not rows and "Neighbor ID" not in text and text.strip():
        return None
    return rows
