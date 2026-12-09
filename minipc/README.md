# Mini PC del agente del tablero

Kit para instalar Ubuntu Server 26.04.1 **por red, sin USB**, en el mini PC (MAC `00:d8:61:7a:c5:ac`) y dejarlo
listo para hacer de agente del tablero en lugar del portátil, encendiéndose solo cuando hace falta.

Todo corre en el portátil actual **sin sudo** (Docker con red de host). Los datos generados (ISO, árbol TFTP,
configuración ya rellena) van a `~/minipc-pxe`, fuera del repo. La clave SSH es `~/.ssh/id_ed25519_minipc` y la
contraseña del usuario en el mini PC, `~/.config/minipc/clave`.

## Cómo funciona

```text
 mini PC                         portátil (192.168.1.138)                       router
 ───────                         ────────────────────────                       ──────
 arranca por red ── DHCP ──────────────────────────────────────────────────────▶ le da IP
                 ◀─ proxy-DHCP: "arranca bootx64.efi" ── dnsmasq (solo su MAC)
                 ── TFTP shim → grub → kernel+initrd ─▶ dnsmasq
                 ── HTTP ubuntu.iso + autoinstall ────▶ nginx :8085
 instala Ubuntu (borra el disco), al final ── GET /instalado ─▶ vigilante: desarma el PXE
 reinicia desde el disco
                 ◀── SSH: provisionar.sh ─────────────── vigilante (mise, node, python, Claude Code, agente…)
                                                         para el servidor PXE y avisa por ntfy
```

- **dnsmasq en modo proxy-DHCP**: el router sigue repartiendo IPs. dnsmasq solo añade la información de
  arranque y **solo a la MAC del mini PC** (`dhcp-ignore=tag:!minipc`), así que no afecta a ningún otro equipo.
- **UEFI y BIOS**: shim + GRUB firmados por Canonical (válidos con Secure Boot) y pxelinux para BIOS antiguas.
- **Verificación**: la ISO se comprueba con el `SHA256SUMS` oficial. El tarball netboot no tiene suma publicada,
  así que se comprueba que su kernel, initrd y shim son idénticos a los de la ISO.
- **Sin bucles de reinstalación**: en cuanto el instalador avisa (`/instalado`), el vigilante cambia el menú de
  red a "arrancar del disco". En el sistema instalado, `minipc-orden-arranque` pone `ubuntu` el primero en UEFI.

## Requisitos del mini PC (BIOS/UEFI)

| Ajuste | Valor | Para qué |
|---|---|---|
| Network Stack / PXE Boot / "Boot from LAN" | **Activado** | arrancar el instalador por red |
| Orden de arranque | red (IPv4 PXE) antes que el disco, **o** disco vacío | que coja el instalador |
| Wake on LAN / "Power On by PCI-E" / "Resume by LAN" | **Activado** | encenderlo a distancia |
| ErP / EuP / Deep Sleep | **Desactivado** | si está activo, la tarjeta se apaga del todo y WoL no funciona |
| Restore on AC power loss | a gusto (p. ej. *Power On*) | que vuelva solo tras un apagón |
| Secure Boot | da igual | shim y GRUB van firmados |

**RAM mínima: 8 GB.** El instalador descarga la ISO (2,9 GB) en un tmpfs que ocupa la mitad de la RAM: con
6 GB falla ("No space left on device"; comprobado en la VM de prueba).

## Uso

```bash
cd minipc
./preparar-pxe.sh            # descarga y verifica Ubuntu, genera claves y configuración (una vez)
./servidor-pxe.sh arrancar   # dnsmasq + nginx + vigilante; queda "armado" esperando al mini PC
./despertar.py               # intenta encenderlo por WoL; si no responde, pulsa su botón de encendido
tail -f ~/minipc-pxe/vigilante.log
```

Lo demás va solo: se instala (unos 10-15 min), reinicia, el vigilante entra por SSH y lo aprovisiona
(`~/minipc-pxe/provisionar.log`), para el servidor PXE y avisa por ntfy.

Después, para que el agente pase del portátil al mini PC (nunca los dos a la vez):

```bash
./cambiar-agente.sh minipc     # y para volver: ./cambiar-agente.sh portatil
./cambiar-agente.sh estado
```

No lo lances desde una tarea del propio agente: pararía el agente que la está ejecutando.

Otras órdenes:

