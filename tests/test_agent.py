"""Pruebas del agente sin lab ni API: herramientas, redacción, propuestas y opciones del SDK."""
import asyncio
import json

import pytest

from sdnctl import agent, audit, changes, devices, tools

SECRET_OUTPUT = """hostname R4
username admin privilege 15 secret 9 $9$FAKE-TEST-HASH
enable secret 9 $9$FAKE-TEST-HASH
interface Ethernet0/2
 ip address 172.16.4.1 255.255.255.0
"""


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(changes, "PROPOSALS_DIR", tmp_path / "proposals")
    monkeypatch.setattr(changes, "BACKUPS_DIR", tmp_path / "backups")
    calls = []

    def fake_run_show(router, command):
        calls.append((router, command))
        return SECRET_OUTPUT

    monkeypatch.setattr(devices, "run_show", fake_run_show)
    return calls


def call(tool, args):
    return asyncio.run(tool.handler(args))


def texto(result):
    return result["content"][0]["text"]


# ---------------------------------------------------------------- lectura y redacción

def test_salida_de_lectura_no_expone_secretos(isolated):
    result = call(tools.show_running_section, {"router": "R4", "section": "interface Ethernet0/2"})
    assert "FAKE-TEST-HASH" not in texto(result)  # el hash nunca sale
    assert "<REDACTED>" in texto(result)
    assert isolated == [("R4", "show running-config interface Ethernet0/2")]


def test_interfaz_con_inyeccion_no_llega_al_router(isolated):
    result = call(tools.show_ospf_interface, {"router": "R1", "interface": "e0/2; reload"})
    assert result.get("is_error")
    assert isolated == []


def test_ping_valida_la_ip_antes_de_ejecutar(isolated):
    result = call(tools.ping, {"router": "R1", "target": "172.16.4.10; write"})
    assert result.get("is_error")
    assert isolated == []


def test_ping_con_origen_construye_el_comando(isolated):
    call(tools.ping, {"router": "R1", "target": "172.16.4.10", "source": "Ethernet0/2"})
    assert isolated == [("R1", "ping 172.16.4.10 source Ethernet0/2")]


def test_error_de_lista_blanca_vuelve_como_texto(monkeypatch):
    def boom(router, command):
        raise devices.UnknownRouter("Router desconocido: R9")
    monkeypatch.setattr(devices, "run_show", boom)
    result = call(tools.show_interfaces, {"router": "R9"})
    assert result.get("is_error")
    assert "R9" in texto(result)


# ---------------------------------------------------------------- propuestas

def test_propose_change_registra_pero_no_aplica(isolated):
    result = call(tools.propose_change, {
        "router": "R1",
        "commands": ["interface Ethernet0/2", "no ip access-group FILTRO-LAN in"],
        "reason": "La ACL bloquea ICMP hacia 172.16.4.0/24",
        "checks": [{"router": "R1", "command": "ping 172.16.4.10 source Ethernet0/2",
                    "expect": "Success rate is [1-9]"}],
    })
    assert not result.get("is_error")
    pid = texto(result).split()[1]
    p = json.loads((changes.PROPOSALS_DIR / f"{pid}.json").read_text())
    assert p["status"] == changes.PENDING
    assert p["author"] == "agente"
    assert isolated == []  # ningún comando llegó al router


def test_propose_change_rechaza_comando_prohibido(isolated):
    result = call(tools.propose_change, {
        "router": "R1",
        "commands": ["interface Ethernet0/3", "shutdown"],
        "reason": "prueba",
    })
    assert result.get("is_error")
    assert not changes.PROPOSALS_DIR.exists() or not list(changes.PROPOSALS_DIR.glob("*.json"))


def test_propose_change_rechaza_reload(isolated):
    result = call(tools.propose_change, {"router": "R1", "commands": ["reload"], "reason": "x"})
    assert result.get("is_error")


# ---------------------------------------------------------------- opciones del agente

def test_opciones_sin_herramientas_integradas():
    options = agent.build_options(model="haiku")
    assert options.tools == []
    for name in ["Bash", "Read", "Write", "Edit", "WebFetch", "WebSearch"]:
        assert name in options.disallowed_tools
    assert "mcp__sdnctl__propose_change" in options.allowed_tools
    assert "mcp__sdnctl__show_running_section" in options.allowed_tools


def test_el_agente_no_tiene_herramienta_de_escritura():
    names = {t.name for t in tools.ALL_TOOLS}
    assert "run_show" not in names
    assert names == {"show_interfaces", "show_ip_route", "show_ospf_neighbors", "show_ospf_interface",
                     "show_access_lists", "show_running_section", "ping", "traceroute", "propose_change"}


def test_hook_registra_la_herramienta_en_bitacora(tmp_path):
    entry_input = {"tool_name": "mcp__sdnctl__ping", "tool_input": {"router": "R1", "target": "1.1.1.1"}}
    result = asyncio.run(agent.log_tool_use(entry_input, "tu-1", None))
    assert result == {}
    evento = json.loads(audit.AUDIT_FILE.read_text().splitlines()[-1])
    assert evento["action"] == "herramienta_agente"
    assert evento["tool"] == "mcp__sdnctl__ping"


def test_el_prompt_del_sistema_se_carga():
    assert "propose_change" in agent.load_system_prompt()
