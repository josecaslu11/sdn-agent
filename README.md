# Network Trooper (NT) · Agente administrador de red

Network Trooper administra un laboratorio de red en EVE-NG desde un solo punto. Un agente de IA
(Claude, mediante el **Claude Agent SDK**) consulta los routers, diagnostica fallas y propone
correcciones. **Ningún cambio llega a un router sin la aprobación de una persona**: antes de aplicar
se respalda la configuración, después se verifica el resultado y siempre se puede revertir.

> Proyecto del Examen Final de Software Defined Networking (SDN). El paquete de Python y el
> comando de terminal se llaman `sdnctl`.

## Contenido

- [Qué hace](#qué-hace)
- [Arquitectura](#arquitectura)
- [Topología del lab](#topología-del-lab)
- [Requisitos](#requisitos)
- [Instalación](#instalación)
- [Configuración](#configuración)
- [Uso desde la terminal](#uso-desde-la-terminal)
- [Interfaz web](#interfaz-web)
- [Flujo de cambios](#flujo-de-cambios)
- [Fallas para la demostración](#fallas-para-la-demostración)
- [Seguridad](#seguridad)
- [Costos del agente](#costos-del-agente)
- [Pruebas](#pruebas)
- [Estructura del repositorio](#estructura-del-repositorio)
- [Solución de problemas](#solución-de-problemas)

## Qué hace

- **Diagnóstico con IA.** Le describes un síntoma ("VPC6 no puede salir de su red") y el agente
  revisa los routers por su cuenta: interfaces, direccionamiento, OSPF y ACL.
- **Chat con el agente.** Después del diagnóstico puedes seguir preguntándole en la misma
  conversación; el agente recuerda lo que ya revisó.
- **Propuestas con aprobación humana.** El agente solo puede *proponer* cambios. Una persona los
  aprueba o rechaza desde la web o la terminal.
- **Respaldo, verificación y reversión.** Antes de aplicar se guarda `unix:pre-<id>.cfg`; después
  se ejecutan las verificaciones (con reintentos mientras OSPF converge); `configure replace`
  devuelve el router al respaldo.
- **Dos interfaces northbound:** la CLI `sdnctl` y una interfaz web.
- **Bitácora y costos:** cada acción queda registrada y cada consulta al agente guarda su costo.

## Arquitectura

```
                    ┌─────────────────────────────────────────────────────────┐
  Operador ────────►│  Northbound: CLI sdnctl  ·  Web (FastAPI, puerto 8000)  │
                    └───────────────────────────┬─────────────────────────────┘
                                                │
                    ┌───────────────────────────▼─────────────────────────────┐
                    │       Orquestador Python (VM Ubuntu "networkagent")       │
                    │                                                          │
   Claude  ◄───────►│  agent.py + tools.py   Agente: herramientas de lectura   │
 (Agent SDK)        │                        + propose_change                  │
                    │  guard.py              Lista blanca de comandos          │
                    │  redact.py             Oculta secretos antes de enviar   │
                    │  changes.py            Propuesta → aprobación → respaldo │
                    │                        → aplicar → verificar → revertir  │
                    │  auth.py · vault.py    Login (bcrypt) · credenciales     │
                    │                        cifradas (Fernet)                 │
                    │  audit.py · costs.py   Bitácora JSONL · costos           │
                    └───────────────────────────┬─────────────────────────────┘
                                                │ Southbound: SSH (Netmiko)
                                                │ red de gestión 10.99.99.0/24
                    ┌───────────────────────────▼─────────────────────────────┐
                    │           EVE-NG: R1–R4 (Cisco IOL, OSPF área 0)          │
                    └─────────────────────────────────────────────────────────┘
```

- **Agente:** corre con el Claude Agent SDK **sin herramientas integradas** (`tools=[]`, y
  `disallowed_tools` bloquea Bash, Read, Write, Edit, WebFetch y WebSearch). Solo ve las
  herramientas definidas en `tools.py`, todas de lectura, más `propose_change`, que registra una
  propuesta sin tocar el router.
- **Southbound:** `devices.run_show()` es la única puerta de lectura y pasa por la lista blanca.
  La escritura vive solo en `changes.py`, y solo se ejecuta tras la aprobación humana.

## Topología del lab

![Topología del lab en EVE-NG](docs/topologia-eve-ng.png)
Cuatro routers Cisco IOL en cuadrado (R1–R2, R2–R4, R4–R3, R3–R1) con OSPF 1 área 0 configurado
por interfaz. Las LAN están en R1 y R4. La interfaz **Ethernet0/3** de cada router es de gestión
fuera de banda: va a la nube *Cloud1* de EVE-NG y **no participa en OSPF**, así el orquestador
sigue llegando a los routers aunque se rompa el enrutamiento.

| Enlace | Subred | Extremo A | Extremo B |
|---|---|---|---|
| R1–R2 | 10.10.12.0/30 | R1 e0/0 .1 | R2 e0/0 .2 |
| R1–R3 | 10.10.13.0/30 | R1 e0/1 .1 | R3 e0/0 .2 |
| R2–R4 | 10.10.24.0/30 | R2 e0/1 .1 | R4 e0/0 .2 |
| R3–R4 | 10.10.34.0/30 | R3 e0/1 .1 | R4 e0/1 .2 |

| Router | LAN (e0/2) | Loopback0 (router-id) | Gestión (e0/3) |
|---|---|---|---|
| R1 | 172.16.1.1/24 (VPC5 = 172.16.1.10) | 1.1.1.1/32 | 10.99.99.11/24 |
| R2 | — | 2.2.2.2/32 | 10.99.99.12/24 |
| R3 | — | 3.3.3.3/32 | 10.99.99.13/24 |
| R4 | 172.16.4.1/24 (VPC6 = 172.16.4.10) | 4.4.4.4/32 | 10.99.99.14/24 |
| Orquestador | — | — | 10.99.99.100/24 |

## Requisitos

| Componente | Detalle |
|---|---|
| EVE-NG | Con un segundo adaptador en una red *host-only* (VMnet2) que aparece como `pnet1`, la nube **Cloud1** |
| Routers | Cisco IOL con usuario local `privilege 15`, SSH v2 (RSA 2048) y `unix:golden.cfg` guardado |
| VM orquestador | Ubuntu Server 24.04, Python 3.10+, un adaptador NAT (internet) y otro en VMnet2 (gestión) |
| Claude | Claude Code con sesión iniciada (`claude` → `/login`) **o** la variable `ANTHROPIC_API_KEY` |
| Opcional | Tailscale en la VM como *subnet router* de 10.99.99.0/24 para trabajar en remoto |

### Configuración mínima de cada router (Day-0)

```
hostname R1
ip domain-name lab.local
username admin privilege 15 secret <CLAVE>
enable secret <CLAVE_ENABLE>
interface Ethernet0/3
 ip address 10.99.99.11 255.255.255.0
 no shutdown
crypto key generate rsa general-keys modulus 2048
ip ssh version 2
line vty 0 4
 login local
 transport input ssh
```

Después de configurar interfaces y OSPF, guarda el estado bueno de cada router:

```
copy running-config unix:golden.cfg
```

## Instalación

En la VM orquestador:

```bash
sudo apt update && sudo apt install -y python3-venv python3-pip git
git clone git@github.com:josecaslu11/sdn-agent.git
cd sdn-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,web]"
```

`.[dev,web]` instala también la interfaz web (FastAPI, Uvicorn, Jinja2) y las pruebas (pytest).

### Claude

Con una suscripción de Claude (por ejemplo Pro), inicia sesión una vez en la VM:

```bash
curl -fsSL https://claude.ai/install.sh | bash
claude          # luego /login con la cuenta de Claude
```

En ese caso **no** definas `ANTHROPIC_API_KEY`: si existe, el SDK usa la llave en lugar de la
sesión. Para usar la API, define `ANTHROPIC_API_KEY` en el entorno; el código es el mismo.

## Configuración

### 1. Variables de entorno

```bash
cp .env.example .env
nano .env
```

| Variable | Para qué sirve | Valor por defecto |
|---|---|---|
| `SDN_VAULT_KEY` | Llave maestra que descifra `secrets/credentials.enc` | — (obligatoria) |
| `SDN_AGENT_MODEL` | Modelo del agente (`haiku`, `sonnet`, …) | `haiku` |
| `SDN_VERIFY_TIMEOUT` | Segundos que esperan las verificaciones a que la red converja | `90` |
| `SDN_WEB_SECRET` | Llave de las cookies de la web; si falta, las sesiones se cierran al reiniciar | aleatoria |
| `SDN_WEB_SESSION_MIN` | Minutos que dura la sesión web | `30` |
| `SDN_TZ` | Zona horaria de los totales de Costos | `America/Guatemala` |

`.env` está en `.gitignore`: **nunca se sube al repositorio**.

### 2. Credenciales de los routers (cifradas)

```bash
sdnctl vault-genkey     # imprime una llave: cópiala en .env como SDN_VAULT_KEY=
sdnctl vault-init       # pide usuario, contraseña SSH y enable secret, y los cifra
```

Las credenciales quedan cifradas con Fernet en `secrets/credentials.enc` y solo se descifran en
memoria al conectarse.

### 3. Usuario de la CLI y de la web

```bash
sdnctl user-add -u operador # contraseña de al menos 12 caracteres (hash bcrypt)
sdnctl login -u operador    # la sesión de la CLI dura 8 horas
```

El mismo usuario sirve para entrar a la web.

### 4. SSH hacia IOL

Cisco IOL solo ofrece algoritmos de intercambio de llaves SHA-1. Por eso `pyproject.toml` fija
**Paramiko `>=3.4,<4`** (Paramiko 4 y posteriores los eliminaron). Para entrar a mano desde la VM,
agrega a `~/.ssh/config`:

```
Host 10.99.99.*
    User admin
    KexAlgorithms +diffie-hellman-group14-sha1,diffie-hellman-group-exchange-sha1
    HostKeyAlgorithms +ssh-rsa
    PubkeyAcceptedAlgorithms +ssh-rsa
```

## Uso desde la terminal

| Comando | Qué hace |
|---|---|
| `sdnctl routers` | Lista el inventario (sin credenciales) |
| `sdnctl show R1 "show ip ospf neighbor"` | Ejecuta un comando de lectura (pasa por la lista blanca) |
| `sdnctl diagnose "<síntoma>"` | El agente diagnostica y, si encuentra la causa, registra una propuesta |
| `sdnctl changes` | Lista las propuestas |
| `sdnctl change <id>` | Detalle de una propuesta |
| `sdnctl approve <id>` | Aprobación humana: respalda, aplica y verifica; ofrece revertir si falla |
| `sdnctl reject <id>` | Rechaza una propuesta pendiente |
| `sdnctl rollback <id>` | `configure replace` al respaldo de esa propuesta |
| `sdnctl restore R1` | Devuelve un router a `unix:golden.cfg` |
| `sdnctl propose R1 -c "<cmd>" -r "<motivo>" -v "<verificación>"` | Propuesta manual, por ejemplo el cambio dañino de la demo |
| `sdnctl log` | Bitácora |
| `sdnctl costos` | Costo del agente: hoy, mes y total, y el modelo en uso |
| `sdnctl fault list`, `fault break N`, `fault fix N` | Lista, crea o repara las fallas del lab |
| `sdnctl login`, `logout`, `user-add` | Sesión y usuarios |
| `sdnctl vault-genkey`, `vault-init` | Llave maestra y credenciales cifradas |

La verificación de `--verify` / `-v` tiene el formato `ROUTER|comando|regex esperada` y,
opcionalmente, `|regex que NO debe aparecer`. Por ejemplo:
`-v "R1|show access-lists FILTRO-LAN|permit ip any any|deny icmp"`.

Ejemplo completo:

```bash
sdnctl fault break 3
sdnctl diagnose "VPC5 no puede hacer ping a VPC6, pero el enrutamiento parece bien"
sdnctl approve <id>
sdnctl fault fix 3
```

## Interfaz web

Arranque, desde la carpeta del proyecto y con el entorno virtual activo:

```bash
cd ~/sdn-agent
pkill -f "sdnctl.web:app"
nohup uvicorn sdnctl.web:app --host 0.0.0.0 --port 8000 > web.log 2>&1 &
```

Se abre en `http://<IP-de-la-VM>:8000`, por ejemplo con la IP NAT de la VM o con su IP de
Tailscale. La web va por HTTP: está pensada para la red del laboratorio o para un túnel cifrado
como Tailscale, no para exponerse a internet.

| Pestaña | Contenido |
|---|---|
| **Routers** | Estado actual de cada router: interfaces (IP y estado up/down) y vecinos OSPF |
| **Diagnóstico** | Chat con el agente. Las propuestas aparecen bajo la respuesta que las creó, con Aprobar, Rechazar y Revertir. Enter envía; Shift+Enter hace una línea nueva |
| **Propuestas** | Todas las propuestas, su estado, verificaciones e historial |
| **Fallas** | Las 3 fallas del lab con su descripción, los comandos y los botones Romper y Reparar |
| **Bitácora** | Registro de acciones |
| **Costos** | Gasto de la sesión, del día, del mes y total; modelo en uso; últimas consultas |

Cada diagnóstico se guarda y tiene su propia dirección (`/diagnostico/<id>`): recargar la página
no vuelve a ejecutar el agente.

## Flujo de cambios

```
pendiente ──Aprobar──► respaldo unix:pre-<id>.cfg ──► aplicar ──► verificar ──► verificado
    │                                                   │             │
    │                                  IOS rechaza un comando         └─ falla ─► fallo_verificacion
    │                                  (% Invalid…): se revierte solo                   │
    └──Rechazar──► rechazado                                             Revertir ──► revertido
```

- **Propuesta:** la registra el agente, o una persona con `sdnctl propose`. No toca el router.
- **Validación:** se rechazan `reload`, `write`, `erase`, cambios de usuarios, `line vty`,
  `ip ssh`, `aaa`, `no router ospf`, `do …` y cualquier cambio en la interfaz de gestión
  Ethernet0/3, aunque los apruebe una persona.
- **Verificación:** cada propuesta incluye comprobaciones de solo lectura con una expresión que
  debe aparecer (`expect`) y, si hace falta, una que ya **no** debe aparecer (`absent`). Las que
  fallan se repiten cada 10 s hasta `SDN_VERIFY_TIMEOUT`, para dar tiempo a que OSPF converja.
- **Reversión:** `configure replace unix:pre-<id>.cfg force`.

## Fallas para la demostración

| # | Tipo | Qué cambia | Síntoma que se le da al agente |
|---|---|---|---|
| 1 | Interfaz o direccionamiento | R4 e0/2 pasa de 172.16.4.1/24 a 172.16.40.1/24 | "VPC6 no puede salir de su red" |
| 2 | Enrutamiento (OSPF) | `ip ospf hello-interval 30` en R4 e0/0 y e0/1 | "La LAN de R1 perdió conectividad con la LAN de R4" |
| 3 | Filtrado (ACL) | ACL `FILTRO-LAN` de entrada en R1 e0/2 que bloquea ICMP hacia 172.16.4.0/24 | "VPC5 no puede hacer ping a VPC6, pero el enrutamiento parece bien" |

Al agente se le da **solo el síntoma**, nunca la causa. `fault fix N` restaura `golden.cfg` en el
router afectado.

## Seguridad

| Requisito | Cómo se cumple |
|---|---|
| Usuario y contraseña | Usuarios con hash bcrypt (mínimo 12 caracteres); sesión de 8 h en la CLI y de 30 min en la web |
| Credenciales cifradas | Fernet; la llave maestra vive en `.env`, fuera del repositorio |
| Comandos limitados para la IA | Sin herramientas integradas del SDK; lista blanca `show` / `ping` / `traceroute` en `guard.py`; las propuestas pasan por una lista negra |
| Aprobación humana | `propose_change` solo registra; aplicar exige `approve` en la CLI o el botón en la web, con confirmación |
| Secretos ocultos para la IA | `redact.py` reemplaza contraseñas, secretos, comunidades SNMP y llaves por `<REDACTED>` antes de enviar cualquier salida a Claude |
| Registro de acciones | `logs/audit.jsonl`: logins, cada herramienta que usa el agente, propuestas, aprobaciones, respaldos, verificaciones y reversiones |

Nunca se suben al repositorio `.env`, `secrets/`, `backups/`, `logs/` ni `data/`.

## Costos del agente

Cada consulta guarda en `data/costs.jsonl` el costo que reporta el Agent SDK (`total_cost_usd`),
los tokens, el modelo, el usuario y la conversación. La pestaña **Costos** y `sdnctl costos`
muestran los totales. Con una suscripción de Claude no se cobra por consulta: la cifra es el costo
equivalente en la API y se descuenta del límite del plan.

## Pruebas

```bash
pytest -q
```

Las pruebas no necesitan el lab ni Claude: los routers, la conexión SSH y el agente se simulan.
Cubren la lista blanca, el filtro de secretos, el flujo de cambios (respaldo, verificación con
reintentos, `absent`, reversión automática y manual), las fallas, el login, el agente y la web.

## Estructura del repositorio

```
sdn-agent/
  README.md · pyproject.toml · .env.example · .gitignore
  inventory/devices.yaml      Routers e IP de gestión (sin credenciales)
  prompts/diagnostico.md      Instrucciones del agente
  faults/README.md            Descripción de las fallas
  src/sdnctl/
    cli.py                    CLI (Typer)
    web.py                    Interfaz web (FastAPI)
    agent.py · tools.py       Agente con Claude Agent SDK y sus herramientas
    devices.py · guard.py     SSH con Netmiko y lista blanca
    redact.py                 Filtro de secretos
    changes.py                Propuestas, aprobación, respaldo, verificación y reversión
    faults.py                 Fallas del lab
    auth.py · vault.py        Login y credenciales cifradas
    audit.py · costs.py       Bitácora y costos
    parsers.py                Tablas de la pestaña Routers
  web/templates/              Plantillas HTML
  tests/                      Pruebas (pytest)
  secrets/ backups/ logs/     Datos locales (ignorados por Git)
```

## Solución de problemas

| Síntoma | Causa y solución |
|---|---|
| `Incompatible ssh peer (no acceptable kex algorithm)` | Se instaló Paramiko 4 o posterior. Ejecuta `pip install "paramiko>=3.4,<4"` |
| `no matching key exchange method` al usar `ssh` a mano | Falta el bloque de `~/.ssh/config` de la sección [SSH hacia IOL](#4-ssh-hacia-iol) |
| `La sesión expiró. Ejecuta: sdnctl login` | La sesión de la CLI dura 8 h; vuelve a iniciar sesión |
| La web pide login después de reiniciarla | Define `SDN_WEB_SECRET` en `.env` para que las cookies sobrevivan al reinicio |
| `No se pudo descifrar: SDN_VAULT_KEY no coincide` | La llave de `.env` cambió; genera otra y repite `sdnctl vault-init` |
| Una verificación de OSPF falla aunque el cambio sea correcto | Aumenta `SDN_VERIFY_TIMEOUT`: OSPF tarda en volver a formar vecinos |
| `show access-lists <nombre>` sale vacío | El nombre de la ACL distingue mayúsculas; escríbelo igual que en el router |
| El ping desde un router no detecta una ACL de entrada | El tráfico que nace en el router no entra por esa interfaz; prueba desde la VPC |

## Autores

- Jose Carlos Castillo Luarca
- Monica Jose Par Robles
