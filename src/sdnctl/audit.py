"""Bitácora JSONL de acciones en logs/audit.jsonl.

Registra los logins, las acciones del flujo de cambios y cada herramienta que usa el agente
(desde el hook PreToolUse de agent.py).

Cada línea: {"ts": ..., "user": ..., "action": ..., ...datos}
"""
import getpass
import json
from datetime import datetime, timezone

from . import ROOT

AUDIT_FILE = ROOT / "logs" / "audit.jsonl"


def current_user() -> str:
    return getpass.getuser()


def log_event(action: str, **data) -> dict:
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "user": data.pop("user", None) or current_user(),
        "action": action,
        **data,
    }
    AUDIT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with AUDIT_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def read_events(limit: int = 50) -> list[dict]:
    if not AUDIT_FILE.exists():
        return []
    lines = AUDIT_FILE.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines[-limit:]]
