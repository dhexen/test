#!/bin/sh
# Hook de systemd-shutdown (/usr/lib/systemd/system-shutdown/): se ejecuta al final del apagado, con
# las interfaces ya caídas, justo antes de cortar la corriente. Vuelve a dejar WoL activo.
# $1 = poweroff | reboot | halt | kexec
[ "$1" = poweroff ] || [ "$1" = halt ] || exit 0
/opt/minipc/wol.sh > /run/minipc-wol-apagado.log 2>&1
# Red de seguridad: el 09/12/2026 el apagado se colgó justo aquí, al cortar la corriente (LED encendido, sin red,
# sordo al WoL) y el agente se quedó dos horas sin recoger tareas. Se arma el watchdog de la placa (iTCO_wdt) y se
# cierra sin el carácter mágico «V», así que sigue contando: si la corriente no se corta en su plazo
# (RuntimeWatchdogSec, 2 min), la placa se reinicia sola, el agente recoge lo que haya y vuelve a apagarse.
# Requiere watchdog.stop_on_reboot=0 en el arranque del kernel: si no, el kernel lo para antes de apagar.
if [ -c /dev/watchdog ]; then
  if (exec 3>/dev/watchdog) 2>/dev/null; then echo "watchdog armado" >> /run/minipc-wol-apagado.log
  else echo "no he podido armar el watchdog" >> /run/minipc-wol-apagado.log; fi
fi
exit 0
