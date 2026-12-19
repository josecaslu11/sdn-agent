"""Pruebas de la interfaz web. Sin lab ni API: routers, agente y cambios están simulados."""
import json

import pytest
from fastapi.testclient import TestClient

from sdnctl import agent, audit, auth, changes, costs, devices, faults, web

PASSWORD = "contraseña-de-prueba-larga"
SECRET_CONFIG = "username admin secret 9 $9$HASHSECRETO\nhostname R1"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(auth, "SESSION_FILE", tmp_path / "session.json")
    monkeypatch.setattr(audit, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(changes, "PROPOSALS_DIR", tmp_path / "proposals")
    monkeypatch.setattr(web, "DIAGNOSES_DIR", tmp_path / "diagnoses")
    monkeypatch.setattr(costs, "COSTS_FILE", tmp_path / "costs.jsonl")
    monkeypatch.setattr(devices, "run_show", lambda router, command: SECRET_CONFIG)
    auth.create_user("ana", PASSWORD)
    return tmp_path


@pytest.fixture
def client(env):
    return TestClient(web.app)


def login(client):
    return client.post("/login", data={"username": "ana", "password": PASSWORD}, follow_redirects=False)


def test_sin_sesion_redirige_a_login(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


def test_login_incorrecto_muestra_error(client):
    r = client.post("/login", data={"username": "ana", "password": "mal-password-largo"})
    assert r.status_code == 200
    assert "incorrectos" in r.text


def test_login_correcto_redirige_y_queda_en_bitacora(client, env):
    r = login(client)
    assert r.status_code == 303
    assert r.headers["location"] == "/"
    acciones = [line for line in audit.AUDIT_FILE.read_text().splitlines() if "web_login" in line]
    assert acciones


def test_estado_no_muestra_secretos(client):
    login(client)
    r = client.get("/")
    assert r.status_code == 200
    assert "HASHSECRETO" not in r.text
    assert "REDACTED" in r.text


def test_diagnostico_envia_solo_el_sintoma(client, monkeypatch):
    recibido = {}

    async def fake_ask(message, session_id=None, model=None, **kw):
        recibido["message"], recibido["session_id"] = message, session_id
        return {"text": "Causa: interfaz con IP incorrecta.\nenable secret 9 $9$OTRO", "session_id": "s1"}

    monkeypatch.setattr(agent, "ask", fake_ask)
    login(client)
    r = client.post("/diagnostico", data={"symptom": "VPC6 no puede salir de su red"})
    assert r.status_code == 200
    assert recibido == {"message": "VPC6 no puede salir de su red", "session_id": None}
    assert "Causa: interfaz con IP incorrecta" in r.text
    assert "$9$OTRO" not in r.text


def test_aprobar_usa_el_usuario_de_la_sesion(client, monkeypatch):
    llamadas = []

    def fake_approve(pid, user=None):
        llamadas.append((pid, user))
        return {"status": changes.VERIFIED}

    monkeypatch.setattr(changes, "approve", fake_approve)
    login(client)
    r = client.post("/propuestas/20261218-000000-abcd/approve", follow_redirects=False)
    assert r.status_code == 303
    assert llamadas == [("20261218-000000-abcd", "ana")]


def test_propuestas_lista_las_pendientes(client, env):
    changes.PROPOSALS_DIR.mkdir(parents=True, exist_ok=True)
    (changes.PROPOSALS_DIR / "p1.json").write_text(
        '{"id":"p1","router":"R4","status":"pendiente","author":"agente","reason":"Causa",'
        '"commands":["interface Ethernet0/2","ip address 172.16.4.1 255.255.255.0"],'
        '"created_at":"2026-12-18T00:00:00+00:00"}'
    )
    login(client)
    r = client.get("/propuestas")
    assert r.status_code == 200
    assert "p1" in r.text
    assert "Aprobar" in r.text


def test_bitacora_responde(client):
    login(client)
    r = client.get("/bitacora")
    assert r.status_code == 200


def test_logout_cierra_la_sesion(client):
    login(client)
    client.post("/logout", follow_redirects=False)
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


def test_fallas_lista_las_tres(client):
    login(client)
    r = client.get("/fallas")
    assert r.status_code == 200
    assert "VPC6 no puede salir de su red" in r.text
    assert "Romper" in r.text
    assert "Descripción" in r.text and "Síntomas" in r.text
    assert "Orden de la prueba" not in r.text
    assert "172.16.40.1/24" in r.text and "hello-interval" in r.text and "FILTRO-LAN" in r.text


def test_romper_falla_llama_a_faults(client, monkeypatch):
    llamadas = []
    monkeypatch.setattr(faults, "break_fault", lambda n: llamadas.append(n) or {})
    login(client)
    r = client.post("/fallas/3/break", follow_redirects=False)
    assert r.status_code == 303
    assert llamadas == [3]


def test_restaurar_falla_llama_a_faults(client, monkeypatch):
    llamadas = []
    monkeypatch.setattr(faults, "fix_fault", lambda n: llamadas.append(n) or {})
    login(client)
    client.post("/fallas/2/fix", follow_redirects=False)
    assert llamadas == [2]


def test_falla_inexistente_no_hace_nada(client, monkeypatch):
    llamadas = []
    monkeypatch.setattr(faults, "break_fault", lambda n: llamadas.append(n) or {})
    login(client)
    client.post("/fallas/9/break", follow_redirects=False)
    assert llamadas == []


def test_detalle_muestra_las_verificaciones(client, env):
    changes.PROPOSALS_DIR.mkdir(parents=True, exist_ok=True)
    (changes.PROPOSALS_DIR / "p9.json").write_text(
        '{"id":"p9","router":"R1","status":"fallo_verificacion","author":"agente","reason":"Causa",'
        '"commands":["interface Ethernet0/0","shutdown"],"created_at":"2026-12-18T00:00:00+00:00",'
        '"checks":[{"router":"R1","command":"ping 172.16.4.10","expect":"Success rate is [1-9]"}],'
        '"check_results":[{"router":"R1","command":"ping 172.16.4.10","expect":"Success rate is [1-9]",'
        '"passed":false,"output":"Success rate is 0 percent"}],'
        '"history":[{"ts":"2026-12-18T00:01:00+00:00","event":"aprobada","user":"ana"}]}'
    )
    login(client)
    r = client.get("/propuestas/p9")
    assert r.status_code == 200
    assert "Success rate is 0 percent" in r.text
    assert "FALLÓ" in r.text
    assert "Revertir" in r.text


def test_aprobar_pide_confirmacion_y_muestra_indicador(client):
    login(client)
    r = client.get("/login")
    assert 'id="busy"' in r.text
    assert "Procesando" in r.text


# ---------------------------------------------------------------- diagnóstico con propuesta en la misma página

def _diagnose_creating_proposal(monkeypatch, calls):
    async def fake_ask(message, session_id=None, model=None, **kw):
        calls.append(message)
        changes.save_proposal("R1", ["interface Ethernet0/2", "no shutdown"], "e0/2 apagada",
                              [{"router": "R1", "command": "show ip interface brief", "expect": "up"}],
                              author="agente")
        return {"text": "Causa: R1 e0/2 está apagada.", "session_id": "sess-1"}
    monkeypatch.setattr(agent, "ask", fake_ask)


def test_diagnostico_muestra_la_propuesta_con_botones(client, monkeypatch):
    calls = []
    _diagnose_creating_proposal(monkeypatch, calls)
    login(client)
    r = client.post("/diagnostico", data={"symptom": "VPC5 no se comunica"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/diagnostico/")
    page = client.get(r.headers["location"])
    assert "Causa: R1 e0/2 está apagada." in page.text
    assert "no shutdown" in page.text
    assert "Aprobar y aplicar" in page.text and "Rechazar" in page.text
    assert f'name="next" value="{r.headers["location"]}"' in page.text


def test_recargar_el_diagnostico_no_vuelve_a_llamar_al_agente(client, monkeypatch):
    calls = []
    _diagnose_creating_proposal(monkeypatch, calls)
    login(client)
    r = client.post("/diagnostico", data={"symptom": "VPC5 no se comunica"}, follow_redirects=False)
    client.get(r.headers["location"])
    client.get(r.headers["location"])
    assert calls == ["VPC5 no se comunica"]


def test_aprobar_desde_el_diagnostico_regresa_al_diagnostico(client, monkeypatch):
    calls = []
    _diagnose_creating_proposal(monkeypatch, calls)
    login(client)
    diag_url = client.post("/diagnostico", data={"symptom": "x"}, follow_redirects=False).headers["location"]
    pid = changes.list_proposals()[0]["id"]

    def fake_approve(pid, user=None):
        p = changes.load_proposal(pid)
        p["status"] = changes.VERIFIED
        changes._save(p)
        return p

    monkeypatch.setattr(changes, "approve", fake_approve)
    r = client.post(f"/propuestas/{pid}/approve", data={"next": diag_url}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(diag_url + "?msg=")
    page = client.get(r.headers["location"])
    assert "verificado" in page.text
    assert "Revertir al respaldo" in page.text


@pytest.mark.parametrize("bad", ["https://evil.example", "//evil.example", "/bitacora", "/diagnostico/../x"])
def test_next_no_permite_redirecciones_externas(client, monkeypatch, bad):
    monkeypatch.setattr(changes, "reject", lambda pid, user=None, note="": {"status": changes.REJECTED})
    login(client)
    r = client.post("/propuestas/p1/reject", data={"next": bad}, follow_redirects=False)
    assert r.headers["location"].startswith("/propuestas")


def test_diagnostico_inexistente(client):
    login(client)
    r = client.get("/diagnostico/20990101-000000-ffff", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/diagnostico?msg=")


# ---------------------------------------------------------------- chat con el agente

def _start(client, monkeypatch, replies):
    """Inicia una conversación; `replies` es una lista de funciones (message, session_id) -> dict."""
    seen = []

    async def fake_ask(message, session_id=None, model=None, **kw):
        seen.append((message, session_id))
        return replies.pop(0)(message, session_id)

    monkeypatch.setattr(agent, "ask", fake_ask)
    login(client)
    url = client.post("/diagnostico", data={"symptom": "VPC5 no se comunica"}, follow_redirects=False).headers["location"]
    return url, seen


def test_chat_continua_la_misma_sesion(client, monkeypatch):
    url, seen = _start(client, monkeypatch, [
        lambda m, s: {"text": "Primera respuesta", "session_id": "sess-A"},
        lambda m, s: {"text": "Descarté OSPF porque R1 tiene 2 vecinos FULL.", "session_id": "sess-A"},
    ])
    r = client.post(url + "/mensaje", data={"text": "¿Por qué descartaste OSPF?"}, follow_redirects=False)
    assert r.headers["location"] == url
    page = client.get(url).text
    assert seen[1] == ("¿Por qué descartaste OSPF?", "sess-A")
    assert "Primera respuesta" in page and "¿Por qué descartaste OSPF?" in page
    assert "2 vecinos FULL" in page


def test_chat_propuesta_en_un_mensaje_de_seguimiento(client, monkeypatch):
    def second(m, s):
        changes.save_proposal("R3", ["interface Ethernet0/0", "no shutdown"], "R3 e0/0 apagada", [], author="agente")
        return {"text": "Encontré R3 e0/0 apagada.", "session_id": "sess-A"}

    url, _ = _start(client, monkeypatch, [
        lambda m, s: {"text": "No veo nada en R1.", "session_id": "sess-A"},
        second,
    ])
    client.post(url + "/mensaje", data={"text": "Revisa R3"})
    page = client.get(url).text
    assert "R3 e0/0 apagada" in page and "Aprobar y aplicar" in page
    assert f'name="next" value="{url}"' in page


def test_chat_si_no_se_puede_retomar_reenvia_el_historial(client, monkeypatch):
    def fails(m, s):
        raise RuntimeError("No conversation found")

    def fresh(m, s):
        assert s is None and "Resumen de los últimos mensajes" in m and "Revisa R3" in m
        return {"text": "Sigo con el contexto.", "session_id": "sess-B"}

    url, seen = _start(client, monkeypatch, [
        lambda m, s: {"text": "Primera", "session_id": "sess-A"}, fails, fresh,
    ])
    client.post(url + "/mensaje", data={"text": "Revisa R3"})
    assert "Sigo con el contexto." in client.get(url).text
    assert json.loads((web.DIAGNOSES_DIR / (url.rsplit("/", 1)[1] + ".json")).read_text())["session_id"] == "sess-B"


def test_chat_error_del_agente_se_muestra(client, monkeypatch):
    def boom(m, s):
        raise RuntimeError("se acabó el límite")
    url, _ = _start(client, monkeypatch, [lambda m, s: {"text": "ok", "session_id": None}, boom])
    client.post(url + "/mensaje", data={"text": "hola"})
    assert "se acabó el límite" in client.get(url).text


def test_chat_requiere_sesion(client):
    r = client.post("/diagnostico/20261219-000000-abcd/mensaje", data={"text": "hola"}, follow_redirects=False)
    assert r.headers["location"] == "/login"


def test_diagnostico_formato_anterior_se_muestra(client, env):
    web.DIAGNOSES_DIR.mkdir(parents=True, exist_ok=True)
    (web.DIAGNOSES_DIR / "20261219-100000-abcd.json").write_text(json.dumps({
        "id": "20261219-100000-abcd", "symptom": "Síntoma viejo", "result": "Resultado viejo",
        "error": None, "user": "ana", "created_at": "2026-12-19T16:00:00+00:00", "proposals": []}))
    login(client)
    page = client.get("/diagnostico/20261219-100000-abcd").text
    assert "Síntoma viejo" in page and "Resultado viejo" in page
    assert "20261219-100000-abcd" in client.get("/diagnostico").text


def test_chat_no_repite_propuestas_del_mismo_segundo(client, monkeypatch):
    def first(m, s):
        changes.save_proposal("R1", ["interface Ethernet0/2", "no shutdown"], "R1 e0/2 apagada", [], author="agente")
        return {"text": "Primera", "session_id": "sess-A"}

    url, _ = _start(client, monkeypatch, [first, lambda m, s: {"text": "Segunda", "session_id": "sess-A"}])
    client.post(url + "/mensaje", data={"text": "¿Y OSPF?"})
    d = json.loads((web.DIAGNOSES_DIR / (url.rsplit("/", 1)[1] + ".json")).read_text())
    agent_turns = [m for m in d["messages"] if m["role"] == "agent"]
    assert len(agent_turns[0]["proposals"]) == 1
    assert agent_turns[1]["proposals"] == []


# ---------------------------------------------------------------- marca, routers y costos

def test_marca_network_trooper(client):
    r = client.get("/login")
    assert "Network Trooper" in r.text and "sdnctl" not in r.text.split("<body")[1]
    login(client)
    page = client.get("/").text
    assert "Network Trooper" in page and ">Routers<" in page and ">Costos<" in page
    assert "Estado actual de los routers" in page and "Cómo leer esta pantalla" not in page
    assert "Actualizar" in page


def test_diagnostico_sin_sugerencias_y_enter_envia(client):
    login(client)
    page = client.get("/diagnostico").text
    assert "placeholder" not in page and "VPC6 no puede salir" not in page
    assert "Procesando" in page and "requestSubmit" in page


def test_costos_por_periodo(client, monkeypatch):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    costs.record(0.10, "haiku", {"input_tokens": 100, "output_tokens": 50}, user="ana", now=now - timedelta(days=40))
    costs.record(0.20, "haiku", {"input_tokens": 200, "output_tokens": 80}, user="ana", now=now - timedelta(minutes=5))
    login(client)
    costs.record(0.05, "sonnet", {"input_tokens": 10, "output_tokens": 5}, user="ana", conversation="20261219-000000-abcd")
    page = client.get("/costos").text
    assert "Modelo en uso" in page
    assert "$0.3500" in page            # desde el inicio
    assert "$0.0500" in page            # sesión actual (después del login)
    assert "20261219-000000-abcd" in page


def test_chat_registra_usuario_y_conversacion(client, monkeypatch):
    recibido = {}

    async def fake_ask(message, session_id=None, model=None, user=None, conversation=None):
        recibido.update(user=user, conversation=conversation)
        return {"text": "ok", "session_id": "s", "cost_usd": 0.01, "model": "haiku"}

    monkeypatch.setattr(agent, "ask", fake_ask)
    login(client)
    url = client.post("/diagnostico", data={"symptom": "algo pasa"}, follow_redirects=False).headers["location"]
    assert recibido == {"user": "ana", "conversation": url.rsplit("/", 1)[1]}
