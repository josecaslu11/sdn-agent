"""Pruebas de la interfaz web. Sin lab ni API: routers, agente y cambios están simulados."""
import pytest
from fastapi.testclient import TestClient

from sdnctl import agent, audit, auth, changes, devices, faults, web

PASSWORD = "contraseña-de-prueba-larga"
SECRET_CONFIG = "username admin secret 9 $9$HASHSECRETO\nhostname R1"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(auth, "SESSION_FILE", tmp_path / "session.json")
    monkeypatch.setattr(audit, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(changes, "PROPOSALS_DIR", tmp_path / "proposals")
    monkeypatch.setattr(web, "DIAGNOSES_DIR", tmp_path / "diagnoses")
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

    async def fake_diagnose(symptom, model=None):
        recibido["symptom"] = symptom
        return "Causa: interfaz con IP incorrecta.\nenable secret 9 $9$OTRO"

    monkeypatch.setattr(agent, "diagnose", fake_diagnose)
    login(client)
    r = client.post("/diagnostico", data={"symptom": "VPC6 no puede salir de su red"})
    assert r.status_code == 200
    assert recibido["symptom"] == "VPC6 no puede salir de su red"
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
    async def fake_diagnose(symptom, model=None):
        calls.append(symptom)
        changes.save_proposal("R1", ["interface Ethernet0/2", "no shutdown"], "e0/2 apagada",
                              [{"router": "R1", "command": "show ip interface brief", "expect": "up"}],
                              author="agente")
        return "Causa: R1 e0/2 está apagada."
    monkeypatch.setattr(agent, "diagnose", fake_diagnose)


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
