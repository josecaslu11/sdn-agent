"""Southbound: conexión SSH a los routers con Netmiko.

- run_show() es la ÚNICA puerta de lectura que usa el agente: pasa por la lista blanca.
- La escritura (aplicar cambios, respaldos, rollback) vive en changes.py, nunca aquí.
"""
import yaml

from . import ROOT
from .guard import check_command
from .vault import load_credentials

INVENTORY_FILE = ROOT / "inventory" / "devices.yaml"


class UnknownRouter(Exception):
    pass


def load_inventory() -> dict:
    data = yaml.safe_load(INVENTORY_FILE.read_text())
    defaults = data.get("defaults", {})
    return {name: {**defaults, **cfg} for name, cfg in data["routers"].items()}


def _router(name: str) -> dict:
    inventory = load_inventory()
    key = name.upper()
    if key not in inventory:
        raise UnknownRouter(f"Router desconocido: {name}. Disponibles: {', '.join(inventory)}")
    return inventory[key]


def connect(name: str):
    """Abre una conexión Netmiko al router (la cierra quien la usa: `with connect(...) as conn`)."""
    from netmiko import ConnectHandler  # import local: los tests no necesitan Netmiko

    creds = load_credentials()
    cfg = _router(name)
    return ConnectHandler(
        device_type=cfg["device_type"],
        host=cfg["host"],
        port=cfg["port"],
        username=creds["username"],
        password=creds["password"],
        secret=creds.get("secret", ""),
        fast_cli=False,          # IOL responde lento; evita salidas cortadas
        conn_timeout=15,
    )


def run_show(router: str, command: str) -> str:
    """Ejecuta un comando de solo lectura validado por la lista blanca."""
    cmd = check_command(command)
    _router(router)  # valida que el router exista
    with connect(router) as conn:
        return conn.send_command(cmd, read_timeout=60)
