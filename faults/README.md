# Fallas del lab

Las fallas se crean y reparan con la CLI (definidas en `src/sdnctl/faults.py`):

```bash
sdnctl fault list        # categoría, routers y síntoma para el agente
sdnctl fault break 1     # crea la falla
sdnctl fault fix 1       # repara con configure replace unix:golden.cfg force
```

| # | Categoría | Causa |
|---|---|---|
| 1 | Interfaz o direccionamiento | R4 e0/2 con 172.16.40.1/24 |
| 2 | Enrutamiento | `ip ospf hello-interval 30` en R4 e0/0 y e0/1 |
| 3 | Filtrado | ACL FILTRO-LAN de entrada en R1 e0/2 que bloquea ICMP hacia 172.16.4.0/24 |

Al agente se le da solo el síntoma, nunca la causa.
