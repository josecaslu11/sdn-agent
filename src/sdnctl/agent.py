"""Agente de diagnóstico con el Claude Agent SDK. (Parte de la compañera)

Pistas:
- Definir herramientas con @tool + create_sdk_mcp_server; cada una llama a devices.run_show()
  y devuelve redact(salida).
- ClaudeAgentOptions(tools=[], disallowed_tools=[...], mcp_servers=..., allowed_tools=[...],
  model=os.getenv("SDN_AGENT_MODEL", "haiku"), system_prompt=..., hooks=PreToolUse -> audit).
- propose_change solo llama a changes.save_proposal(); nunca aplica nada.
"""
