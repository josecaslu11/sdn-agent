"""Pruebas de login de la CLI (bcrypt + sesión con expiración)."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from sdnctl import audit, auth


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "USERS_FILE", tmp_path / "users.json")
    monkeypatch.setattr(auth, "SESSION_FILE", tmp_path / "session.json")
    monkeypatch.setattr(audit, "AUDIT_FILE", tmp_path / "audit.jsonl")
    return tmp_path


PASSWORD = "contraseña-de-prueba-larga"


def test_password_se_guarda_como_hash_bcrypt():
    auth.create_user("admin_jose", PASSWORD)
    raw = auth.USERS_FILE.read_text()
    assert PASSWORD not in raw
    assert json.loads(raw)["admin_jose"].startswith("$2")


def test_contraseña_corta_se_rechaza():
    with pytest.raises(auth.AuthError):
        auth.create_user("ana", "corta")


def test_usuario_duplicado_se_rechaza():
    auth.create_user("ana", PASSWORD)
    with pytest.raises(auth.AuthError):
        auth.create_user("ana", PASSWORD)


def test_authenticate_acepta_y_rechaza():
    auth.create_user("ana", PASSWORD)
    assert auth.authenticate("ana", PASSWORD)
    assert not auth.authenticate("ana", "otra-contraseña-larga")
    assert not auth.authenticate("nadie", PASSWORD)


def test_login_incorrecto_no_crea_sesion_y_queda_en_bitacora():
    auth.create_user("ana", PASSWORD)
    with pytest.raises(auth.AuthError):
        auth.login("ana", "mal-password-largo")
    assert not auth.SESSION_FILE.exists()
    eventos = [json.loads(l)["action"] for l in audit.AUDIT_FILE.read_text().splitlines()]
    assert "login_fallido" in eventos


def test_sesion_valida_y_expirada():
    auth.create_user("ana", PASSWORD)
    inicio = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    auth.login("ana", PASSWORD, now=inicio)
    assert auth.require_session(now=inicio + timedelta(hours=1)) == "ana"
    with pytest.raises(auth.AuthError):
        auth.require_session(now=inicio + timedelta(hours=auth.SESSION_HOURS, minutes=1))
    assert not auth.SESSION_FILE.exists()


def test_sin_login_no_hay_sesion():
    with pytest.raises(auth.AuthError):
        auth.require_session()


def test_logout_cierra_la_sesion():
    auth.create_user("ana", PASSWORD)
    auth.login("ana", PASSWORD)
    auth.logout()
    with pytest.raises(auth.AuthError):
        auth.require_session()
