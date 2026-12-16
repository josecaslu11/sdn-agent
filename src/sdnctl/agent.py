"""Agente de diagnóstico con el Claude Agent SDK. (Parte de la compañera)

Pistas:
- Definir herramientas con @tool + create_sdk_mcp_server; cada una llama a devices.run_show()
  y devuelve redact(salida).
- ClaudeAgentOptions(tools=[], disallowed_tools=[...], mcp_servers=..., allowed_tools=[...],
  model=os.getenv("SDN_AGENT_MODEL", "haiku"), system_prompt=..., hooks=PreToolUse -> audit.log_event).
- La herramienta propose_change SOLO registra la propuesta (ya implementado en changes.py):

      from .changes import save_proposal, ChangeError
      p = save_proposal(
          router="R1",
          commands=["interface Ethernet0/2", "no ip access-group FILTRO-LAN in"],
          reason="La ACL FILTRO-LAN bloquea ICMP hacia 172.16.4.0/24",
          checks=[{"router": "R1", "command": "ping 172.16.4.10 source Ethernet0/2",
                   "expect": "Success rate is [1-9]"}],
          author="agente",
      )
      # devolver a Claude: f"Propuesta {p['id']} registrada. Espera aprobación humana."
      # Si lanza ChangeError (comando prohibido), devolver el mensaje a Claude para que proponga otro.

- La persona aplica con:  sdnctl approve <id>   (respaldo -> aplicar -> verificar -> ofrece rollback)
"""
