#!/bin/bash
# Activa Wake-on-LAN (paquete mágico) en todas las tarjetas cableadas que lo admitan y deja constancia.
# Se ejecuta al arrancar, al apagar el servicio y, sobre todo, en el último instante del apagado
# (wol-apagado.sh): hay controladores (Intel e1000e/igc, Realtek) que pierden el ajuste o dejan la
# tarjeta sin alimentación de reposo al bajar la interfaz.
for dev in /sys/class/net/*; do
  n=$(basename "$dev")
  [ -e "$dev/device" ] || continue          # solo tarjetas físicas
  [ -d "$dev/wireless" ] && continue        # no Wi-Fi
  if ethtool "$n" 2>/dev/null | grep -q "Supports Wake-on:.*g"; then
    ethtool -s "$n" wol g
    # El dispositivo PCI también tiene que poder despertar al equipo.
    [ -w "$dev/device/power/wakeup" ] && echo enabled > "$dev/device/power/wakeup"
    echo "WoL en $n ($(cat "$dev/address")): $(ethtool "$n" | awk '/Wake-on:/ && !/Supports/ {print $2}'), wakeup PCI: $(cat "$dev/device/power/wakeup" 2>/dev/null || echo n/d)"
  fi
done
exit 0
