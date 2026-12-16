"""Lista blanca de comandos de solo lectura que el agente puede ejecutar."""

# Prefijos permitidos (en minúsculas, ya normalizados)
ALLOWED_PREFIXES = ("show ", "ping ", "traceroute ")

# Palabras que nunca pueden aparecer, aunque el comando empiece con "show"
FORBIDDEN_WORDS = (
    "configure", "conf t", "reload", "write", "erase", "delete",
    "copy", "debug", "clear", "format", "squeeze", "crypto key zeroize",
    "username", "enable",
)


class CommandNotAllowed(Exception):
    """El comando no pasa la lista blanca."""


def normalize(command: str) -> str:
    return " ".join(command.strip().lower().split())


def check_command(command: str) -> str:
    """Devuelve el comando normalizado si es de solo lectura; si no, lanza CommandNotAllowed."""
    if "\n" in command or "\r" in command:
        raise CommandNotAllowed("No se permiten varios comandos en una sola llamada")
    cmd = normalize(command)
    if not cmd.startswith(ALLOWED_PREFIXES):
        raise CommandNotAllowed(f"Solo se permiten comandos show, ping o traceroute: '{command}'")
    for word in FORBIDDEN_WORDS:
        if word in cmd:
            raise CommandNotAllowed(f"Palabra prohibida '{word}' en: '{command}'")
    return cmd
