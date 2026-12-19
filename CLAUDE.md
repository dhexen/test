# test

> **19/12/2026: el mini PC ya no existe.** El agente del tablero corre en el portátil HP EliteBook 840 G4 (Ubuntu, 192.168.1.22, MAC `48:ba:4e:ef:5a:aa`). Las notas de abajo sobre el mini PC (hardware, red, BIOS) son históricas. La carpeta `minipc/`, `/opt/minipc` y los servicios `minipc-*` conservan el nombre y son los del portátil.

## Procesos de prueba: nunca los mates por texto

El agente corre como `claude -p "<prompt de la tarea>"`, y esa línea de comandos contiene todo el texto de la tarea (por ejemplo «http.server» o «remote-debugging-port»). Un `pkill -f`, un `pgrep -f` o un `ps | grep … | kill` con esas frases coincide con tu propio proceso: lo matas y sales con código 143/137 (le pasó a T-008 de Musica el 18/12/2026, dos veces).

- Lanza cada servidor o Chrome guardando su PID (`… & echo $! > /tmp/<tarea>-http.pid`) y páralo con `kill "$(cat /tmp/<tarea>-http.pid)"`. Chrome con su propio `--user-data-dir=/tmp/<tarea>-chrome`.
- Si tienes que buscar uno por puerto, `ss -ltnp | grep :8000`, y mata solo ese PID.
- Antes de cualquier `kill`, comprueba que el PID no es `$$`, `$PPID` ni el de `claude`.

## Tablero de tareas

El estado del proyecto vive en `.board/tasks.yaml`. Es la única fuente de verdad sobre qué está hecho, a medias, pendiente o por revisar.

- Al empezar una sesión, haz `git pull` (puede haberse trabajado desde otro PC). No leas `.board/tasks.yaml` entero, que pesa mucho: saca la lista con `grep -nE '^ *- id:|^ {2,4}(title|status):' .board/tasks.yaml` y abre solo el bloque de la tarea que toque. Las tareas hechas hace días están en `.board/hecho.yaml`: búscalas ahí con grep si hacen falta, y cuéntalas al elegir el siguiente `id` libre.
- Al empezar una tarea, ponla en `status: en_curso` y haz commit y push de ese cambio en ese momento, sin esperar al final, para que el tablero muestre en qué se está trabajando. Si no existe, créala con el siguiente `id` libre (`T-001`, `T-002`…).
- Cada tarea lleva `description` (qué se pidió, en 1-3 frases que entienda alguien que no conoce el proyecto) y `why` (por qué: el problema, la petición o la decisión que la motiva). Si cambia el alcance, actualízalos.
- Al terminar de implementar algo, ponlo en `status: revision`, no en `hecho`. Solo pasa a `hecho` cuando yo lo dé por revisado.
- Si una sesión acaba con algo a medias, déjalo en `en_curso` y escribe en `notes` qué falta exactamente y por dónde seguir.
- Si aparece trabajo nuevo que no se va a hacer ahora, añádelo como `pendiente`.
- En cada cambio actualiza el campo `updated` de la tarea y el de la cabecera con la fecha de hoy.
- Estados válidos: `pendiente`, `en_curso`, `revision`, `hecho`. Títulos cortos, una línea.
- Si una tarea tiene varios pasos o decisiones por tomar, desglósala en `subtasks` (cada una con `title`, `status` y, si hace falta, `notes`). Las decisiones abiertas se titulan «Decidir: …» y en `notes` van las opciones; al decidir, pasa la subtarea a `hecho` y anota lo elegido.
- Haz commit de `.board/tasks.yaml` junto con el código al que se refiere, y haz push: el tablero lee la rama por defecto en GitHub, no tu disco.

<!-- notas del agente: inicio (las mantiene el agente del tablero) -->
## Notas del agente

Lo aprendido en tareas anteriores de este repo (lo apunta el agente del tablero al acabar cada tarea; si algo está mal, bórralo sin más).

