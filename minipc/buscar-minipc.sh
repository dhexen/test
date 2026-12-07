#!/usr/bin/env bash
# Escribe la IP del mini PC buscándolo por su MAC en la LAN (vacío si no está encendido).
KIT="$(cd "$(dirname "$0")" && pwd)"
. "$KIT/config.env"
mac="$(echo "$MINIPC_MAC" | tr 'A-F' 'a-f')"
ip_mac() { ip neigh show | awk -v m="$mac" 'tolower($0) ~ m && $0 !~ /FAILED|INCOMPLETE/ {print $1; exit}'; }
ip="$(ip_mac)"
if [ -z "$ip" ]; then
  red="$(ip -4 -o addr show "$PXE_IFACE" | awk '{print $4}' | head -1)"
  pre="${red%.*}"   # red /24
  for i in $(seq 1 254); do ping -c1 -W1 "$pre.$i" >/dev/null 2>&1 & done; wait
  ip="$(ip_mac)"
fi
# Comprueba que responde de verdad (la caché ARP puede estar vieja).
[ -n "$ip" ] && ping -c1 -W2 "$ip" >/dev/null 2>&1 && echo "$ip"
exit 0
