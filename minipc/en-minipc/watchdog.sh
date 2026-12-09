#!/bin/bash
# Watchdog de la placa (Intel iTCO) para que el mini PC nunca se quede colgado sin que nadie lo vea. Como root.
#  - Carga iTCO_wdt en cada arranque con minipc-watchdog.service (modprobe por nombre). Ubuntu lo tiene en la lista
#    negra y systemd-modules-load la respeta («deny-listed»): por eso no vale /etc/modules-load.d.
#  - systemd lo alimenta mientras el sistema funciona (RuntimeWatchdogSec): si el equipo se congela, se reinicia solo.
#  - watchdog.stop_on_reboot=0: el kernel no lo para al apagar, así wol-apagado.sh puede dejarlo armado y un
#    apagado que se cuelga al cortar la corriente acaba en reinicio en vez de quedarse colgado para siempre.
# Idempotente. Para que el parámetro del kernel haga efecto hay que reiniciar.
set -eu
rm -f /etc/modules-load.d/minipc-watchdog.conf
cp /opt/minipc/systemd/minipc-watchdog.service /etc/systemd/system/
systemctl daemon-reload 2>/dev/null || true
systemctl enable minipc-watchdog.service 2>/dev/null || true
modprobe iTCO_wdt || echo "AVISO: no se ha podido cargar iTCO_wdt"
mkdir -p /etc/systemd/system.conf.d
printf '[Manager]\nRuntimeWatchdogSec=2min\nRebootWatchdogSec=10min\n' > /etc/systemd/system.conf.d/minipc-watchdog.conf
systemctl daemon-reexec 2>/dev/null || true   # en la autoinstalación (chroot) no hay systemd en marcha
mkdir -p /etc/default/grub.d
echo 'GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT watchdog.stop_on_reboot=0"' > /etc/default/grub.d/minipc-watchdog.cfg
update-grub 2>&1 | tail -1
