"""Herramientas que ve Claude (parte de la compañera).

Reglas:
- Las de lectura pasan por devices.run_show() (lista blanca de guard.py) y luego por redact().
- propose_change SOLO registra la propuesta con changes.save_proposal(); nunca toca un router.
- Los argumentos se validan antes de construir cualquier comando.
- Los errores vuelven a Claude como texto (is_error), para que pueda corregirse.
"""
import asyncio
import ipaddress
import re

from claude_agent_sdk import create_sdk_mcp_server, tool

from . import changes, devices
from .guard import CommandNotAllowed
from .redact import redact

SERVER_NAME = "sdnctl"
MAX_OUTPUT_CHARS = 8000

_INTERFACE = re.compile(r"^[A-Za-z]+\d+(?:/\d+)*(?:\.\d+)?$")
_SECTION = re.compile(r"^[A-Za-z][A-Za-z0-9 ./\-]{0,60}$")


class ToolInputError(Exception):
    pass


def _text(text: str, is_error: bool = False) -> dict:
    result = {"content": [{"type": "text", "text": text}]}
    if is_error:
        result["is_error"] = True
    return result


def _clip(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n... [salida recortada a {MAX_OUTPUT_CHARS} caracteres]"


def _read(router: str, command: str) -> dict:
    """Ejecuta un comando de solo lectura. Corre en un hilo: Netmiko es bloqueante."""
    try:
        output = devices.run_show(router, command)
    except (CommandNotAllowed, devices.UnknownRouter, ToolInputError) as exc:
        return _text(str(exc), is_error=True)
    except Exception as exc:  # SSH caído, vault sin llave, etc.
        return _text(f"Error al consultar {router}: {type(exc).__name__}: {exc}", is_error=True)
    return _text(_clip(redact(output)))


async def _read_async(router: str, command: str) -> dict:
    return await asyncio.to_thread(_read, router, command)


def _ip(value: str, field: str) -> str:
    try:
        return str(ipaddress.ip_address(value))
    except ValueError as exc:
        raise ToolInputError(f"'{field}' no es una IP válida: {value}") from exc


def _interface(value: str) -> str:
    if not _INTERFACE.match(value.strip()):
        raise ToolInputError(f"Nombre de interfaz no válido: {value}")
    return value.strip()


def _schema(**props) -> dict:
    return {
        "type": "object",
        "properties": {name: {"type": kind} for name, kind in props.items()},
        "required": list(props),
    }


# ---------------------------------------------------------------- lectura

@tool("show_interfaces", "Estado de las interfaces del router (show ip interface brief).",
      _schema(router="string"))
async def show_interfaces(args: dict) -> dict:
    return await _read_async(args["router"], "show ip interface brief")


@tool("show_ip_route", "Tabla de ruteo IP del router (show ip route).", _schema(router="string"))
async def show_ip_route(args: dict) -> dict:
    return await _read_async(args["router"], "show ip route")


@tool("show_ospf_neighbors", "Vecinos OSPF del router (show ip ospf neighbor).",
      _schema(router="string"))
async def show_ospf_neighbors(args: dict) -> dict:
    return await _read_async(args["router"], "show ip ospf neighbor")


@tool("show_ospf_interface", "Detalle OSPF de una interfaz (show ip ospf interface <if>).",
      _schema(router="string", interface="string"))
async def show_ospf_interface(args: dict) -> dict:
    try:
        iface = _interface(args["interface"])
    except ToolInputError as exc:
        return _text(str(exc), is_error=True)
    return await _read_async(args["router"], f"show ip ospf interface {iface}")


@tool("show_access_lists", "Listas de acceso del router (show access-lists).",
      _schema(router="string"))
async def show_access_lists(args: dict) -> dict:
    return await _read_async(args["router"], "show access-lists")


@tool("show_running_section", "Una sección de la configuración en ejecución (show running-config | section <x>).",
      _schema(router="string", section="string"))
async def show_running_section(args: dict) -> dict:
    section = args["section"].strip()
    if not _SECTION.match(section):
        return _text(f"Sección no válida: {section}", is_error=True)
    if section.lower().startswith("interface "):
        command = f"show running-config {section}"
    else:
        command = f"show running-config | section {section}"
    return await _read_async(args["router"], command)


@tool("ping", "Ping desde el router a una IP, opcionalmente con una interfaz de origen.",
      _schema(router="string", target="string", source="string"))
async def ping(args: dict) -> dict:
    try:
        target = _ip(args["target"], "target")
        source = args.get("source")
        command = f"ping {target}"
        if source:
            command += f" source {_interface(source)}"
    except ToolInputError as exc:
        return _text(str(exc), is_error=True)
    return await _read_async(args["router"], command)


@tool("traceroute", "Traceroute desde el router a una IP.", _schema(router="string", target="string"))
async def traceroute(args: dict) -> dict:
    try:
        target = _ip(args["target"], "target")
    except ToolInputError as exc:
        return _text(str(exc), is_error=True)
    return await _read_async(args["router"], f"traceroute {target}")


# ---------------------------------------------------------------- propuesta

@tool("propose_change",
      "Registra una propuesta de corrección para aprobación humana. NO aplica nada en el router. "
      "commands: comandos de configuración exactos, SIN configure terminal ni end (el sistema entra "
      "solo al modo de configuración); checks: lista de {router, command, expect, absent?} donde "
      "command es show/ping/traceroute, expect es una regex que debe aparecer en la salida y absent "
      "(opcional) una regex que NO debe aparecer. No uses lookarounds como (?!...).",
      {
          "type": "object",
          "properties": {
              "router": {"type": "string"},
              "commands": {"type": "array", "items": {"type": "string"}},
              "reason": {"type": "string"},
              "checks": {"type": "array", "items": {
                  "type": "object",
                  "properties": {
                      "router": {"type": "string"},
                      "command": {"type": "string"},
                      "expect": {"type": "string"},
                      "absent": {"type": "string"},
                  },
                  "required": ["router", "command", "expect"],
              }},
          },
          "required": ["router", "commands", "reason"],
      })
async def propose_change(args: dict) -> dict:
    try:
        p = await asyncio.to_thread(
            changes.save_proposal,
            router=args["router"],
            commands=args["commands"],
            reason=args["reason"],
            checks=args.get("checks") or [],
            author="agente",
        )
    except (changes.ChangeError, devices.UnknownRouter) as exc:
        return _text(f"Propuesta rechazada: {exc}. Propón otra corrección válida.", is_error=True)
    return _text(f"Propuesta {p['id']} registrada. Espera aprobación humana.")


READ_TOOLS = [
    show_interfaces, show_ip_route, show_ospf_neighbors, show_ospf_interface,
    show_access_lists, show_running_section, ping, traceroute,
]
ALL_TOOLS = READ_TOOLS + [propose_change]

SERVER = create_sdk_mcp_server(name=SERVER_NAME, version="0.1.0", tools=ALL_TOOLS)
ALLOWED_TOOL_NAMES = [f"mcp__{SERVER_NAME}__{t.name}" for t in ALL_TOOLS]
