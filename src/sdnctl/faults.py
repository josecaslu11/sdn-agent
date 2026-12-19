"""Fallas del lab para la demo. Herramienta del operador: el agente NO tiene acceso a esto.

    sdnctl fault list
    sdnctl fault break 1     # rompe la red
    sdnctl fault fix 1       # repara con configure replace unix:golden.cfg

Al agente se le da SOLO el síntoma, nunca la causa.
"""
from . import audit
from .changes import restore_golden
from .devices import connect

FAULTS = {
    1: {
        "category": "Interfaz o direccionamiento",
        "description": "En R4, cambia la IP de la LAN (Ethernet0/2) de 172.16.4.1/24 a 172.16.40.1/24. "
                       "VPC6 se queda sin gateway.",
        "routers": {"R4": [
            "interface Ethernet0/2",
            "ip address 172.16.40.1 255.255.255.0",
        ]},
        "symptom": "VPC6 no puede salir de su red",
    },
    2: {
        "category": "Enrutamiento (OSPF)",
        "description": "En R4, cambia el hello-interval de OSPF a 30 s en Ethernet0/0 (hacia R2) y Ethernet0/1 "
                       "(hacia R3). Los timers ya no coinciden y R4 pierde sus vecinos.",
        "routers": {"R4": [
            "interface Ethernet0/0",
            "ip ospf hello-interval 30",
            "interface Ethernet0/1",
            "ip ospf hello-interval 30",
        ]},
        "symptom": "La LAN de R1 perdió conectividad con la LAN de R4",
        "note": "Los vecinos de R4 caen cuando vence el dead timer (unos 40 s).",
    },
    3: {
        "category": "Filtrado (ACL)",
        "description": "En R1, crea la ACL FILTRO-LAN que bloquea ICMP de 172.16.1.0/24 hacia 172.16.4.0/24 "
                       "y la aplica de entrada en Ethernet0/2 (LAN de VPC5).",
        "routers": {"R1": [
            "ip access-list extended FILTRO-LAN",
            "deny icmp 172.16.1.0 0.0.0.255 172.16.4.0 0.0.0.255",
            "permit ip any any",
            "interface Ethernet0/2",
            "ip access-group FILTRO-LAN in",
        ]},
        "symptom": "VPC5 no puede hacer ping a VPC6, pero el enrutamiento parece bien",
    },
}


def get(number: int) -> dict:
    if number not in FAULTS:
        raise KeyError(f"Falla {number} no existe. Opciones: {', '.join(map(str, FAULTS))}")
    return FAULTS[number]


def break_fault(number: int) -> dict:
    fault = get(number)
    for router, commands in fault["routers"].items():
        with connect(router) as conn:
            conn.send_config_set(commands, read_timeout=60)
    audit.log_event("falla_creada", fault=number, routers=list(fault["routers"]))
    return fault


def fix_fault(number: int) -> dict:
    fault = get(number)
    for router in fault["routers"]:
        restore_golden(router)
    audit.log_event("falla_reparada", fault=number, routers=list(fault["routers"]))
    return fault
