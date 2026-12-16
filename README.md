# sdn-agent

Plataforma que administra un lab de EVE-NG desde un punto central, con un agente de IA
(Claude Agent SDK) que consulta los routers, diagnostica fallas y propone correcciones.
**Una persona siempre aprueba los cambios** antes de aplicarlos.

> Proyecto del Examen Final de Software Defined Networking (SDN).

## Arquitectura

```
Operador -> CLI sdnctl (northbound)
              -> Orquestador Python (agente, guardias, flujo de cambios, bitácora)
                   <-> Claude (Agent SDK)
              -> SSH con Netmiko (southbound, red de gestión 10.99.99.0/24)
                   -> R1-R4 en EVE-NG (OSPF área 0)
```

## Topología del lab

| Router | e0/0 | e0/1 | LAN (e0/2) | Loopback0 | Gestión (e0/3) |
|---|---|---|---|---|---|
| R1 | 10.10.12.1/30 → R2 | 10.10.13.1/30 → R3 | 172.16.1.1/24 | 1.1.1.1/32 | 10.99.99.11/24 |
| R2 | 10.10.12.2/30 → R1 | 10.10.24.1/30 → R4 | — | 2.2.2.2/32 | 10.99.99.12/24 |
| R3 | 10.10.13.2/30 → R1 | 10.10.34.1/30 → R4 | — | 3.3.3.3/32 | 10.99.99.13/24 |
| R4 | 10.10.24.2/30 → R2 | 10.10.34.2/30 → R3 | 172.16.4.1/24 | 4.4.4.4/32 | 10.99.99.14/24 |

La interfaz de gestión e0/3 no participa en OSPF, para que el orquestador siga llegando a los
routers aunque se rompa el enrutamiento.

## Requisitos

- Ubuntu Server 24.04 con Python 3.10 o superior y acceso SSH a la red de gestión.
- Routers Cisco IOL con usuario local, SSH v2 y `unix:golden.cfg` guardado.
- Claude Code con sesión iniciada (`claude` → `/login`) o la variable `ANTHROPIC_API_KEY`.

## Instalación

```bash
git clone git@github.com:josecaslu11/sdn-agent.git
cd sdn-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Configuración de credenciales (cifradas)

```bash
cp .env.example .env
sdnctl vault-genkey          # copia la llave a .env como SDN_VAULT_KEY
sdnctl vault-init            # pide usuario y contraseñas y las cifra en secrets/credentials.enc
```

`.env` y `secrets/` están en `.gitignore`: nunca se suben al repositorio.

## Uso

```bash
sdnctl routers
sdnctl show R1 "show ip ospf neighbor"
sdnctl show R1 "configure terminal"   # bloqueado por la lista blanca
```

### Flujo de cambios con aprobación humana

```bash
# 1. Propuesta (la crea el agente o una persona); no toca el router
sdnctl propose R1 -c "interface Ethernet0/2" -c "no ip access-group FILTRO-LAN in" \
  -r "Quitar ACL que bloquea ICMP" \
  -v "R1|ping 172.16.4.10 source Ethernet0/2|Success rate is [1-9]"

sdnctl changes                # lista de propuestas
sdnctl change <id>            # detalle
sdnctl approve <id>           # confirma -> respaldo unix:pre-<id>.cfg -> aplica -> verifica
sdnctl rollback <id>          # configure replace unix:pre-<id>.cfg force
sdnctl reject <id>
sdnctl restore R4             # vuelve a unix:golden.cfg
sdnctl log                    # bitácora (logs/audit.jsonl)
```

Las propuestas nunca aceptan `reload`, `write`, cambios de usuarios, `line vty`, `ip ssh`,
`no router ospf` ni cambios en la interfaz de gestión Ethernet0/3. Si el router rechaza un
comando, el cambio se revierte automáticamente.

### Fallas del lab

```bash
sdnctl fault list
sdnctl fault break 3
sdnctl fault fix 3
```

## Pruebas

```bash
pytest
```

## Estado

- [x] Southbound con Netmiko, lista blanca, filtro de secretos y credenciales cifradas
- [ ] Agente con Claude Agent SDK
- [x] Flujo de cambios: aprobación, respaldo, verificación y rollback
- [x] Bitácora JSONL y fallas del lab
- [ ] Login de la CLI
