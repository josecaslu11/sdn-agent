"""Flujo de cambios: propuesta -> aprobación -> respaldo -> aplicar -> verificar -> rollback. (Parte de Jose)

Ya probado en el lab:
- Respaldo:  copy running-config unix:pre-<id>.cfg
- Rollback:  configure replace unix:pre-<id>.cfg force   -> "Rollback Done"
"""
