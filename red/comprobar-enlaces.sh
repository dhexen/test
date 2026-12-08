#!/usr/bin/env bash
# Comprueba la velocidad de los tramos de la red de casa (T-005c).
# Se lanza desde el mini PC:  red/comprobar-enlaces.sh [IP más a medir...]
#
#  1. Enlace del mini PC (enp3s0) y del portátil (ssh portatil, enp0s31f6):
#     velocidad, dúplex, caídas del enlace y errores de la tarjeta.
#  2. Estimación de la velocidad de cualquier equipo de la LAN sin entrar en él:
#     diferencia de RTT entre pings de 56 B y de 60000 B. A 1 Gb/s sale ~1-2 ms;
#     si algún tramo va a 100 Mb/s, sube a ~10 ms o más.
#  3. Descarga de 1 GB desde internet en el mini PC y en el portátil: si pasa de
#     ~95 Mb/s, el cable switch-router (y el resto del camino) va a gigabit.
#     Con --sin-descarga se omite (gasta ~2 GB de datos).
set -u

PORTATIL_IF=enp0s31f6
MINIPC_IF=enp3s0
URL_DESCARGA=http://ipv4.download.thinkbroadband.com/1GB.zip
DESCARGA=1
EXTRA=()
for a in "$@"; do
  case $a in
    --sin-descarga) DESCARGA=0 ;;
    *) EXTRA+=("$a") ;;
  esac
done

enlace() {  # $1 = interfaz; se ejecuta en local o por ssh
  cat <<EOF
i=$1
echo "  \$i: \$(cat /sys/class/net/\$i/speed) Mb/s, dúplex \$(cat /sys/class/net/\$i/duplex), caídas de enlace desde el arranque: \$(( \$(cat /sys/class/net/\$i/carrier_changes) / 2 ))"
ethtool -S \$i 2>/dev/null | grep -iE 'err|crc|collision' | grep -v ': 0\$' | sed 's/^ */  error: /'
journalctl -k --since -2days --no-pager 2>/dev/null | grep -E "\$i.*Link is Up" | tail -3 | sed 's/^/  /'
EOF
}

echo "== Enlaces =="
echo "mini PC:"; bash -c "$(enlace $MINIPC_IF)"
echo "portátil:"; timeout 20 ssh portatil "$(enlace $PORTATIL_IF)" || echo "  (no se pudo entrar por ssh)"

echo; echo "== Velocidad estimada por ping (Δ = RTT 60000 B - RTT 56 B) =="
mapfile -t vecinos < <(ip neigh show dev $MINIPC_IF | awk '$NF!="FAILED"{print $1}')
for h in "${vecinos[@]}" "${EXTRA[@]}"; do
  p=$(ping -c 8 -i 0.2 -W 1 -s 56 "$h" 2>/dev/null | awk -F/ '/rtt/{print $5}')
  g=$(ping -c 8 -i 0.2 -W 1 -s 60000 "$h" 2>/dev/null | awk -F/ '/rtt/{print $5}')
  mac=$(ip neigh show "$h" | awk '{print $5}')
  if [[ -z $p || -z $g ]]; then echo "  $h ($mac): no contesta a ping"; continue; fi
  awk -v h="$h" -v m="$mac" -v p="$p" -v g="$g" 'BEGIN{d=g-p;
    printf "  %-15s %-17s Δ=%5.2f ms  %s\n", h, m, d, (p>3 || d<0 ? "no concluyente (RTT irregular, ¿wifi?)" : d<5 ? "gigabit" : "¡algún tramo va a 100 Mb/s o menos!")}'
done

if (( DESCARGA )); then
  echo; echo "== Descarga de 1 GB =="
  medir='curl -s -o /dev/null --max-time 25 -w "%{speed_download}" '
  v=$(eval "$medir $URL_DESCARGA"); echo "  mini PC:  $(awk -v v="$v" 'BEGIN{printf "%.0f Mb/s", v*8/1e6}')"
  v=$(timeout 40 ssh portatil "$medir --interface $PORTATIL_IF $URL_DESCARGA")
  echo "  portátil: $(awk -v v="${v:-0}" 'BEGIN{printf "%.0f Mb/s", v*8/1e6}')"
fi
