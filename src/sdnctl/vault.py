"""Credenciales cifradas con Fernet.

- La llave maestra vive en la variable de entorno SDN_VAULT_KEY (archivo .env, fuera de Git).
- Las credenciales viven cifradas en secrets/credentials.enc (también fuera de Git).
- Se descifran solo en memoria, nunca se imprimen.
"""
import json
import os

from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv

from . import ROOT

VAULT_FILE = ROOT / "secrets" / "credentials.enc"


class VaultError(Exception):
    pass


def generate_key() -> str:
    return Fernet.generate_key().decode()


def _fernet() -> Fernet:
    load_dotenv(ROOT / ".env")
    key = os.getenv("SDN_VAULT_KEY")
    if not key:
        raise VaultError("Falta SDN_VAULT_KEY en .env (genérala con: sdnctl vault-genkey)")
    return Fernet(key.encode())


def save_credentials(username: str, password: str, secret: str) -> None:
    data = json.dumps({"username": username, "password": password, "secret": secret}).encode()
    VAULT_FILE.parent.mkdir(parents=True, exist_ok=True)
    VAULT_FILE.write_bytes(_fernet().encrypt(data))
    os.chmod(VAULT_FILE, 0o600)


def load_credentials() -> dict:
    if not VAULT_FILE.exists():
        raise VaultError("No existe secrets/credentials.enc (créalo con: sdnctl vault-init)")
    try:
        return json.loads(_fernet().decrypt(VAULT_FILE.read_bytes()))
    except InvalidToken as exc:
        raise VaultError("No se pudo descifrar: SDN_VAULT_KEY no coincide") from exc
