# Monitor de red (micro cortes)

Dos herramientas para el portátil Linux (MAC `48:ba:4e:ef:5a:aa`). Solo Python 3 estándar + `ping`/`ip`; mejor con `ethtool` y `mtr` (`sudo apt install ethtool mtr-tiny`).

## 1. Vigilante 24/7 (una semana) — `vigilante-red.py`

### Instalación rápida en el portátil (tras fusionar el PR a `main`)

```bash
sudo apt install -y git ethtool mtr-tiny                     # una vez
git clone https://github.com/dhexen/test.git ~/vigilante-red-repo && cd ~/vigilante-red-repo   # clon EXCLUSIVO del vigilante
git push --dry-run origin HEAD                               # debe funcionar sin pedir contraseña (SSH sin passphrase o token)
sudo ./red/instalar-vigilante-red.sh --repo "$PWD"           # añade --ntfy TEMA-LARGO-Y-SECRETO para avisos al móvil
systemctl status vigilante-red
```

Corre como servicio, detecta incidencias en tiempo real y **actualiza la tarea del tablero** cuando pasa algo.

```bash
git pull                                   # en el portátil, con el repo en la rama main
sudo ./red/instalar-vigilante-red.sh --repo "$PWD"             # instala y arranca el servicio
sudo ./red/instalar-vigilante-red.sh --repo "$PWD" --ntfy MI-TEMA-SECRETO   # además avisa al móvil (app ntfy)
systemctl status vigilante-red ; journalctl -u vigilante-red -f
sudo ./red/instalar-vigilante-red.sh --quitar                  # desinstalar
```

- Arranca solo con el portátil y se reinicia si falla. La semana (`--duracion 7d`) se cuenta desde el primer arranque aunque se reinicie.
- Mientras vigila pide a systemd que **no suspenda** el equipo. Si cierras la tapa, comprueba que el portátil no se suspende (si lo hiciera, queda anotado como «equipo_suspendido», no como fallo de red).
- Mide cada segundo el ping a la puerta de enlace, 1.1.1.1 y 8.8.8.8 (por la interfaz con esa MAC), vigila carrier/velocidad/dúplex y errores de la tarjeta, DNS cada 10 s y el log del kernel.

| Incidencia | Gravedad | Qué significa |
|---|---|---|
| `enlace_caido`, `enlace_flap`, `enlace_renegociado` | alta | cable/puerto/switch (se cae el enlace físico o baja de 1000 Mb/s) |
| `perdida_local` | media→alta (≥10 s) | se pierde el ping al router: cable, switch o router |
| `perdida_externa` | media→alta (≥10 s) | el router responde pero no hay internet: ISP/línea |
| `errores_tarjeta` | media | CRC/frame/fifo nuevos: cable o conectores |
| `dns_fallo` | media | DNS que no responde con la red sana |
| `latencia_alta`, `destino_inalcanzable`, `kernel_enlace` | baja | picos sin pérdida, un destino concreto caído, mensajes del kernel |
| `equipo_suspendido` | baja | hueco por suspensión (no es fallo) |

**Cómo te informa**
- Escribe en `.board/tasks.yaml` el campo `notes` de **T-005** (resumen, disponibilidad y últimas incidencias), con commit y push (solo de ese fichero). Publica cada 30 min si hay novedades, a los 2 min si es grave y un parte diario si no hay nada. Solo publica si el clon está en `main` (el tablero lee la principal).
- Con `--ntfy`/`--webhook` envía un aviso al móvil (opcional; ntfy.sh es público: usa un tema largo e impredecible; el texto solo lleva la descripción técnica de la incidencia).
- Datos en `~/vigilante-red/`: `incidencias.jsonl`, `minuto.csv` (resumen por minuto), `perdidas.csv`, `trazas.txt` (mtr durante cortes), `informe-semana.md` (al terminar; o `python3 red/vigilante-red.py informe ~/vigilante-red`).

Al acabar la semana, pide al agente que revise `informe-semana.md` y te diga qué cambiar.

Pruebas: `python3 -I red/test_vigilante.py`.

## 2. Captura puntual — `monitor-red.py`

Una captura detallada de unas horas con informe (`sudo ./red/monitor-red.sh 2h` → `captura-red/<fecha>/informe.md`).
Útil para profundizar cuando el vigilante ya ha señalado una hora o un tipo de fallo. Opciones: `--mac`, `-o`, `--ping IP`, `--tcp host:puerto`.
