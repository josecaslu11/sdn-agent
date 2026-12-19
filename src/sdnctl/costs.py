"""Registro de costos del agente en data/costs.jsonl.

Cada consulta al agente guarda: fecha (UTC), usuario, modelo, costo (USD), tokens y conversación.
El costo es el que reporta el Claude Agent SDK (total_cost_usd). Con el plan Pro (claude /login)
no se cobra por consulta: es el costo equivalente en la API y descuenta del límite del plan.
"""
import json
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from . import ROOT

COSTS_FILE = ROOT / "data" / "costs.jsonl"
DEFAULT_TZ = "America/Guatemala"


def local_tz() -> ZoneInfo:
    try:
        return ZoneInfo(os.getenv("SDN_TZ", DEFAULT_TZ))
    except Exception:
        return ZoneInfo(DEFAULT_TZ)


def _usage(u) -> dict:
    u = u or {}
    return {
        "input_tokens": int(u.get("input_tokens") or 0),
        "output_tokens": int(u.get("output_tokens") or 0),
        "cache_read_tokens": int(u.get("cache_read_input_tokens") or 0),
        "cache_write_tokens": int(u.get("cache_creation_input_tokens") or 0),
    }


def record(cost_usd: float | None, model: str, usage: dict | None = None, user: str | None = None,
           conversation: str | None = None, models_used: list[str] | None = None, now: datetime | None = None) -> dict:
    entry = {
        "ts": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
        "user": user,
        "model": model,
        "models_used": models_used or [],
        "cost_usd": round(float(cost_usd or 0.0), 6),
        **_usage(usage),
        "conversation": conversation,
    }
    COSTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with COSTS_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def read_all() -> list[dict]:
    if not COSTS_FILE.exists():
        return []
    rows = []
    for line in COSTS_FILE.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _ts(row: dict) -> datetime:
    return datetime.fromisoformat(row["ts"])


def summary(session_start: str | None = None, now: datetime | None = None) -> dict:
    """Totales de la sesión web actual, del día, del mes y desde el primer registro (hora local)."""
    tz = local_tz()
    now_local = (now or datetime.now(timezone.utc)).astimezone(tz)
    rows = read_all()
    start = datetime.fromisoformat(session_start) if session_start else None

    def total(pred) -> dict:
        sel = [r for r in rows if pred(r)]
        return {"usd": round(sum(r.get("cost_usd", 0) for r in sel), 4), "queries": len(sel),
                "tokens": sum(r.get("input_tokens", 0) + r.get("output_tokens", 0) for r in sel)}

    def local(r):
        return _ts(r).astimezone(tz)

    return {
        "session": total(lambda r: start is not None and _ts(r) >= start) if start else None,
        "today": total(lambda r: local(r).date() == now_local.date()),
        "month": total(lambda r: (local(r).year, local(r).month) == (now_local.year, now_local.month)),
        "all": total(lambda r: True),
        "since": local(rows[0]).isoformat(timespec="minutes") if rows else None,
        "timezone": str(tz),
        "recent": list(reversed(rows[-20:])),
    }
