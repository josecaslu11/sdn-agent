"""Interfaz web de sdnctl (parte de la compañera).

Usa las mismas funciones que la CLI: auth, devices, agent, changes, faults y audit.
No duplica lógica. Corre solo en la IP de Tailscale de la VM.
"""
import asyncio
import json
import os
import re
import secrets
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from . import ROOT, agent, audit, auth, changes, costs, devices, faults, parsers
from .redact import redact

ROUTERS = ["R1", "R2", "R3", "R4"]
STATUS_COMMANDS = ["show ip interface brief", "show ip ospf neighbor"]
ACTIVE = {"/": "routers", "/diagnostico": "diagnostico", "/propuestas": "propuestas",
          "/fallas": "fallas", "/bitacora": "bitacora", "/costos": "costos"}

templates = Jinja2Templates(directory=str(ROOT / "web" / "templates"))

app = FastAPI(title="sdnctl web")
SESSION_SECONDS = int(os.getenv("SDN_WEB_SESSION_MIN", "30")) * 60
app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("SDN_WEB_SECRET") or secrets.token_urlsafe(32),
    max_age=SESSION_SECONDS,
    same_site="strict",
)


def _user(request: Request) -> str | None:
    return request.session.get("user")


def _page(request: Request, name: str, **context):
    context.setdefault("msg", request.query_params.get("msg"))
    context["user"] = _user(request)
    context["active"] = context.get("active") or ACTIVE.get(request.url.path, "")
    return templates.TemplateResponse(request, name, context)


def _to(url: str, msg: str | None = None) -> RedirectResponse:
    if msg:
        url += "?msg=" + quote(msg)
    return RedirectResponse(url, status_code=303)


# ---------------------------------------------------------------- sesión

@app.get("/login")
async def login_form(request: Request):
    return _page(request, "login.html", error=None)


