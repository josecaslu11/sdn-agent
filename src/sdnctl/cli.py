"""Northbound: CLI sdnctl.

Comandos de esta primera versión (parte de Jose: red y southbound):
  sdnctl vault-genkey          genera la llave maestra para .env
  sdnctl vault-init            guarda usuario/contraseñas cifrados
  sdnctl routers               lista el inventario
  sdnctl show R1 "show ip ospf neighbor"

Pendientes (parte de la compañera): login, diagnose, changes, approve, reject, rollback, log.
"""
from getpass import getpass

import typer
from rich.console import Console
from rich.table import Table

from . import devices, vault
from .guard import CommandNotAllowed
from .redact import redact

app = typer.Typer(help="Orquestador SDN con agente de IA", no_args_is_help=True)
console = Console()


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
    except (CommandNotAllowed, devices.UnknownRouter, vault.VaultError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1)
    console.print(redact(output))



if __name__ == "__main__":
    app()
