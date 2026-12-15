# Informe de la semana del vigilante de red (T-005d)

> **Aviso:** solo hay datos del **08/12 09:52 al 12/12 18:49** (103 h 57 min, no los 7 días previstos): desde el 12/12 18:49 el servicio fallaba en bucle (`systemd-inhibit` sin sesión) y no registró nada más. Las conclusiones valen para esos 4,3 días.

Cifras reproducibles con `red/analizar-semana.py ~/vigilante-red-semana/ 2026-12-12T12:12:00+01:00`.

## Resultado

| | Segundos | Disponibilidad |
|---|---|---|
| Vigilado | 374 234 | |
| Sin router (cable conectado) | 972 (16 min 12 s) | 99,740 % |
| Sin internet | 3 067 (51 min 07 s) | 99,180 % |

Por día (suma de los cortes registrados): el **08/12** tuvo 8 cortes al router (13 min en total, el mayor de 6 min 4 s) y 4 cortes de internet; **del 09/12 al 12/12 18:49 no hubo ni un solo corte** (100 % router, 100 % internet). Los contadores de `estado.json` dan algo más de segundos que la suma de cortes cerrados (972 s frente a 779 s al router), porque cuentan también los segundos sin respuesta fuera de un corte cerrado.

Todos los cortes al router, con internet también caído a la vez (router, no operador), fueron el 08/12:
- 12:47–13:01: 6 cortes de 1,5 min y uno de 6 min (a la vez, el cable del portátil cayó dos veces y se quedó sin ruta; el cable iba a 100 Mb/s).
- 16:06 (33 s) y 16:15 (3,7 s), ya con el cable nuevo a 1000 Mb/s, y 16:44 pérdidas sueltas al router (2,8 %).
- Desde las 16:44 del 08/12 **no hay ningún corte ni pérdida hacia el router** en ~98 h.

Por hora: 12 h (9), 16 h (6), 13 h, 15 h, 17 h (1 cada una). No hay patrón nocturno ni de hora punta después del 08/12.

## Pérdidas y picos (minutos.jsonl)

Quitando los 123 minutos de corte, la pérdida de pings es de 0,021 % al router y 0,026–0,027 % a 8.8.8.8 / 9.9.9.9 (sobre ~1,8 M pings por destino): despreciable. p50: 0,7 ms router, 11,7 / 10,8 ms externos; p99 mediano 1,0 / 12,7 / 12,1 ms.

El `max` de cada minuto sale por encima de 100 ms en el 49 % de los minutos en los destinos externos y por encima de 50 ms en el 57 % al router, **pero** el p99 del mismo minuto al router es ~1 ms: es una única muestra lenta por minuto (típicamente 80–190 ms, solo 1–2 minutos pasan de 300 ms). Los picos externos coinciden con picos al router en el 57 % de los casos, lo mismo que saldría por azar (56,9 %), y se reparten uniformemente por las 24 h. Es decir, son una muestra anómala del propio portátil/herramienta de medida (planificación de la CPU, ahorro de energía de la tarjeta…), no un fallo de la línea ni del router, y no explican los micro cortes.

Los pocos avisos de «latencia internet» (12, máx. 320 ms) y «pérdidas sueltas a internet» (5, 6–12 pings en un minuto con el router bien) son esporádicos, bajos y sin patrón.

## Antes / después de T-005e

`comparar-cortes.py` con 12/12 12:12 (hora en que T-005e se marcó como hecha; **no consta la hora real en que se pasó el portátil al router**): antes 13 incidencias (8 cortes al router, 4 de internet, 1 pérdida al router), después 0 en ~6,6 h. Con tan pocas horas «después» no se puede atribuir a un componente: el resultado real es que, desde las 16:44 del 08/12, **tampoco hubo cortes con el portátil en el switch** (4 días limpios), así que el «después» no aporta evidencia por sí solo.

## Causa probable

1. Los cortes del 08/12 12:47–13:01 coinciden con el cable que negociaba 100 Mb/s y con caídas del enlace/ruta del portátil: **cable/puerto defectuoso**. Se cambió el cable entre las 15:07 y las 15:13.
2. Los cortes de 16:06 y 16:15 (y las pérdidas de 16:44), tras el cambio, fueron poco después de la manipulación del cable y no se han repetido en ~98 h; el aviso de errores de tarjeta del 09/12 15:04 (rx_missed/no_buffer, no CRC) es puntual. Probable resto del mismo problema físico (conector/puerto reasentado), no un fallo del router.
3. Con la red como está ahora, **no se ha reproducido ningún micro corte** en la red cableada del portátil durante 4 días.

## Evidencia limitada

- El vigilante mide desde un solo equipo (el portátil, por cable): no ve fallos de wifi, del otro PC, ni de los servicios concretos (servidores de juegos, Teams) que motivaron la petición.
- Los micro cortes de Discord/Teams pueden ser de ese servicio, del DNS (el 192.168.1.145 que el router repartía no respondía, ya retirado el 08/12 14:51) o de la ruta del operador a ese destino; esos casos no los cubre este vigilante.

## Recomendación

1. Dar por resuelto el problema físico (cable a 100 Mb/s y puerto/conector), que explica los cortes al router.
2. Si los micro cortes siguen apareciendo en juegos/Teams, medirlos desde el equipo afectado (y por wifi/cable según use) con la hora exacta de cada fallo y compararlos con este vigilante o con un `mtr` al servidor concreto; la red local y el router están limpios.
3. Mantener el DNS por defecto del router sin entradas muertas.
4. Desinstalar el vigilante (siguiente subtarea); si se quiere repetir, arreglar antes el arranque cuando `systemd-inhibit` falla sin sesión.
