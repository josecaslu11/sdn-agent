"""Northbound: CLI sdnctl.

Red y southbound (Jose):
  sdnctl vault-genkey | vault-init | routers
  sdnctl show R1 "show ip ospf neighbor"

Flujo de cambios (Jose):
  sdnctl propose R1 -c "interface Ethernet0/2" -c "no ip access-group FILTRO-LAN in" \
        -r "Quitar ACL" -v "R1|ping 172.16.4.10 source Ethernet0/2|Success rate is [1-9]"
  sdnctl changes                 lista propuestas
  sdnctl change <id>             detalle de una propuesta
  sdnctl approve <id>            aprobación humana: respaldo -> aplicar -> verificar
  sdnctl reject <id>
  sdnctl rollback <id>           configure replace al respaldo de esa propuesta
  sdnctl restore R4              vuelve a unix:golden.cfg
  sdnctl log                     bitácora

Fallas del lab (Jose):
  sdnctl fault list | fault break 1 | fault fix 1

Sesión y agente (compañera):
  sdnctl user-add                crea un usuario de la CLI (contraseña con bcrypt)
  sdnctl login | logout          sesión de 8 horas; approve/reject/rollback/restore la exigen
  sdnctl diagnose "<síntoma>"    el agente consulta los routers y propone una corrección
"""
import json
from getpass import getpass

import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from . import agent, audit, auth, changes, costs, devices, faults, vault
from .guard import CommandNotAllowed
from .redact import redact

app = typer.Typer(help="Orquestador SDN con agente de IA", no_args_is_help=True)
fault_app = typer.Typer(help="Fallas del lab para la demo (solo el operador)", no_args_is_help=True)
app.add_typer(fault_app, name="fault")
console = Console()

KNOWN_ERRORS = (CommandNotAllowed, devices.UnknownRouter, vault.VaultError, changes.ChangeError, KeyError)

STATUS_COLOR = {
    changes.PENDING: "yellow", changes.VERIFIED: "green", changes.REJECTED: "dim",
    changes.ROLLED_BACK: "cyan", changes.VERIFY_FAILED: "red", changes.APPLY_FAILED: "red",
}


def _fail(exc: Exception):
    console.print(f"[red]{escape(str(exc))}[/red]")
    raise typer.Exit(1)


def _require_login() -> str:
    try:
        return auth.require_session()
    except auth.AuthError as exc:
        _fail(exc)


def _status(s: str) -> str:
    return f"[{STATUS_COLOR.get(s, 'white')}]{s}[/]"


def _print_proposal(p: dict) -> None:
    body = [f"Router: [bold]{p['router']}[/bold]   Estado: {_status(p['status'])}   Autor: {p['author']}",
            f"Motivo: {escape(p['reason'])}", "", "[bold]Comandos a aplicar:[/bold]"]
    body += [f"  [green]+ {escape(c)}[/green]" for c in p["commands"]]
    if p["checks"]:
        body += ["", "[bold]Verificación posterior:[/bold]"]
        body += [f"  {c['router']}: {escape(c['command'])}  (espera /{escape(c['expect'])}/"
                 + (f", sin /{escape(c['absent'])}/" if c.get("absent") else "") + ")" for c in p["checks"]]
    if p.get("backup"):
        body += ["", f"Respaldo: {p['backup']}"]
    for r in p.get("check_results", []):
        mark = "[green]OK[/green]" if r["passed"] else "[red]FALLA[/red]"
        tries = r.get("attempts", 1)
        extra = f"  [dim](intento {tries})[/dim]" if tries > 1 else ""
        body.append(f"  {mark} {r['router']}: {escape(r['command'])}{extra}")
    console.print(Panel("\n".join(body), title=f"Propuesta {p['id']}", expand=False))


# ---------------------------------------------------------------- credenciales e inventario

@app.command("vault-genkey")
def vault_genkey():
    """Genera una llave maestra nueva. Cópiala a .env como SDN_VAULT_KEY (no la muestres en el video)."""
    console.print(vault.generate_key())


@app.command("vault-init")
def vault_init():
    """Pide las credenciales de los routers y las guarda cifradas en secrets/credentials.enc."""
    username = typer.prompt("Usuario SSH de los routers", default="admin")
    password = getpass("Contraseña SSH: ")
    secret = getpass("Enable secret: ")
    vault.save_credentials(username, password, secret)
    console.print("[green]Credenciales cifradas en secrets/credentials.enc[/green]")