| Orden | Qué hace |
|---|---|
| `./servidor-pxe.sh estado` / `logs` | estado del servidor, el vigilante y los registros de dnsmasq y nginx |
| `./servidor-pxe.sh armar` | volver a instalar en el próximo arranque por red (**borra el disco**) |
| `./servidor-pxe.sh desarmar` | el arranque por red solo pasa al disco |
| `./servidor-pxe.sh parar` | para contenedores y vigilante |
| `./provisionar.sh [ip]` | reaprovisionar a mano (idempotente) |
| `./buscar-minipc.sh` | IP actual del mini PC según su MAC |
| `ssh -i ~/.ssh/id_ed25519_minipc dhexen@agente-minipc.local` | entrar (también funciona con la clave de tu PC con Windows) |
| `prueba-vm/probar-en-vm.sh arrancar` | prueba la instalación entera en una VM con la misma MAC |

## Qué queda instalado en el mini PC

- Ubuntu Server 26.04.1 en LVM sobre todo el disco, hostname `agente-minipc` (también `agente-minipc.local` por
  mDNS), usuario `dhexen` (sudo con la contraseña de `~/.config/minipc/clave`, SSH solo con clave).
- Paquetes: git, gh, docker (+compose, buildx; el usuario está en el grupo `docker`), build-essential y librerías
  para compilar, jq, ripgrep, rsync, tmux, ethtool, avahi.
- Usuario: mise con node LTS, python y ruby (como el portátil), Claude Code (instalador nativo), `~/tablero` y el
  servicio de usuario `tablero-agente` (instalado **sin activar**), `config.json` y `secretos` del agente (con
  `open_vscode: false`), `~/.gitconfig`, ajustes, skills y memorias de Claude Code, la carpeta `rpg-books`.
  Linger activado: los servicios de usuario arrancan sin iniciar sesión.
- No se copia tu sesión interactiva de Claude (`~/.claude/.credentials.json`): el agente usa
  `CLAUDE_CODE_OAUTH_TOKEN` de `secretos`. Si quieres usar `claude` a mano en el mini PC, inicia sesión allí.

## Encendido y apagado automáticos

En el mini PC, `minipc-apagado-inactivo.timer` mira cada 2 minutos. Lo **apaga** cuando el agente lleva
`COMPROBACIONES_INACTIVO` comprobaciones seguidas sin trabajo. Nunca lo apaga si:

- el agente no está en marcha (por ejemplo, antes de `cambiar-agente.sh minipc`);
- Claude u otra orden del agente se está ejecutando;
- hay alguien conectado por SSH o en consola;
- lleva menos de `MIN_ENCENDIDO_MIN` minutos encendido;
- existe `/etc/minipc/no-apagar`.

Antes de apagarse:

- activa WoL en la tarjeta (también se activa en cada arranque, con netplan `wakeonlan: true` y `ethtool`);
- si `DESPERTAR_CADA_MIN` es mayor que 0, programa el reloj RTC para volver a encenderse solo y mirar el tablero.

Para encenderlo cuando haga falta: `./despertar.py` desde cualquier equipo de la LAN, el botón o el RTC.

Configuración en `/etc/minipc/minipc.conf`:

```bash
MODO=poweroff              # poweroff | suspend | nada
MIN_ENCENDIDO_MIN=6
COMPROBACIONES_INACTIVO=3  # x 2 min
DESPERTAR_CADA_MIN=0       # 0 = solo WoL o el botón (lo manda el NAS al haber tareas en cola)
```

## Problemas

- **No arranca por red**: mira `./servidor-pxe.sh logs`. Si no aparece ninguna línea `PXE(enp0s31f6) … proxy`
  con su MAC, el mini PC no está intentando arrancar por red (activa *Network Stack* en la BIOS o pulsa F12/F11/F7
  al encender para elegir "UEFI: PXE IPv4").
- **El instalador se para**: conecta una pantalla. Casi siempre es la RAM (menos de 8 GB) o que no llega a
  `http://192.168.1.138:8085` (cortafuegos del portátil).
- **Reinstalar desde cero**: `./servidor-pxe.sh armar && ./servidor-pxe.sh arrancar` y reiniciar el mini PC
  arrancando por red.

## Wake-on-LAN: prueba y diagnóstico

```bash
./probar-wol.sh     # apaga el mini PC (con despertar por RTC de respaldo) y lo intenta despertar por WoL
./aplicar-wol.sh    # lleva al mini PC ya instalado los scripts de WoL actuales
```

`probar-wol.sh` nunca deja el equipo apagado: programa el RTC (`RESPALDO_S`, 420 s por defecto) antes de
apagarlo y dice si despertó por WoL (antes del RTC) o solo por el RTC. Los scripts activan WoL en el
arranque, al apagar el servicio y en un hook final de `systemd-shutdown` (`/usr/lib/systemd/system-shutdown/minipc-wol`),
además del permiso de despertar del dispositivo PCI (`power/wakeup`). Si aun así no despierta, mira en el
mini PC `ethtool <tarjeta> | grep Wake-on` (debe ser `g`), `/run/minipc-wol-apagado.log` y en la BIOS
«Wake on LAN / Power On by PCI-E», ErP/EuP desactivado y la tarjeta correcta (hay dos cableadas).

