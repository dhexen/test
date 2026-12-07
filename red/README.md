# Monitor de micro cortes de red

Script para el portátil Linux (MAC `48:ba:4e:ef:5a:aa`). Mide la red durante un rato y genera `informe.md`.
Solo usa Python 3 (biblioteca estándar) y `ping`, `ip`; mejora con `ethtool` y `mtr` (`sudo apt install ethtool mtr-tiny`).

## Uso

```bash
sudo ./red/monitor-red.sh 2h          # captura 2 horas (por defecto 1h); sudo para leer ethtool -S y el log del kernel
# Ctrl-C para parar antes: el informe se genera igualmente
python3 red/monitor-red.py informe captura-red/<fecha>   # regenerar el informe
```

Opciones: `--mac`, `-o carpeta`, `--ping IP` (extra, repetible), `--tcp host:puerto` (extra, repetible).
Los datos quedan en `captura-red/<fecha>/` (`informe.md`, CSV, `trazas.txt`, `kernel.log`, `meta.txt`).
Déjalo **corriendo mientras usas Teams/juegos** y **apunta la hora** de cada corte que notes para cruzarla con el informe.
Para comparar, lánzalo también en el otro PC a la vez.

## Qué mide
- Ping 1/s a la puerta de enlace, 1.1.1.1 y 8.8.8.8 (pérdidas, RTT, p95/p99, jitter).
- Enlace: carrier, velocidad, dúplex, `carrier_changes`, contadores de errores/CRC/descartes (`/sys` y `ethtool -S`).
- DNS cada 5 s (router y 1.1.1.1) y conexión TCP/443 a Discord, Teams, Steam y 1.1.1.1.
- Traza (`mtr`) automática al fallar un destino externo; mensajes del kernel sobre la tarjeta.

## Cómo leer el informe
| Si ves… | Probable causa |
|---|---|
| Pérdidas contra la puerta de enlace | cable, switch o router de casa |
| Cambios de enlace / velocidad 100 Mb/s / CRC subiendo | cable o conector defectuoso |
| Pérdidas solo a externos, con el router sano | ISP o línea |
| Picos de latencia sin pérdida | saturación (bufferbloat) |
| Fallos TCP/DNS con ping sano | ese servicio/DNS concreto |
