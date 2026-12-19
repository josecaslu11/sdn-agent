"""Flujo de cambios con aprobación humana.

    propuesta (pendiente)
        -> aprobar: respaldo -> aplicar -> verificar
               -> verificado              (todo bien)
               -> fallo_verificacion      (se ofrece revertir)
               -> fallo_aplicacion        (el router rechazó un comando; se revierte)
        -> rechazar (rechazado)
    aplicado/verificado/fallo_* -> revertir (revertido)

- El agente SOLO llama a save_proposal(): nunca aplica nada.
- Aplicar exige approve() desde la CLI, con confirmación de una persona.
- Respaldo en el router:  copy running-config unix:pre-<id>.cfg  (+ copia local en backups/)
- Reversión probada en IOL:  configure replace unix:pre-<id>.cfg force  -> "Rollback Done"
"""
import json
import os
import re
import secrets as _secrets
import time
from datetime import datetime, timezone

from . import ROOT, audit
from .devices import _router, connect, run_show
from .guard import check_command

PROPOSALS_DIR = ROOT / "data" / "proposals"
BACKUPS_DIR = ROOT / "backups"

# Estados
PENDING = "pendiente"
REJECTED = "rechazado"
VERIFIED = "verificado"
APPLY_FAILED = "fallo_aplicacion"
VERIFY_FAILED = "fallo_verificacion"
ROLLED_BACK = "revertido"
REVERTIBLE = {VERIFIED, VERIFY_FAILED, APPLY_FAILED}

# Comandos de configuración que nunca se aceptan en una propuesta, aunque los apruebe una persona
FORBIDDEN_CONFIG = [
    r"\breload\b", r"\berase\b", r"\bformat\b", r"\bdelete\b", r"\bwrite\b",
    r"^\s*(no\s+)?username\b", r"^\s*(no\s+)?enable\s+(secret|password)\b",
    r"\bcrypto\s+key\b", r"^\s*(no\s+)?line\s+vty\b", r"^\s*(no\s+)?aaa\b",
    r"^\s*(no\s+)?ip\s+ssh\b", r"^\s*no\s+router\s+ospf\b", r"^\s*do\s+",
    r"^\s*(configure|conf)\b", r"^\s*end\s*$",
]
# La interfaz de gestión no se toca: si se rompe, se pierde el acceso
MGMT_INTERFACE = re.compile(r"^\s*(default\s+)?interface\s+(ethernet|eth|et|e)\s*0/3\b", re.I)

# Mensajes de error de IOS al aplicar configuración
IOS_ERRORS = ("% Invalid", "% Incomplete", "% Ambiguous", "% Unknown", "% Bad mask", "% Error")


class ChangeError(Exception):
    pass


# ---------------------------------------------------------------- almacenamiento

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _path(pid: str):
    return PROPOSALS_DIR / f"{pid}.json"