- En el mini PC (MSI Cubi B1591) la tarjeta con cable es la Intel I211 PCIe (`enp3s0`, MAC …:ac) y para que el WoL despierte desde apagado hay que activar «Resume By PCI-E Device» en la BIOS (el «Resume by LAN» es de la I219 onboard); `minipc/probar-wol.sh` lo comprueba con un RTC de respaldo.
- No suspender el mini PC (S3) para pruebas: con `rtcwake -m no` + `systemctl suspend` no volvió ni por RTC ni por WoL y hubo que pulsar el botón.
- En el mini PC `ping -D -O` (iputils 20250605) imprime las pérdidas con marca de tiempo (`no answer yet`), lo que permite monitorizar pérdidas sin lanzar un ping por segundo.
- No uses `pkill -f <patrón>` desde la shell del agente: el patrón también coincide con la propia línea de comandos y mata la sesión (exit 144).
- Para validar `tasks.yaml` sin PyYAML sirve `ruby -ryaml` con `YAML.safe_load(File.read(f), permitted_classes: [Date])`; sin `permitted_classes` falla por las fechas.
- En el portátil (ssh portatil) el cable enp0s31f6 no tiene ruta /24 (noprefixroute) y la wifi está en la misma red, así que el tráfico a 192.168.1.x sale por la wifi. No ates sockets a la IP del cable (.138): el router apunta esa IP a la MAC de la wifi durante ~40 s (ARP flux). Usa SO_BINDTODEVICE, q
- En esta red 1.1.1.1 lo contesta el propio router (salto 1, 0,6 ms): no sirve como destino de internet; usa 8.8.8.8 o 9.9.9.9.
- El vigilante de red de T-005 corrió en el portátil como servicio de usuario `vigilante-red`, desinstalado el 15/12; reescribía el campo `notes` de T-005 en main por su cuenta (clon propio en ~/.local/share/vigilante-red/repo).
- La wifi del portátil está apagada desde el 08/12: el alias `ssh portatil` del mini PC apunta ahora a la IP del cable (192.168.1.138) con `HostKeyAlias 192.168.1.137`; si vuelve a fallar, mira `ip neigh | grep 48:ba:4e` en el mini PC.
- Antes de borrar líneas de `incidencias.jsonl` en el portátil, para el servicio (`systemctl --user stop vigilante-red`); desde 21a90ea el vigilante recoloca solo los contadores de publicación al arrancar.
- El mini PC (enp3s0, 192.168.1.20) tiene DNS fijos 192.168.1.1 y 8.8.8.8, no los que reparte el DHCP del router; para ver los DNS del DHCP mira el portátil con `nmcli -f DHCP4 dev show enp0s31f6`.
- Para estimar la velocidad del enlace de un equipo de la LAN sin entrar en él: diferencia de RTT entre ping -s 60000 y ping -s 56 desde el mini PC (~1-2 ms a gigabit, >10 ms si hay un tramo a 100 Mb/s); lo hace red/comprobar-enlaces.sh, junto con una descarga de 1 GB.
- Para pruebas de descarga desde el mini PC/portátil funcionan http://ipv4.download.thinkbroadband.com/1GB.zip y https://proof.ovh.net/files/1Gb.dat (~910 Mb/s); speed.cloudflare.com/__down devuelve 403 y speed.hetzner.de no responde.
- La impresora HP LaserJet MFP M140w está en la wifi de casa en 192.168.1.131 (MAC 48:ea:62:08:7d:3d, IPP en el 631 y RAW en el 9100); impresora/buscar-impresora.py la localiza y la identifica por IPP.
- Al NAS (192.168.1.21) se entra desde el mini PC a través del portátil: ssh portatil y desde ahí ssh -i ~/.ssh/id_rsa_nas -o UserKnownHostsFile=~/.config/minipc/nas_known_hosts -o PubkeyAcceptedAlgorithms=+ssh-rsa -o HostKeyAlgorithms=+ssh-rsa root@192.168.1.21; el mini PC no tiene clave propia para
- Por SSH sin terminal el PATH del NAS no incluye /sbin ni /usr/sbin: rcsmb, loadsave_settings y /etc/init.d/S61smb fallan con «not found» si no se pone PATH=/sbin:/usr/sbin:/bin:/usr/bin.
- La web de Alt-F (smb_proc.cgi) reescribe desde cero las secciones de recursos de smb.conf y quita los veto files: después de usarla hay que revisar nas/smb.conf.
- La impresora HP LaserJet MFP M140w está por wifi y DHCP, sin IP fija (con la cuenta 1234 el router no guarda reservas). El 08/12 tenía la 192.168.1.131 y su MAC es 48:ea:62:08:7d:3d; impresora/buscar-impresora.py la localiza y lee su estado por IPP.
- En el mini PC hay Google Chrome en /usr/bin/google-chrome (desde el 9 dic 2026), que funciona sin ventana con --headless=new; ya no hace falta la imagen Docker de Playwright.
- /tmp del mini PC se borra al apagarse: no guardes ahí nada que deba durar entre sesiones de una tarea.
- Desde el mini PC se puede leer el estado del vigilante con `ssh -o BatchMode=yes portatil cat .local/state/vigilante-red/incidencias.jsonl`; `red/comparar-cortes.py` compara cortes antes/después de una hora dada.
<!-- notas del agente: fin -->

<!-- modelos: inicio (lo mantiene el agente del tablero) -->
## Modelos: el más barato que haga bien cada cosa

- **Haiku**: buscar y leer código, resúmenes, cambios mecánicos (textos, renombrar, formato, configuración), actualizar `.board/tasks.yaml`.
- **Sonnet** (por defecto): casi todo lo demás: funciones nuevas, bugs acotados, tests, documentación.
- **Opus**: solo cuando hace falta razonar mucho: diseño o arquitectura, bugs difíciles, refactors grandes, seguridad.
- Subagentes: pasa `model: "haiku"` para explorar o buscar, `"sonnet"` para trabajo delegado normal; no lances subagentes para lo que se resuelve con pocas llamadas.
- En una sesión interactiva no puedes cambiar tu propio modelo: si para la tarea pedida el de la sesión es claramente excesivo (Opus para algo trivial) o se queda corto, dilo en una línea al empezar (se cambia con `/model`).
- El agente del PC Linux trabaja como una sesión de VS Code, con el `model` del `.claude/settings.json` del proyecto (si no tiene, `opusplan`: Opus planifica y Sonnet ejecuta); un campo `model` en la tarea, puesto desde el tablero, fija otro.

## Mandar una tarea al PC sin el tablero web

- Poner una tarea en `en_curso` sin el campo `agent` significa que la haces tú en esta sesión: el PC no la toca.
- Para que la haga el agente del PC: `status: en_curso` y `agent: cola` en `.board/tasks.yaml`, commit y push a la rama por defecto. Después despierta al mini PC (se apaga cuando no tiene trabajo y solo el tablero web avisa solo): `python3 <clon local de dhexen/tablero>/despertador-nas/despertar.py` (en Windows, `python`). Si no hay clon a mano, haz `git clone --depth 1 https://github.com/dhexen/tablero.git` en una carpeta temporal y lánzalo desde ahí. Si falla, dilo: la tarea esperará hasta que el mini PC se encienda por otro motivo.
<!-- modelos: fin -->