### Hallazgos de la prueba real (07/12/2026)

- Tu MAC `00:d8:61:7a:c5:ac` es la tarjeta **PCIe Intel I211 (`enp3s0`, driver `igb`, `03:00.0`, puerto RP06)**,
  la del cable. La otra cableada (`enp0s31f6`, Intel I219 `e1000e`, MAC `…:ab`) está en `GLAN` y no tiene cable.
  En la BIOS MSI esas dos tarjetas tienen ajustes de despertar **distintos** (la onboard «Resume by LAN» /
  la PCIe «Resume By PCI-E Device»): hay que activar el de la I211.
- Con `Wake-on: g`, `power/wakeup=enabled` y el puerto PCIe en `/proc/acpi/wakeup` activado, el WoL **no despertó
  desde apagado**; el RTC (`rtcwake`) **sí** (`probar-wol.sh`: «fue el RTC; el WoL NO funciona»).
- Mientras el WoL no funcione, `DESPERTAR_CADA_MIN` en `/etc/minipc/minipc.conf` hace que se encienda solo cada N minutos.

**Resuelto:** con «Resume By PCI-E Device» activado en la BIOS (la I211 es PCIe), `probar-wol.sh` da
«WoL FUNCIONA: despertó a los 92 s» (el RTC de respaldo era a los 420 s). Sin ese ajuste solo despertaba el RTC.
No suspendas el mini PC (S3) para probar: no volvió ni por RTC ni por WoL.
`DESPERTAR_CADA_MIN` queda en **0**: el mini PC no se enciende solo por RTC. Lo despierta el NAS por WoL cuando hay
tareas en cola para el agente (ver «Estado actual» al final).

## Pasar el agente al mini PC y observar un ciclo (lista de comprobación)

Hacerlo desde una terminal normal del portátil, **no** desde una tarea del agente (se pararía a sí mismo).

1. Comprobar el estado: `./cambiar-agente.sh estado` (el portátil debe estar `active / enabled` y el mini PC
   `inactive / disabled`). Si el agente del portátil tiene una tarea en curso, espera a que acabe.
2. Pasar el agente: `./cambiar-agente.sh minipc`. Debe terminar con «el agente está ahora en el mini PC».
3. Verificar: `./cambiar-agente.sh estado` muestra el mini PC `active / enabled` y el portátil `inactive / disabled`.
   En el mini PC, `journalctl --user -u tablero-agente -f` debe mostrar el ciclo del agente.
4. Observar el apagado: con el tablero sin tareas pendientes, el mini PC debe apagarse solo tras
   `COMPROBACIONES_INACTIVO` × 2 min (3 × 2 = ~6 min, con `MIN_ENCENDIDO_MIN=6` como mínimo de encendido).
   Registro del apagado en el mini PC: `journalctl -u minipc-apagado-inactivo.service` (y `systemctl status
   minipc-apagado-inactivo.timer`). Esto no está verificado todavía: comprueba el nombre exacto del unit al observar.
5. Observar el encendido: con `DESPERTAR_CADA_MIN=0` no vuelve solo por RTC. Lo enciende
   `despertar-si-hay-tareas.py` (WoL, cada 5 min desde el temporizador `minipc-despertar-tareas` del portátil) en
   cuanto hay tareas `agent: cola` en `main`. Log: `~/.local/state/minipc/despertar-si-hay-tareas.log`.
   El emisor corre desde una copia en `~/.local/share/minipc-emisor/` (el agente cambia de rama en el repo, así
   que no se usa el árbol de trabajo). Si cambias `despertar-si-hay-tareas.py`, vuelve a ejecutar
   `./instalar-despertar-tareas.sh` para actualizar la copia.
6. Para volver atrás: `./cambiar-agente.sh portatil` (con el mini PC encendido).

## Estado actual (07/12/2026, noche)

- **El agente funciona en el mini PC** (`cambiar-agente.sh minipc` hecho); en el portátil está desactivado.
- **IPs fijas**, fuera del rango DHCP del router (.128-.253; el usuario de la operadora no deja reservar IPs):
  mini PC **192.168.1.20** (`MINIPC_IP` en `config.env`, también en la autoinstalación) y NAS **192.168.1.21**.
- **Quién lo despierta: el NAS, no el portátil.** El tablero, al poner tareas en cola, escribe la hora en
  `despertar.json` de la rama `despertar` del repo `dhexen/tablero`; el NAS (D-Link DNS-320L con Alt-F) la lee cada
  3 min y manda el WoL. Scripts y detalles en `despertador-nas/` del repo del tablero. Así el portátil se puede
  apagar.