@app.post("/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...)):
    if await run_in_threadpool(auth.authenticate, username, password):
        request.session["user"] = username
        request.session["login_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        audit.log_event("web_login", cli_user=username)
        return _to("/")
    audit.log_event("web_login_fallido", cli_user=username)
    return _page(request, "login.html", error="Usuario o contraseña incorrectos")


@app.post("/logout")
async def logout(request: Request):
    user = _user(request)
    request.session.clear()
    if user:
        audit.log_event("web_logout", cli_user=user)
    return _to("/login")


# ---------------------------------------------------------------- estado

@app.get("/")
async def status(request: Request):
    if not _user(request):
        return _to("/login")

    async def one(router: str, command: str) -> str:
        try:
            return redact(await run_in_threadpool(devices.run_show, router, command))
        except Exception as exc:
            return f"Error: {type(exc).__name__}: {exc}"

    async def router_status(router: str) -> dict:
        brief, nbrs = await asyncio.gather(*(one(router, c) for c in STATUS_COMMANDS))
        return {
            "router": router,
            "interfaces": parsers.interfaces(brief), "interfaces_raw": brief,
            "neighbors": parsers.ospf_neighbors(nbrs), "neighbors_raw": nbrs,
        }

    rows = await asyncio.gather(*(router_status(r) for r in ROUTERS))
    return _page(request, "status.html", rows=rows)


# ---------------------------------------------------------------- diagnóstico

@app.get("/diagnostico")
async def diagnose_form(request: Request):
    if not _user(request):
        return _to("/login")
    return _page(request, "diagnostico.html", symptom="", diag=None, recent=_recent_diagnoses())


DIAGNOSES_DIR = ROOT / "data" / "diagnoses"
_DIAG_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{4}$")


def _save_diagnosis(d: dict) -> None:
    DIAGNOSES_DIR.mkdir(parents=True, exist_ok=True)
    (DIAGNOSES_DIR / f"{d['id']}.json").write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_diagnosis(did: str) -> dict | None:
    if not _DIAG_ID.match(did):
        return None
    path = DIAGNOSES_DIR / f"{did}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _recent_diagnoses(limit: int = 8) -> list[dict]:
    if not DIAGNOSES_DIR.exists():
        return []
    items = []
    for f in sorted(DIAGNOSES_DIR.glob("*.json"), reverse=True)[:limit]:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        items.append({"id": d["id"], "symptom": d.get("symptom", ""), "created_at": d.get("created_at", ""),
                      "turns": len([m for m in _messages(d) if m["role"] == "user"])})
    return items


def _proposal_for_view(pid: str) -> dict | None:
    try:
        p = changes.load_proposal(pid)
    except changes.ChangeError:
        return None
    for check in p.get("check_results", []):
        check["output"] = redact(check.get("output", ""))
    if p.get("apply_output"):
        p["apply_output"] = redact(p["apply_output"])
    return p


HISTORY_FOR_FALLBACK = 8  # mensajes recientes que se reenvían si la sesión no se puede retomar


def _messages(d: dict) -> list[dict]:
    """Conversación del diagnóstico. Convierte el formato anterior (solo síntoma y resultado)."""
    if "messages" not in d:
        d["messages"] = [{"role": "user", "text": d.get("symptom", ""), "ts": d.get("created_at", ""),
                          "user": d.get("user", "")}]
        if d.get("result") or d.get("error"):
            d["messages"].append({"role": "agent", "text": d.get("result") or "", "error": d.get("error"),
                                  "ts": d.get("created_at", ""), "proposals": d.get("proposals", [])})
    return d["messages"]


def _fallback_prompt(d: dict, text: str) -> str:
    lines = ["Continuamos una conversación anterior sobre el lab. Resumen de los últimos mensajes:"]
    for m in _messages(d)[-HISTORY_FOR_FALLBACK:]:
        who = "Persona" if m["role"] == "user" else "Agente"
        lines.append(f"{who}: {m.get('text') or m.get('error') or ''}")
    lines += ["", f"Mensaje nuevo de la persona: {text}"]
    return "\n".join(lines)


async def _agent_turn(d: dict, text: str, user: str) -> None:
    """Agrega el mensaje de la persona y la respuesta del agente (con sus propuestas) a la conversación."""
    msgs = _messages(d)
    msgs.append({"role": "user", "text": text, "ts": changes._now(), "user": user})
    started = changes._now()
    reply = {"role": "agent", "ts": None, "text": "", "error": None, "proposals": []}
    try:
        try:
            out = await agent.ask(text, session_id=d.get("session_id"), user=user, conversation=d["id"])
        except Exception:
            if not d.get("session_id"):
                raise
            # La sesión anterior no se pudo retomar: se continúa en una nueva con el historial reciente
            out = await agent.ask(_fallback_prompt(d, text), user=user, conversation=d["id"])
        d["session_id"] = out.get("session_id") or d.get("session_id")
        reply["text"] = redact(out.get("text", ""))
        reply["cost_usd"] = out.get("cost_usd")
        reply["model"] = out.get("model")
    except Exception as exc:
        reply["error"] = f"{type(exc).__name__}: {exc}"
    reply["ts"] = changes._now()
    already = set(d.get("proposals", []))  # cada propuesta se muestra solo bajo la respuesta que la creó
    reply["proposals"] = sorted(
        p["id"] for p in await run_in_threadpool(changes.list_proposals)
        if p.get("author") == "agente" and p.get("created_at", "") >= started and p["id"] not in already)
    msgs.append(reply)
    d["proposals"] = sorted(set(d.get("proposals", [])) | set(reply["proposals"]))
    audit.log_event("chat_turno", diagnosis=d["id"], user=user, proposals=reply["proposals"],
                    ok=reply["error"] is None)


@app.post("/diagnostico")
async def diagnose(request: Request, symptom: str = Form(...)):
    """Nueva conversación: el primer mensaje es el síntoma."""
    user = _user(request)
    if not user:
        return _to("/login")
    symptom = symptom.strip()
    if not symptom:
        return _to("/diagnostico", "Escribe un síntoma")
    d = {
        "id": datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2),
        "symptom": symptom, "user": user, "created_at": changes._now(),
        "session_id": None, "messages": [], "proposals": [],
    }
    await _agent_turn(d, symptom, user)
    await run_in_threadpool(_save_diagnosis, d)
    # Redirigir (POST -> GET): recargar la página no vuelve a ejecutar el agente
    return _to(f"/diagnostico/{d['id']}")


@app.post("/diagnostico/{did}/mensaje")
async def diagnosis_message(request: Request, did: str, text: str = Form(...)):
    """Mensaje de seguimiento en la misma conversación."""
    user = _user(request)
    if not user:
        return _to("/login")
    d = await run_in_threadpool(_load_diagnosis, did)
    if not d:
        return _to("/diagnostico", f"No existe el diagnóstico {did}")
    text = text.strip()
    if not text:
        return _to(f"/diagnostico/{did}")
    await _agent_turn(d, text, user)
    await run_in_threadpool(_save_diagnosis, d)
    return _to(f"/diagnostico/{did}")


@app.get("/diagnostico/{did}")
async def diagnosis_view(request: Request, did: str):
    if not _user(request):
        return _to("/login")
    d = await run_in_threadpool(_load_diagnosis, did)
    if not d:
        return _to("/diagnostico", f"No existe el diagnóstico {did}")
    msgs = _messages(d)
    cards = {}
    for pid in d.get("proposals", []):
        p = await run_in_threadpool(_proposal_for_view, pid)
        if p:
            cards[pid] = p
    return _page(request, "diagnostico.html", symptom="", diag=d, messages=msgs, cards=cards,
                 revertible=changes.REVERTIBLE, active="diagnostico")


# ---------------------------------------------------------------- fallas

@app.get("/fallas")
async def faults_page(request: Request):
    if not _user(request):
        return _to("/login")
    items = [{"n": n, **f} for n, f in faults.FAULTS.items()]
    return _page(request, "fallas.html", items=items)


@app.post("/fallas/{n}/break")
async def fault_break(request: Request, n: int):
    if not _user(request):
        return _to("/login")
    try:
        if n not in faults.FAULTS:
            return _to("/fallas", f"La falla {n} no existe")
        f = await run_in_threadpool(faults.break_fault, n)
        return _to("/fallas", f"Falla {n} creada: {f['category']}")
    except Exception as exc:
        return _to("/fallas", f"Error al crear la falla {n}: {exc}")


@app.post("/fallas/{n}/fix")
async def fault_fix(request: Request, n: int):
    if not _user(request):
        return _to("/login")
    try:
        if n not in faults.FAULTS:
            return _to("/fallas", f"La falla {n} no existe")
        f = await run_in_threadpool(faults.fix_fault, n)
        return _to("/fallas", f"Falla {n} reparada: {f['category']}")
    except Exception as exc:
        return _to("/fallas", f"Error al reparar la falla {n}: {exc}")


# ---------------------------------------------------------------- propuestas

@app.get("/propuestas")
async def proposals(request: Request):
    if not _user(request):
        return _to("/login")
    items = await run_in_threadpool(changes.list_proposals)
    return _page(request, "propuestas.html", items=items, revertible=changes.REVERTIBLE)


@app.get("/propuestas/{pid}")
async def proposal_detail(request: Request, pid: str):
    if not _user(request):
        return _to("/login")
    try:
        p = await run_in_threadpool(changes.load_proposal, pid)
    except Exception as exc:
        return _to("/propuestas", f"No se pudo abrir {pid}: {exc}")
    for check in p.get("check_results", []):
        check["output"] = redact(check.get("output", ""))
    if p.get("apply_output"):
        p["apply_output"] = redact(p["apply_output"])
    return _page(request, "propuesta.html", p=p, revertible=changes.REVERTIBLE)


def _next_url(next_url: str | None) -> str:
    """Solo se permite volver a la lista de propuestas o a un diagnóstico (sin redirecciones abiertas)."""
    if next_url and re.fullmatch(r"/diagnostico/[0-9]{8}-[0-9]{6}-[0-9a-f]{4}", next_url):
        return next_url
    return "/propuestas"


async def _act(request: Request, pid: str, action, label: str, next_url: str | None = None):
    user = _user(request)
    if not user:
        return _to("/login")
    back = _next_url(next_url)
    try:
        p = await run_in_threadpool(lambda: action(pid, user))
        return _to(back, f"{label}: {pid} -> {p['status']}")
    except Exception as exc:
        return _to(back, f"Error en {label.lower()} de {pid}: {exc}")


@app.post("/propuestas/{pid}/approve")
async def approve(request: Request, pid: str, next: str = Form("")):
    return await _act(request, pid, changes.approve, "Aprobada", next)


@app.post("/propuestas/{pid}/rollback")
async def rollback(request: Request, pid: str, next: str = Form("")):
    return await _act(request, pid, changes.rollback, "Revertida", next)


@app.post("/propuestas/{pid}/reject")
async def reject(request: Request, pid: str, note: str = Form(""), next: str = Form("")):
    user = _user(request)
    if not user:
        return _to("/login")
    back = _next_url(next)
    try:
        p = await run_in_threadpool(changes.reject, pid, user, note)
        return _to(back, f"Rechazada: {pid} -> {p['status']}")
    except Exception as exc:
        return _to(back, f"Error al rechazar {pid}: {exc}")


# ---------------------------------------------------------------- costos

@app.get("/costos")
async def costs_page(request: Request):
    if not _user(request):
        return _to("/login")
    summary = await run_in_threadpool(costs.summary, request.session.get("login_at"))
    return _page(request, "costos.html", s=summary, model=agent.model_name())


# ---------------------------------------------------------------- bitácora

@app.get("/bitacora")
async def log(request: Request):
    if not _user(request):
        return _to("/login")
    events = list(reversed(audit.read_events(limit=100)))
    return _page(request, "bitacora.html", events=events)
