#!/usr/bin/env bash
# Prueba SEGURA de Wake-on-LAN: apaga el mini PC y lo intenta despertar con un paquete mágico.
# Antes de apagarlo programa el reloj RTC para que vuelva solo a los RESPALDO_S segundos, así que no se
# queda apagado aunque el WoL falle. Dice quién lo despertó según el tiempo que tarda:
#   vuelve antes del RTC  -> WoL funciona;   vuelve hacia el RTC -> solo funciona el RTC (WoL no).
# Uso: probar-wol.sh   (no lo lances desde una tarea del agente si el agente corre en el mini PC)
set -euo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
. "$KIT/config.env"
RESPALDO_S="${RESPALDO_S:-420}"; ESPERA_WOL_S="${ESPERA_WOL_S:-45}"
HOST="$("$KIT/buscar-minipc.sh")"; [ -n "$HOST" ] || { echo "El mini PC no está encendido: enciéndelo con su botón."; exit 1; }
SSHO=(-i "$MINIPC_SSH_KEY" -o BatchMode=yes -o UserKnownHostsFile="$PXE_DIR/known_hosts")
R="$MINIPC_USER@$HOST"
"$KIT/aplicar-wol.sh" "$HOST"
ssh "${SSHO[@]}" "$R" "sudo -S -p '' sh -c 'rtcwake -m no -s $RESPALDO_S && systemd-run --on-active=3 systemctl poweroff' " < "$MINIPC_CLAVE_FILE"
t0=$(date +%s)
while ping -c1 -W1 "$HOST" >/dev/null 2>&1; do sleep 1; done
echo "Apagado a los $(( $(date +%s)-t0 )) s. Espero $ESPERA_WOL_S s y mando el paquete mágico…"
sleep "$ESPERA_WOL_S"; python3 "$KIT/despertar.py" >/dev/null
for i in $(seq 1 $(( RESPALDO_S + 180 ))); do
  if ping -c1 -W1 "$HOST" >/dev/null 2>&1; then
    t=$(( $(date +%s)-t0 ))
    [ "$t" -lt $(( RESPALDO_S - 20 )) ] && echo "WoL FUNCIONA: despertó a los $t s (el RTC era a los $RESPALDO_S s)" \
                                         || echo "Despertó a los $t s: fue el RTC; el WoL NO funciona"
    exit 0
  fi
  sleep 1
done
echo "No despertó ni por WoL ni por RTC: hace falta el botón."; exit 2
