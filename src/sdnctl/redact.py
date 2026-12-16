"""Filtro de secretos: se aplica a TODA salida antes de enviarla a Claude."""
import re

MASK = "<REDACTED>"

# Cada patrón conserva la parte inicial (grupo 1) y oculta el resto de la línea.
_PATTERNS = [
    re.compile(r"^(\s*username\s+\S+.*?\b(?:secret|password)\s+(?:\d\s+)?).*$", re.I | re.M),
    re.compile(r"^(\s*enable\s+(?:secret|password)\s+(?:\d\s+)?).*$", re.I | re.M),
    re.compile(r"^(\s*(?:password|secret)\s+(?:\d\s+)?).*$", re.I | re.M),
    re.compile(r"^(\s*snmp-server\s+(?:community|user)\s+).*$", re.I | re.M),
    re.compile(r"^(\s*(?:crypto\s+isakmp\s+key|pre-shared-key|key-string|key)\s+).*$", re.I | re.M),
    re.compile(r"^(\s*(?:tacacs-server|radius-server)\s+.*?\bkey\s+).*$", re.I | re.M),
    re.compile(r"^(\s*ip\s+ospf\s+(?:authentication-key|message-digest-key\s+\d+\s+md5)\s+(?:\d\s+)?).*$", re.I | re.M),
]


def redact(text: str) -> str:
    """Reemplaza contraseñas, llaves y comunidades por <REDACTED>."""
    for pattern in _PATTERNS:
        text = pattern.sub(lambda m: m.group(1) + MASK, text)
    return text
