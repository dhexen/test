#!/bin/bash
# Actualizaciones del mini PC. Lo lanza minipc-actualizar.timer a los 3 min de cada arranque (y cada 6 h si sigue
# encendido); apagado-inactivo.sh no apaga mientras está en marcha.
#  1. Sistema (Ubuntu): seguridad y uso normal (ver 52minipc-unattended en instalar-root.sh). Los temporizadores de
#     Ubuntu (apt-daily, con hasta 12 h de retraso aleatorio) casi nunca llegaban a dispararse en un equipo encendido
#     solo a ratos. Se arrancan sus mismos servicios, que ya respetan su intervalo de 1 día. Los snaps van por snapd.
#  2. Herramientas del usuario, una vez al día: Claude Code (con -p no se actualiza solo) y mise (node, python, ruby).
# Un kernel nuevo vale desde el siguiente arranque, que llega solo porque el mini PC se apaga y enciende a diario.
set -u
CONF=/etc/minipc/minipc.conf
USUARIO=dhexen
[ -f "$CONF" ] && . "$CONF"

systemctl start apt-daily.service || echo "apt-daily falló"
systemctl start apt-daily-upgrade.service || echo "apt-daily-upgrade falló"
echo "Lista de paquetes de: $(stat -c %y /var/lib/apt/periodic/update-success-stamp 2>/dev/null | cut -d. -f1)"

SELLO=/var/lib/minipc/herramientas.sello
mkdir -p /var/lib/minipc
if [ ! -e "$SELLO" ] || [ $(( $(date +%s) - $(stat -c %Y "$SELLO") )) -gt $((20 * 3600)) ]; then
  H=/home/$USUARIO
  timeout 900 runuser -u "$USUARIO" -- env -i HOME="$H" USER="$USUARIO" LANG=C.UTF-8 \
    PATH="$H/.local/bin:/usr/local/bin:/usr/bin:/bin" bash -c '
      claude update 2>&1 | grep -v -i -E "PATH|source ~|^$" | tail -2
      if command -v mise >/dev/null; then
        mise self-update -y >/dev/null 2>&1
        mise upgrade -y 2>&1 | tail -3
        mise prune -y >/dev/null 2>&1
      fi
      echo "Claude Code $(claude --version 2>/dev/null); $(mise ls --current 2>/dev/null | awk "{print \$1, \$2}" | paste -sd ", ")"' \
    && touch "$SELLO" || echo "Alguna herramienta del usuario no se ha podido actualizar"
fi
[ -e /var/run/reboot-required ] && echo "Hay actualizaciones que piden reiniciar: se aplicarán en el próximo arranque"
exit 0
