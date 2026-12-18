"""Login de la CLI con usuario y contraseña (hash bcrypt) y sesión con expiración.

- Usuarios en secrets/users.json: solo guardan el hash bcrypt, nunca la contraseña.
- La sesión vive en data/session.json y expira a las SESSION_HOURS horas.
- Los comandos que cambian la red (approve, reject, rollback, restore, diagnose) exigen sesión.
"""
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

import bcrypt

from . import ROOT, audit

USERS_FILE = ROOT / "secrets" / "users.json"
SESSION_FILE = ROOT / "data" / "session.json"
SESSION_HOURS = 8
MIN_PASSWORD_LEN = 12

# Hash ficticio para que un usuario inexistente tarde lo mismo que uno real.
_DUMMY_HASH = bcrypt.hashpw(b"no-such-user", bcrypt.gensalt(rounds=12))


class AuthError(Exception):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _write_private(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.chmod(path, 0o600)


def users() -> dict:
    return _read_json(USERS_FILE)


def create_user(username: str, password: str) -> None:
    username = username.strip()
    if not username:
        raise AuthError("El usuario no puede estar vacío")
    if len(password) < MIN_PASSWORD_LEN:
        raise AuthError(f"La contraseña debe tener al menos {MIN_PASSWORD_LEN} caracteres")
    db = users()
    if username in db:
        raise AuthError(f"El usuario {username} ya existe")
    db[username] = bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()
    _write_private(USERS_FILE, db)
    audit.log_event("usuario_creado", cli_user=username)


def authenticate(username: str, password: str) -> bool:
    stored = users().get(username)
    hashed = stored.encode() if stored else _DUMMY_HASH
    ok = bcrypt.checkpw(password.encode(), hashed)
    return bool(stored) and ok


def login(username: str, password: str, now: datetime | None = None) -> dict:
    if not authenticate(username, password):
        audit.log_event("login_fallido", cli_user=username)
        raise AuthError("Usuario o contraseña incorrectos")
    now = now or _now()
    session = {
        "user": username,
        "token": secrets.token_urlsafe(16),
        "expires_at": (now + timedelta(hours=SESSION_HOURS)).isoformat(timespec="seconds"),
    }
    _write_private(SESSION_FILE, session)
    audit.log_event("login", cli_user=username)
    return session


def logout() -> None:
    session = _read_json(SESSION_FILE)
    if SESSION_FILE.exists():
        SESSION_FILE.unlink()
    if session:
        audit.log_event("logout", cli_user=session.get("user"))


def require_session(now: datetime | None = None) -> str:
    """Devuelve el usuario con sesión vigente o lanza AuthError."""
    session = _read_json(SESSION_FILE)
    if not session:
        raise AuthError("No hay sesión. Ejecuta: sdnctl login")
    now = now or _now()
    expires = datetime.fromisoformat(session["expires_at"])
    if now >= expires:
        SESSION_FILE.unlink(missing_ok=True)
        raise AuthError("La sesión expiró. Ejecuta: sdnctl login")
    return session["user"]
