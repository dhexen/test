#!/bin/sh
# Hook de systemd-shutdown (/usr/lib/systemd/system-shutdown/): se ejecuta al final del apagado, con
# las interfaces ya caídas, justo antes de cortar la corriente. Vuelve a dejar WoL activo.
# $1 = poweroff | reboot | halt | kexec
[ "$1" = poweroff ] || [ "$1" = halt ] || exit 0
/opt/minipc/wol.sh > /run/minipc-wol-apagado.log 2>&1
exit 0
