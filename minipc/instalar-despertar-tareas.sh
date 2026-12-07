#!/usr/bin/env bash
# Instala en ESTE equipo (el portátil) el temporizador de usuario que despierta el mini PC por WoL cuando
# hay tareas en cola para el agente (ver despertar-si-hay-tareas.py). Sin sudo.
# Uso: instalar-despertar-tareas.sh [quitar]
set -euo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
DIR="$HOME/.config/systemd/user"
if [ "${1:-}" = quitar ]; then
  systemctl --user disable --now minipc-despertar-tareas.timer 2>/dev/null || true
  rm -f "$DIR/minipc-despertar-tareas.service" "$DIR/minipc-despertar-tareas.timer"
  systemctl --user daemon-reload; echo "Quitado."; exit 0
fi
mkdir -p "$DIR"
cat > "$DIR/minipc-despertar-tareas.service" <<UNIT
[Unit]
Description=Despierta el mini PC (WoL) si hay tareas en cola para el agente

[Service]
Type=oneshot
ExecStart=$KIT/despertar-si-hay-tareas.py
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
