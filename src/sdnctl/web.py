"""Interfaz web de sdnctl (parte de la compañera).

Usa las mismas funciones que la CLI: auth, devices, agent, changes, faults y audit.
No duplica lógica. Corre solo en la IP de Tailscale de la VM.
"""
import asyncio
import os
import secrets
from urllib.parse import quote

from fastapi import FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from . import ROOT, agent, audit, auth, changes, devices, faults
from .redact import redact

ROUTERS = ["R1", "R2", "R3", "R4"]
STATUS_COMMANDS = ["show ip interface brief", "show ip ospf neighbor"]
ACTIVE = {"/": "estado", "/diagnostico": "diagnostico", "/propuestas": "propuestas",
          "/fallas": "fallas", "/bitacora": "bitacora"}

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
    context["active"] = ACTIVE.get(request.url.path, "")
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

    rows = []
    for router in ROUTERS:
        results = await asyncio.gather(*(one(router, c) for c in STATUS_COMMANDS))
        rows.append({"router": router, "outputs": list(zip(STATUS_COMMANDS, results))})
    return _page(request, "status.html", rows=rows)


# ---------------------------------------------------------------- diagnóstico

@app.get("/diagnostico")
async def diagnose_form(request: Request):
    if not _user(request):
        return _to("/login")
    return _page(request, "diagnostico.html", symptom="", result=None, error=None)


@app.post("/diagnostico")
async def diagnose(request: Request, symptom: str = Form(...)):
    if not _user(request):
        return _to("/login")
    try:
        result = redact(await agent.diagnose(symptom))
        error = None
    except Exception as exc:
        result, error = None, f"{type(exc).__name__}: {exc}"
    return _page(request, "diagnostico.html", symptom=symptom, result=result, error=error)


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


async def _act(request: Request, pid: str, action, label: str):
    user = _user(request)
    if not user:
        return _to("/login")
    try:
        p = await run_in_threadpool(lambda: action(pid, user))
        return _to("/propuestas", f"{label}: {pid} -> {p['status']}")
    except Exception as exc:
        return _to("/propuestas", f"Error en {label.lower()} de {pid}: {exc}")


@app.post("/propuestas/{pid}/approve")
async def approve(request: Request, pid: str):
    return await _act(request, pid, changes.approve, "Aprobada")


@app.post("/propuestas/{pid}/rollback")
async def rollback(request: Request, pid: str):
    return await _act(request, pid, changes.rollback, "Revertida")


@app.post("/propuestas/{pid}/reject")
async def reject(request: Request, pid: str, note: str = Form("")):
    user = _user(request)
    if not user:
        return _to("/login")
    try:
        p = await run_in_threadpool(changes.reject, pid, user, note)
        return _to("/propuestas", f"Rechazada: {pid} -> {p['status']}")
    except Exception as exc:
        return _to("/propuestas", f"Error al rechazar {pid}: {exc}")


# ---------------------------------------------------------------- bitácora

@app.get("/bitacora")
async def log(request: Request):
    if not _user(request):
        return _to("/login")
    events = list(reversed(audit.read_events(limit=100)))
    return _page(request, "bitacora.html", events=events)
