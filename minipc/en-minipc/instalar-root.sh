#!/bin/bash
# Se ejecuta dentro del sistema recién instalado (curtin in-target), como root.
# Instala los scripts y servicios del mini PC. Uso: instalar-root.sh <usuario>
set -eu
USUARIO="${1:-dhexen}"
D=/opt/minipc
chmod 755 "$D"/*.sh
mkdir -p /etc/minipc
[ -f /etc/minipc/minipc.conf ] || sed "s/^USUARIO=.*/USUARIO=$USUARIO/" "$D/minipc.conf" > /etc/minipc/minipc.conf
cp "$D"/systemd/*.service "$D"/systemd/*.timer /etc/systemd/system/
mkdir -p /usr/lib/systemd/system-shutdown
install -m 755 "$D/wol-apagado.sh" /usr/lib/systemd/system-shutdown/minipc-wol
# Actualizaciones: además de las de seguridad, las de uso normal de Ubuntu (gh, docker, git…).
echo 'Unattended-Upgrade::Allowed-Origins:: "${distro_id}:${distro_codename}-updates";' > /etc/apt/apt.conf.d/52minipc-unattended
systemctl enable minipc-wol.service minipc-apagado-inactivo.timer minipc-orden-arranque.service minipc-actualizar.timer || true
# Sin suspensión por inactividad del propio sistema: el apagado lo decide minipc-apagado-inactivo.
mkdir -p /etc/systemd/logind.conf.d
printf '[Login]\nHandleLidSwitch=ignore\nHandleLidSwitchExternalPower=ignore\nIdleAction=ignore\n' > /etc/systemd/logind.conf.d/minipc.conf
echo "minipc: scripts instalados en $D"