@app.command("user-add")
def user_add(username: str = typer.Option(..., "--user", "-u", prompt="Usuario")):
    """Crea un usuario de la CLI."""
    password = getpass("Contraseña nueva: ")
    if password != getpass("Repite la contraseña: "):
        _fail(auth.AuthError("Las contraseñas no coinciden"))
    try:
        auth.create_user(username, password)
    except auth.AuthError as exc:
        _fail(exc)
    console.print(f"Usuario [bold]{escape(username)}[/bold] creado.")


@app.command()
def login(username: str = typer.Option(..., "--user", "-u", prompt="Usuario")):
    """Inicia sesión en la CLI (dura 8 horas)."""
    password = getpass("Contraseña: ")
    try:
        session = auth.login(username, password)
    except auth.AuthError as exc:
        _fail(exc)
    console.print(f"Sesión iniciada como [bold]{escape(session['user'])}[/bold] "
                  f"hasta {session['expires_at']}.")


@app.command()
def logout():
    """Cierra la sesión de la CLI."""
    auth.logout()
    console.print("Sesión cerrada.")


@app.command()
def diagnose(symptom: str):
    """El agente recibe solo el síntoma, consulta los routers y registra propuestas (no aplica nada)."""
    user = _require_login()
    console.print(f"[dim]Diagnóstico solicitado por {escape(user)}. Consultando la red...[/dim]")
    try:
        with console.status("El agente está diagnosticando..."):
            result = agent.run_diagnosis(symptom, user=user)
    except Exception as exc:  # errores del SDK, de la CLI de Claude o de la red
        _fail(exc)
    console.print(Panel(result or "(sin respuesta)", title="Diagnóstico", border_style="cyan"))
    console.print("Las propuestas, si hay, aparecen con: sdnctl changes. "
                  "Aplicar requiere: sdnctl approve <id>.")


@app.command()
def routers():
    """Muestra el inventario (sin credenciales)."""
    table = Table("Router", "IP de gestión", "Tipo")
    for name, cfg in devices.load_inventory().items():
        table.add_row(name, cfg["host"], cfg["device_type"])
    console.print(table)


@app.command()
def show(router: str, command: str):
    """Ejecuta un comando de solo lectura en un router (pasa por la lista blanca)."""
    try:
        output = devices.run_show(router, command)
    except KNOWN_ERRORS as exc:
        _fail(exc)
    console.print(redact(output), markup=False, highlight=False)


# ---------------------------------------------------------------- flujo de cambios

@app.command()
def propose(
    router: str,
    command: list[str] = typer.Option(..., "--cmd", "-c", help="Comando de configuración (repetible)"),
    reason: str = typer.Option(..., "--reason", "-r", help="Motivo del cambio"),
    verify: list[str] = typer.Option(None, "--verify", "-v",
                                     help='Verificación "ROUTER|comando|regex esperada[|regex que NO debe aparecer]" (repetible)'),
):
    """Registra una propuesta manual (pendiente). Útil para probar y para el 'cambio dañino' de la demo."""
    checks = []
    for item in verify or []:
        parts = item.split("|", 3)
        if len(parts) not in (3, 4):
            _fail(changes.ChangeError(
                f'Formato de --verify inválido: "{item}" (usa ROUTER|comando|regex[|regex ausente])'))
        chk = {"router": parts[0], "command": parts[1], "expect": parts[2]}
        if len(parts) == 4 and parts[3]:
            chk["absent"] = parts[3]
        checks.append(chk)
    try:
        p = changes.save_proposal(router, command, reason, checks, author=audit.current_user())
    except KNOWN_ERRORS as exc:
        _fail(exc)
    _print_proposal(p)
    console.print(f"Para aplicarla: [bold]sdnctl approve {p['id']}[/bold]")


@app.command("changes")
def list_changes():
    """Lista las propuestas, de la más reciente a la más antigua."""
    table = Table("ID", "Router", "Estado", "Autor", "Motivo")
    for p in changes.list_proposals():
        table.add_row(p["id"], p["router"], _status(p["status"]), p["author"], escape(p["reason"][:60]))
    console.print(table)


@app.command("change")
def show_change(pid: str):
    """Muestra el detalle de una propuesta."""
    try:
        _print_proposal(changes.load_proposal(pid))
    except KNOWN_ERRORS as exc:
        _fail(exc)


