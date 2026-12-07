#!/bin/bash
# Activa Wake-on-LAN (paquete mágico) en todas las tarjetas cableadas que lo admitan.
for dev in /sys/class/net/*; do
  n=$(basename "$dev")
  [ -e "$dev/device" ] || continue          # solo tarjetas físicas
  [ -d "$dev/wireless" ] && continue        # no Wi-Fi
  if ethtool "$n" 2>/dev/null | grep -q "Supports Wake-on:.*g"; then
    ethtool -s "$n" wol g && echo "WoL activado en $n"
  fi
done
exit 0
