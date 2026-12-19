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

from . import ROOT, audit, costs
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


def build_options(model: str | None = None, resume: str | None = None) -> ClaudeAgentOptions:
    """Opciones del agente. Con `resume` continúa una conversación anterior (misma sesión)."""
    return ClaudeAgentOptions(
        resume=resume,
        tools=[],
        disallowed_tools=DISALLOWED,
        allowed_tools=ALLOWED_TOOL_NAMES,  # solo aprueba; la restricción real es tools=[] + disallowed
        mcp_servers={SERVER_NAME: SERVER},
        model=model or model_name(),
        system_prompt=load_system_prompt(),
        max_turns=MAX_TURNS,
        hooks={"PreToolUse": [HookMatcher(hooks=[log_tool_use])]},
    )


async def ask(message: str, session_id: str | None = None, model: str | None = None,
              user: str | None = None, conversation: str | None = None) -> dict:
    """Envía un mensaje al agente. Con session_id continúa esa conversación.

    Devuelve {"text", "session_id", "cost_usd", "model"}. Cada consulta queda en data/costs.jsonl.
    El agente tiene las mismas herramientas en cada mensaje: solo lectura + propose_change.
    """
    message = message.strip()
    if not message:
        raise ValueError("El mensaje no puede estar vacío")
    used_model = model or model_name()
    audit.log_event("agente_mensaje", message=message, resumed=bool(session_id), author="agente")
    final_text, sid, cost = "", session_id, None
    async for msg in query(prompt=message, options=build_options(used_model, resume=session_id)):
        if isinstance(msg, ResultMessage):
            cost = msg.total_cost_usd
            try:
                costs.record(cost, used_model, msg.usage, user=user, conversation=conversation,
                             models_used=sorted((msg.model_usage or {}).keys()))
            except Exception:  # el registro de costos nunca debe tumbar una consulta
                pass
            if msg.is_error:
                audit.log_event("agente_error", detalle=msg.result, author="agente")
                raise RuntimeError(msg.result or "El agente terminó con error")
            final_text = msg.result or ""
            sid = msg.session_id or sid
    audit.log_event("agente_respuesta", resumed=bool(session_id), cost_usd=cost, author="agente")
    return {"text": final_text, "session_id": sid, "cost_usd": cost, "model": used_model}


async def diagnose(symptom: str, model: str | None = None, user: str | None = None) -> str:
    """Recibe SOLO el síntoma (sin pistas de la causa) y devuelve el diagnóstico del agente."""
    symptom = symptom.strip()
    if not symptom:
        raise ValueError("El síntoma no puede estar vacío")
    audit.log_event("diagnostico_inicio", symptom=symptom, author="agente")
    reply = await ask(symptom, model=model, user=user)
    audit.log_event("diagnostico_fin", author="agente")
    return reply["text"]


def run_diagnosis(symptom: str, model: str | None = None, user: str | None = None) -> str:
    """Envoltorio síncrono para la CLI."""
    return asyncio.run(diagnose(symptom, model, user=user))
