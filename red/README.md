# Vigilante de red (T-005)

Servicio que vigila la red 24/7 durante una semana desde el portátil Linux (tarjeta cableada con MAC
`48:ba:4e:ef:5a:aa`). Cuando detecta algo, reescribe el campo `notes` de T-005 en `.board/tasks.yaml`
(rama `main`) y avisa al móvil por ntfy, con el mismo tema que el agente del tablero.

## Qué vigila

| Qué | Cómo | Cada |
|---|---|---|
| Enlace físico (caídas, parpadeos, velocidad, dúplex) | `/sys/class/net/<iface>` | 0,2 s |
| Router e internet (`8.8.8.8`, `9.9.9.9`) | `ping -i 0.2` atado al cable | 0,2 s |
| Errores de la tarjeta (CRC, alineación, colisiones…) | sysfs + `ethtool -S` | 30 s |
| MAC del router e IP del portátil | `ip neigh`, `ip addr` | 30 s |
| Servidores DNS que reparte el router por DHCP, y `9.9.9.9` | consulta UDP directa, atada al cable | 10 s |
| Mensajes del kernel de la tarjeta (cuelgues, resets, PCIe) | `journalctl -k -f` | continuo |
| Suspensiones y apagados del portátil | reloj de arranque y último latido | — |

`1.1.1.1` no sirve como destino de internet en esta red: lo contesta el propio router (salto 1, 0,6 ms).

## Qué cuenta como incidencia

| Incidencia | Gravedad |
|---|---|
| Caída o parpadeo del cable, enlace a menos de 1 Gb/s, renegociación | alta |
| Router sin responder ≥ 1 s con el cable conectado | media (alta si ≥ 10 s) |
| Internet sin responder ≥ 1 s con el router bien | media (alta si ≥ 10 s) |
| DNS principal del DHCP que no responde | alta |
| Otro DNS que no responde, errores de la tarjeta, pérdidas sueltas al router, cambio de IP | media |
| Cambio de la MAC del router (conflicto de IP, otro router) | alta |
| Picos de latencia, pérdidas sueltas a internet, un solo destino caído, avisos del kernel | baja |
| Corte que sigue abierto tras 60 s (se avisa ya, y otra vez al acabar con su duración) | alta |
| Portátil sin ruta a internet por el cable (el cable vuelve pero NetworkManager no rehace las rutas; trae el arreglo `nmcli connection up …`) | alta, mientras dure no cuenta internet |
| Respuestas que llegan por la wifi (ARP flux, ver abajo), portátil suspendido o apagado | baja, no cuenta como corte |

Los cortes se miden con pings cada 0,2 s, así que se ven microcortes de 1 s.
Si el router vuelve a callar menos de 3 s después de volver (alguna respuesta suelta en medio de un corte), es el
mismo corte. Si internet tarda menos de 3 s más que el router en volver, es la cola del corte del router y no un
«corte de internet con el router bien».

**Avisos.** Agrupa las incidencias del último minuto. Las altas se avisan enseguida, las medias como mucho cada
10 min y las bajas cada hora. Además hay un parte diario a las 21:00 y un informe final al acabar la semana.
Lo permanente (cable a 100 Mb/s, DNS muerto) se avisa una vez y no en cada reinicio. Si se arregla y vuelve a
fallar, se avisa otra vez. Si falla el push o ntfy, reintenta solo lo que falló, con esperas crecientes.

## Instalar, ver el estado y quitarlo

Desde el mini PC (entra con `ssh portatil`, sin sudo; el usuario tiene *linger*, así que el servicio sigue sin
sesión iniciada):

```bash
red/instalar-en-portatil.sh              # instala o actualiza y (re)arranca; la semana no se reinicia
red/instalar-en-portatil.sh --estado     # estado y últimas líneas del log
red/instalar-en-portatil.sh --desinstalar
```

El instalador:
- copia el script a `~/.local/share/vigilante-red/` del portátil;
- crea un clon propio del repo en `~/.local/share/vigilante-red/repo`, que solo usa el vigilante;
- escribe `~/.config/vigilante-red/config.json` (permisos 600) con el tema de ntfy del mini PC y el token de `gh`
  del portátil, para poder hacer push sin sesión iniciada (el llavero de GNOME está bloqueado tras reiniciar);
- instala y arranca `~/.config/systemd/user/vigilante-red.service`.

El servicio impide que el portátil se suspenda, también al cerrar la tapa, mientras vigila (`systemd-inhibit`).

En el portátil:
- datos en `~/.local/state/vigilante-red/`: `incidencias.jsonl`, `minutos.jsonl` (pérdidas y latencias por
  minuto y destino), `estado.json` e `informe-final.md` al acabar;
- log: `journalctl --user -u vigilante-red -f`;
- aviso de prueba: `python3 ~/.local/share/vigilante-red/vigilante-red.py --probar-aviso`.

Para empezar una semana nueva, borra `~/.local/state/vigilante-red/estado.json` y reinicia el servicio.
Si quitas a mano líneas de `incidencias.jsonl` (con el servicio parado), al arrancar recoloca los contadores de lo ya
publicado según la hora de la última publicación; lo posterior se publica.

## Pruebas

```bash
cd red && python3 -m unittest test_vigilante
```

Validan el YAML con Ruby (`ruby -ryaml`) si está instalado.

## ARP flux en el portátil

El portátil está a la vez por cable (`.138`) y por wifi (`.137`) en la misma red. El cable no tiene ruta a la
red local (`noprefixroute`, y NetworkManager no ha puesto la ruta `/24`), así que el tráfico a `192.168.1.x` sale
por la wifi y solo internet sale por el cable. Si algo sale por la wifi con la IP del cable, el router apunta esa
IP a la MAC de la wifi durante ~40 s. En ese rato, los pings atados al cable no ven las respuestas: llegan por la
otra tarjeta.

La primera versión provocaba esto con sus consultas DNS. Ahora las consultas se atan a la tarjeta y no a la IP.
Si aun así pasa, el vigilante lo distingue porque el contador global de respuestas de ping (`/proc/net/snmp`,
`InEchoReps`) sigue subiendo. Entonces lo anota como «respuestas por la wifi» y no como corte.