- El emisor del portátil (`despertar-si-hay-tareas.py` y el temporizador `minipc-despertar-tareas`) queda **obsoleto
  y desactivado**: solo miraba este repo y necesitaba el portátil encendido. Se conserva por si se vuelve a usar.
- Credenciales (clave SSH del mini PC, contraseñas del mini PC y del NAS): en el portátil (`~/.ssh/`,
  `~/.config/minipc/`), en el PC Windows (`credenciales-casa/`) y en el NAS (`/mnt/sda2/credenciales-casa/`).

## Cuelgue al apagarse (09/12/2026) y watchdog

- **Qué pasó:** a las 12:58 `minipc-apagado-inactivo` lo apagó como siempre (no tuvo que ver con quedarse sin tokens a
  las 12:55: el agente dejó la tarea con error y el equipo se apagó 3 min después). El apagado llegó hasta el final
  (`systemd-shutdown`, igual que los que sí apagaron), pero **se colgó al cortar la corriente**: LED encendido, sin red,
  sordo al WoL y al botón (pulsación corta). Las tareas esperaron dos horas hasta apagarlo a mano con 5 s de botón.
  Es el primer cuelgue en 35 arranques; el journal se para antes del corte, así que no queda rastro de la causa.
- **Watchdog** (`en-minipc/watchdog.sh`, lo ejecuta `instalar-root.sh`): carga `iTCO_wdt` en cada arranque
  (`minipc-watchdog.service`; con `/etc/modules-load.d` no vale, Ubuntu lo tiene en su lista negra), systemd
  lo alimenta (`RuntimeWatchdogSec=2min`: si el equipo se congela, se reinicia solo) y `watchdog.stop_on_reboot=0`
  en GRUB hace que el kernel no lo pare al apagar. El hook `wol-apagado.sh` lo deja armado justo antes del corte:
  si el apagado se vuelve a colgar, a los 2 min la placa se reinicia, el agente recoge lo que haya en cola y vuelve
  a apagarse. Comprobar tras un arranque: `cat /sys/module/watchdog/parameters/stop_on_reboot` debe dar `0`.
- **Señal reciente:** antes de apagarse, `apagado-inactivo.sh` mira `despertar.json` del tablero; si hay tareas puestas
  en cola hace menos de `SENAL_RECIENTE_MIN` (10) min no se apaga (el NAS ya mandó el WoL con el equipo encendido).
- **El NAS avisa** (ver `despertador-nas/` en el repo del tablero): tras cada WoL comprueba con ping que el mini PC
  responde, repite el WoL y a los 12 min sin respuesta manda un aviso por ntfy.
- **Cola vacía confirmada:** el agente toca `~/.local/state/tablero-agente/sin-cola` en cada vuelta completa por los
  repos, sin errores y sin tareas en cola. El apagado solo apaga si tiene menos de 5 min: si el agente no puede leer
  el tablero (GitHub caído, red) no se apaga con tareas pendientes. A las 2 h sin confirmar apaga igualmente.
- **tmux o Claude sueltos** (algo que una tarea dejó en segundo plano) solo lo retienen 4 h desde el último trabajo
  del agente o sesión SSH; antes lo mantenían encendido para siempre.
- `./aplicar-kit.sh` lleva todo `en-minipc/` al mini PC ya instalado y vuelve a ejecutar `instalar-root.sh`.
- **Pendiente:** probar el caso completo (apagado colgado → reinicio por el watchdog). Ya está comprobado que el
  parámetro vale tras arrancar (`stop_on_reboot` = 0) y que systemd alimenta el watchdog (`/sys/class/watchdog/watchdog0/state`).

## Actualizaciones de Linux

- Las hace el propio mini PC con **unattended-upgrades** de Ubuntu: solo seguridad y actualizaciones del archivo de
  Ubuntu (`resolute`, `resolute-security` y ESM), sin reiniciar por su cuenta. Los snaps se actualizan solos (snapd).
- Los temporizadores de Ubuntu (`apt-daily`, con hasta 12 h de retraso aleatorio) casi nunca se disparaban en un
  equipo encendido a ratos: del 07/12 al 09/12/2026 no se refrescó la lista de paquetes, así que no se instalaba nada.
- Por eso `minipc-actualizar.timer` lanza `actualizar.sh` 3 min después de cada arranque (y cada 6 h si sigue
  encendido): arranca `apt-daily` y `apt-daily-upgrade`, que respetan su intervalo de 1 día (si ya tocó hoy, no hacen
  nada). Mientras hay apt/dpkg en marcha, `apagado-inactivo.sh` no apaga.
- Un kernel nuevo vale desde el siguiente arranque, que llega solo porque se apaga y enciende a diario.
- Ver: `journalctl -u minipc-actualizar`, `/var/log/unattended-upgrades/unattended-upgrades.log`.
