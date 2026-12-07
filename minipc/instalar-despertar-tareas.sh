#!/usr/bin/env bash
# Instala en ESTE equipo (el portátil) el temporizador de usuario que despierta el mini PC por WoL cuando
# hay tareas en cola para el agente (ver despertar-si-hay-tareas.py). Sin sudo.
#
# El emisor se COPIA a ~/.local/share/minipc-emisor/ y el temporizador usa esa copia: así no depende de la
# rama que tenga desenfocado el repo (el agente cambia de rama en el mismo repo y el script desaparecería).
# Uso: instalar-despertar-tareas.sh           instala/actualiza y activa el temporizador
#      instalar-despertar-tareas.sh quitar   lo desactiva y borra las unidades (la copia se queda)
set -euo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$KIT/.." && pwd)"
DIR="$HOME/.config/systemd/user"
COPIA="$HOME/.local/share/minipc-emisor"
if [ "${1:-}" = quitar ]; then
  systemctl --user disable --now minipc-despertar-tareas.timer 2>/dev/null || true
  rm -f "$DIR/minipc-despertar-tareas.service" "$DIR/minipc-despertar-tareas.timer"
  systemctl --user daemon-reload; echo "Quitado."; exit 0
fi
mkdir -p "$DIR" "$COPIA"
cp "$KIT/despertar-si-hay-tareas.py" "$KIT/despertar.py" "$KIT/buscar-minipc.sh" "$KIT/config.env" "$COPIA/"
PY="$(command -v python3)"
cat > "$DIR/minipc-despertar-tareas.service" <<UNIT
[Unit]
Description=Despierta el mini PC (WoL) si hay tareas en cola para el agente

[Service]
Type=oneshot
ExecStart=$PY $COPIA/despertar-si-hay-tareas.py --repo $REPO
UNIT
cat > "$DIR/minipc-despertar-tareas.timer" <<UNIT
[Unit]
Description=Comprueba cada 5 min si hay tareas para el mini PC

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
AccuracySec=30s

[Install]
WantedBy=timers.target
UNIT
systemctl --user daemon-reload
systemctl --user enable --now minipc-despertar-tareas.timer
systemctl --user list-timers minipc-despertar-tareas.timer --no-pager