def _save(p: dict) -> dict:
    PROPOSALS_DIR.mkdir(parents=True, exist_ok=True)
    _path(p["id"]).write_text(json.dumps(p, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def _event(p: dict, event: str, **data) -> None:
    p.setdefault("history", []).append({"ts": _now(), "event": event, **data})


def load_proposal(pid: str) -> dict:
    path = _path(pid)
    if not path.exists():
        raise ChangeError(f"No existe la propuesta {pid}")
    return json.loads(path.read_text(encoding="utf-8"))


def list_proposals() -> list[dict]:
    if not PROPOSALS_DIR.exists():
        return []
    items = [json.loads(f.read_text(encoding="utf-8")) for f in PROPOSALS_DIR.glob("*.json")]
    return sorted(items, key=lambda p: p["created_at"], reverse=True)


# ---------------------------------------------------------------- validación

def validate_commands(commands: list[str]) -> list[str]:
    """Limpia y valida los comandos de configuración. Lanza ChangeError si alguno no se permite."""
    clean = [c.rstrip() for c in commands if c and c.strip()]
    if not clean:
        raise ChangeError("La propuesta no tiene comandos")
    for cmd in clean:
        if "\n" in cmd or "\r" in cmd:
            raise ChangeError("Cada comando debe ir por separado")
        if MGMT_INTERFACE.search(cmd):
            raise ChangeError("No se permite modificar la interfaz de gestión Ethernet0/3")
        for pattern in FORBIDDEN_CONFIG:
            if re.search(pattern, cmd, re.I):
                raise ChangeError(f"Comando no permitido en una propuesta: '{cmd}'")
    return clean


_LOOKAROUND = re.compile(r"\(\?<?[!=]")


def _compile_check_regex(pattern: str, field: str) -> None:
    """Valida una regex de verificación.

    Se evalúa con re.search en modo MULTILINE sobre toda la salida (^ y $ marcan inicio y fin de línea).
    No se aceptan lookarounds: para exigir que un texto NO aparezca está el campo 'absent'.
    """
    if not isinstance(pattern, str) or not pattern.strip():
        raise ChangeError(f"La verificación necesita '{field}' con una expresión no vacía")
    if _LOOKAROUND.search(pattern):
        raise ChangeError(
            f"'{field}' no puede usar lookarounds como (?!...) o (?=...). "
            "Para comprobar que un texto ya NO aparece, ponlo en el campo 'absent'."
        )
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ChangeError(f"Expresión inválida en '{field}': {exc}") from exc


def validate_checks(checks: list[dict]) -> list[dict]:
    """Cada verificación:
        {"router": "R1", "command": "ping 172.16.4.10", "expect": "Success rate is [1-9]"}
    y opcionalmente "absent": una regex que NO debe aparecer en la salida
        {"router": "R1", "command": "show access-lists FILTRO-LAN",
         "expect": "permit ip any any", "absent": "deny icmp"}
    """
    clean = []
    for chk in checks or []:
        _router(chk["router"])           # valida que exista
        check_command(chk["command"])    # solo comandos de lectura (show/ping/traceroute)
        _compile_check_regex(chk.get("expect", ""), "expect")
        item = {"router": chk["router"].upper(), "command": chk["command"], "expect": chk["expect"]}
        if chk.get("absent"):
            _compile_check_regex(chk["absent"], "absent")
            item["absent"] = chk["absent"]
        clean.append(item)
    return clean


# ---------------------------------------------------------------- propuesta

def save_proposal(router: str, commands: list[str], reason: str,
                  checks: list[dict] | None = None, author: str = "agente") -> dict:
    """Registra una propuesta en estado 'pendiente'. NO toca el router."""
    _router(router)
    p = {
        "id": datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + _secrets.token_hex(2),
        "router": router.upper(),
        "commands": validate_commands(commands),
        "reason": reason.strip(),
        "checks": validate_checks(checks),
        "author": author,
        "status": PENDING,
        "created_at": _now(),
        "backup": None,
        "apply_output": None,
        "check_results": [],
        "history": [],
    }
    _event(p, "propuesta", author=author)
    audit.log_event("propuesta", proposal=p["id"], router=p["router"], commands=p["commands"],
                    reason=p["reason"], author=author)
    return _save(p)


def reject(pid: str, user: str | None = None, note: str = "") -> dict:
    p = load_proposal(pid)
    if p["status"] != PENDING:
        raise ChangeError(f"Solo se rechazan propuestas pendientes (estado actual: {p['status']})")
    p["status"] = REJECTED
    _event(p, "rechazada", user=user or audit.current_user(), note=note)
    audit.log_event("rechazo", proposal=pid, router=p["router"], note=note, user=user)
    return _save(p)


# ---------------------------------------------------------------- pasos sobre el router

def _backup(conn, p: dict) -> str:
    """Respaldo en el router (unix:pre-<id>.cfg) y copia local en backups/."""
    remote = f"unix:pre-{p['id']}.cfg"
    out = conn.send_command_timing(f"copy running-config {remote}", read_timeout=60)
    for _ in range(3):  # responde "Destination filename [...]?" y un posible "[confirm]"
        tail = out.rstrip()
        if "bytes copied" in out or not (tail.endswith("?") or tail.endswith("[confirm]")):
            break
        out += conn.send_command_timing("\n", read_timeout=60)
    if "bytes copied" not in out:
        raise ChangeError(f"No se pudo respaldar en {remote}: {out.strip()[-200:]}")
    running = conn.send_command("show running-config", read_timeout=60)
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    local = BACKUPS_DIR / f"{p['id']}_{p['router']}_pre.cfg"
    local.write_text(running, encoding="utf-8")
    local.chmod(0o600)
    return remote


def _apply(conn, p: dict) -> tuple[bool, str]:
    out = conn.send_config_set(p["commands"], read_timeout=60)
    ok = not any(err in out for err in IOS_ERRORS)
    return ok, out


def _run_check(chk: dict) -> dict:
    try:
        out = run_show(chk["router"], chk["command"])
        passed = re.search(chk["expect"], out, re.MULTILINE) is not None
        if passed and chk.get("absent"):
            passed = re.search(chk["absent"], out, re.MULTILINE) is None
    except Exception as exc:  # una verificación que falla no debe tumbar el flujo
        out, passed = f"ERROR: {exc}", False
    return {**chk, "passed": passed, "output": out[-1500:]}


_sleep = time.sleep  # se reemplaza en las pruebas para no esperar


def verify_timeout() -> int:
    """Segundos máximos para esperar a que la red converja (SDN_VERIFY_TIMEOUT, por defecto 90)."""
    try:
        return max(0, int(os.getenv("SDN_VERIFY_TIMEOUT", "90")))
    except ValueError:
        return 90


def run_checks(checks: list[dict], timeout: int | None = None, interval: int = 10) -> list[dict]:
    """Ejecuta las verificaciones (solo lectura, pasan por la lista blanca).

    Protocolos como OSPF tardan en converger después de un cambio (vecinos, SPF, rutas).
    Por eso las verificaciones que fallan se repiten cada `interval` segundos hasta `timeout`.
    Las que ya pasaron no se vuelven a ejecutar. Cada resultado indica en qué intento quedó.
    """
    timeout = verify_timeout() if timeout is None else timeout
    max_attempts = 1 + (timeout // interval if interval > 0 else 0)
    results = [None] * len(checks)
    pending = list(range(len(checks)))
    for attempt in range(1, max_attempts + 1):
        for i in pending:
            results[i] = {**_run_check(checks[i]), "attempts": attempt}
        pending = [i for i in pending if not results[i]["passed"]]
        if not pending or attempt == max_attempts:
            break
        _sleep(interval)
    return results


def _replace(conn, filename: str) -> str:
    out = conn.send_command_timing(f"configure replace {filename} force", read_timeout=180, last_read=4)
    if "Rollback Done" not in out:
        out += conn.send_command_timing("", read_timeout=60, last_read=4)
    if "Rollback Done" not in out:
        raise ChangeError(f"configure replace no confirmó 'Rollback Done': {out.strip()[-300:]}")
    return out


# ---------------------------------------------------------------- aprobar / revertir

def approve(pid: str, user: str | None = None) -> dict:
    """Aprobación humana: respaldo -> aplicar -> verificar. Devuelve la propuesta actualizada.

    Si el router rechaza un comando, se revierte automáticamente al respaldo.
    La verificación se reintenta hasta SDN_VERIFY_TIMEOUT segundos para dar tiempo a que
    OSPF converja. Si aun así falla, queda en 'fallo_verificacion' y la CLI ofrece revertir.
    """
    user = user or audit.current_user()
    p = load_proposal(pid)
    if p["status"] != PENDING:
        raise ChangeError(f"Solo se aprueban propuestas pendientes (estado actual: {p['status']})")
    validate_commands(p["commands"])  # se revalida por si el archivo se editó a mano

    _event(p, "aprobada", user=user)
    audit.log_event("aprobacion", proposal=pid, router=p["router"], user=user)

    with connect(p["router"]) as conn:
        p["backup"] = _backup(conn, p)
        _event(p, "respaldo", file=p["backup"])
        audit.log_event("respaldo", proposal=pid, router=p["router"], file=p["backup"], user=user)

        ok, out = _apply(conn, p)
        p["apply_output"] = out[-3000:]
        audit.log_event("aplicacion", proposal=pid, router=p["router"], commands=p["commands"],
                        ok=ok, user=user)
        if not ok:
            _event(p, "fallo_aplicacion")
            _replace(conn, p["backup"])
            p["status"] = ROLLED_BACK
            _event(p, "revertida_automaticamente", file=p["backup"])
            audit.log_event("reversion_automatica", proposal=pid, router=p["router"], user=user)
            return _save(p)

    p["check_results"] = run_checks(p["checks"])
    all_ok = all(r["passed"] for r in p["check_results"])
    p["status"] = VERIFIED if all_ok else VERIFY_FAILED
    _event(p, p["status"])
    audit.log_event("verificacion", proposal=pid, router=p["router"], ok=all_ok,
                    results=[{k: r[k] for k in ("router", "command", "passed")} for r in p["check_results"]],
                    user=user)
    return _save(p)


def rollback(pid: str, user: str | None = None) -> dict:
    """Revierte el router al respaldo tomado antes de aplicar la propuesta."""
    user = user or audit.current_user()
    p = load_proposal(pid)
    if p["status"] not in REVERTIBLE or not p.get("backup"):
        raise ChangeError(f"La propuesta {pid} no se puede revertir (estado: {p['status']})")
    with connect(p["router"]) as conn:
        _replace(conn, p["backup"])
    p["status"] = ROLLED_BACK
    _event(p, "revertida", user=user, file=p["backup"])
    audit.log_event("reversion", proposal=pid, router=p["router"], file=p["backup"], user=user)
    return _save(p)


def restore_golden(router: str, user: str | None = None) -> str:
    """Devuelve un router a su estado bueno (unix:golden.cfg). Útil para reparar las fallas del lab."""
    _router(router)
    with connect(router) as conn:
        out = _replace(conn, "unix:golden.cfg")
    audit.log_event("restaurar_golden", router=router.upper(), user=user)
    return out