@app.command()
def approve(pid: str, yes: bool = typer.Option(False, "--yes", "-y", help="No preguntar (solo pruebas)")):
    """Aprobación humana: respalda, aplica y verifica. Si la verificación falla, ofrece revertir."""
    _require_login()
    try:
        p = changes.load_proposal(pid)
    except KNOWN_ERRORS as exc:
        _fail(exc)
    _print_proposal(p)
    if not yes and not typer.confirm(f"¿Aprobar y aplicar estos cambios en {p['router']}?", default=False):
        console.print("Cancelado: no se aplicó nada.")
        raise typer.Exit()
    try:
        with console.status(f"Respaldando, aplicando y verificando (espera hasta {changes.verify_timeout()} s a que la red converja)..."):
            p = changes.approve(pid)
    except KNOWN_ERRORS as exc:
        _fail(exc)
    _print_proposal(p)
    if p["status"] == changes.ROLLED_BACK:
        console.print("[red]El router rechazó un comando; se revirtió automáticamente al respaldo.[/red]")
        console.print(p["apply_output"], markup=False, highlight=False)
    elif p["status"] == changes.VERIFY_FAILED:
        console.print("[red]La verificación falló.[/red]")
        if typer.confirm("¿Revertir al respaldo ahora?", default=True):
            rollback(pid)
    else:
        console.print("[green]Cambio aplicado y verificado.[/green]")


@app.command()
def reject(pid: str, note: str = typer.Option("", "--note", "-n")):
    """Rechaza una propuesta pendiente."""
    _require_login()
    try:
        p = changes.reject(pid, note=note)
    except KNOWN_ERRORS as exc:
        _fail(exc)
    console.print(f"Propuesta {p['id']}: {_status(p['status'])}")


@app.command()
def rollback(pid: str):
    """Revierte el router al respaldo tomado antes de aplicar la propuesta."""
    _require_login()
    try:
        with console.status("Ejecutando configure replace..."):
            p = changes.rollback(pid)
    except KNOWN_ERRORS as exc:
        _fail(exc)
    console.print(f"[cyan]Propuesta {p['id']} revertida con {p['backup']}[/cyan]")


@app.command()
def restore(router: str):
    """Devuelve un router a su estado bueno (configure replace unix:golden.cfg force)."""
    _require_login()
    try:
        with console.status(f"Restaurando {router.upper()} a golden.cfg..."):
            changes.restore_golden(router)
    except KNOWN_ERRORS as exc:
        _fail(exc)
    console.print(f"[green]{router.upper()} restaurado a unix:golden.cfg[/green]")


@app.command()
def log(limit: int = typer.Option(20, "--limit", "-n")):
    """Muestra las últimas acciones de la bitácora."""
    table = Table("Fecha (UTC)", "Usuario", "Acción", "Detalle")
    for e in audit.read_events(limit):
        detail = {k: v for k, v in e.items() if k not in ("ts", "user", "action")}
        table.add_row(e["ts"], e["user"], e["action"], escape(json.dumps(detail, ensure_ascii=False)[:90]))
    console.print(table)


@app.command("costos")
def costos_cmd():
    """Costo del agente: hoy, este mes y total, y el modelo en uso."""
    s = costs.summary()
    table = Table("Periodo", "Costo (USD)", "Consultas", "Tokens")
    for label, key in (("Hoy", "today"), ("Este mes", "month"), ("Total", "all")):
        t = s[key]
        table.add_row(label, f"${t['usd']:.4f}", str(t["queries"]), f"{t['tokens']:,}")
    console.print(table)
    console.print(f"Modelo en uso: [bold]{escape(agent.model_name())}[/bold]  ·  zona horaria {s['timezone']}")
    console.print("[dim]Con el plan Pro no se cobra por consulta: es el costo equivalente en la API.[/dim]")


# ---------------------------------------------------------------- fallas del lab

@fault_app.command("list")
def fault_list():
    """Lista las fallas disponibles y el síntoma que se le da al agente."""
    table = Table("#", "Descripción", "Router", "Síntomas")
    for n, f in faults.FAULTS.items():
        table.add_row(str(n), f"[bold]{escape(f['category'])}[/bold]\n{escape(f['description'])}",
                      ", ".join(f["routers"]), escape(f["symptom"]))
    console.print(table)


@fault_app.command("break")
def fault_break(number: int):
    """Crea la falla N en el lab."""
    try:
        f = faults.break_fault(number)
    except KNOWN_ERRORS as exc:
        _fail(exc)
    console.print(f"[red]Falla {number} creada[/red] ({f['category']}).")
    if f.get("note"):
        console.print(f["note"])
    console.print(f"Síntoma para el agente: [bold]\"{escape(f['symptom'])}\"[/bold]")


@fault_app.command("fix")
def fault_fix(number: int):
    """Repara la falla N restaurando golden.cfg en los routers afectados."""
    try:
        faults.fix_fault(number)
    except KNOWN_ERRORS as exc:
        _fail(exc)
    console.print(f"[green]Falla {number} reparada (golden.cfg restaurado).[/green]")


if __name__ == "__main__":
    app()
