"""Agente de diagnóstico con el Claude Agent SDK (parte de la compañera).

- Sin herramientas integradas (tools=[]): solo las de tools.py, todas de lectura salvo propose_change.
- disallowed_tools bloquea Bash, Read, Write, Edit, WebFetch y WebSearch.
- Cada herramienta que intenta usar el agente pasa por el hook PreToolUse -> bitácora.
- El agente nunca aplica cambios: solo registra propuestas con propose_change.
- Usa la sesión del plan Pro (`claude /login`); no hace falta ANTHROPIC_API_KEY.
"""
import asyncio
import os

from claude_agent_sdk import ClaudeAgentOptions, HookMatcher, ResultMessage, query

from . import ROOT, audit
from .tools import ALLOWED_TOOL_NAMES, SERVER, SERVER_NAME

PROMPT_FILE = ROOT / "prompts" / "diagnostico.md"
DISALLOWED = ["Bash", "Read", "Write", "Edit", "WebFetch", "WebSearch"]
DEFAULT_MODEL = "haiku"
MAX_TURNS = 15


def load_system_prompt() -> str:
    return PROMPT_FILE.read_text(encoding="utf-8")


def model_name() -> str:
    return os.getenv("SDN_AGENT_MODEL", DEFAULT_MODEL)


async def log_tool_use(input_data, tool_use_id, context) -> dict:
    """Hook PreToolUse: registra cada herramienta que el agente intenta usar. No bloquea."""
    audit.log_event(
        "herramienta_agente",
        tool=input_data.get("tool_name"),
        tool_input=input_data.get("tool_input"),
        tool_use_id=tool_use_id,
        author="agente",
    )
    return {}


def build_options(model: str | None = None) -> ClaudeAgentOptions:
    return ClaudeAgentOptions(
        tools=[],
        disallowed_tools=DISALLOWED,
        allowed_tools=ALLOWED_TOOL_NAMES,  # solo aprueba; la restricción real es tools=[] + disallowed
        mcp_servers={SERVER_NAME: SERVER},
        model=model or model_name(),
        system_prompt=load_system_prompt(),
        max_turns=MAX_TURNS,
        hooks={"PreToolUse": [HookMatcher(hooks=[log_tool_use])]},
    )


async def diagnose(symptom: str, model: str | None = None) -> str:
    """Recibe SOLO el síntoma (sin pistas de la causa) y devuelve el diagnóstico del agente."""
    symptom = symptom.strip()
    if not symptom:
        raise ValueError("El síntoma no puede estar vacío")
    audit.log_event("diagnostico_inicio", symptom=symptom, author="agente")
    final_text = ""
    async for message in query(prompt=symptom, options=build_options(model)):
        if isinstance(message, ResultMessage):
            if message.is_error:
                audit.log_event("diagnostico_error", detalle=message.result, author="agente")
                raise RuntimeError(message.result or "El agente terminó con error")
            final_text = message.result or ""
    audit.log_event("diagnostico_fin", author="agente")
    return final_text


def run_diagnosis(symptom: str, model: str | None = None) -> str:
    """Envoltorio síncrono para la CLI."""
    return asyncio.run(diagnose(symptom, model))
