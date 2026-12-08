#!/usr/bin/env bash
# Instala el vigilante de red como servicio systemd (arranca solo con el portátil y se reinicia si falla).
# Uso:  sudo ./red/instalar-vigilante-red.sh [--repo RUTA_CLON] [--datos CARPETA] [--ntfy TEMA] [--duracion 7d] [--dry-run]
#       sudo ./red/instalar-vigilante-red.sh --quitar
# Corre con TU usuario (no root): así usa tus credenciales de git para publicar en el tablero.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
USUARIO="${SUDO_USER:-$USER}"; HOME_U="$(getent passwd "$USUARIO" | cut -d: -f6)"
REPO="$(git -C "$DIR" rev-parse --show-toplevel 2>/dev/null || true)"
DATOS="$HOME_U/vigilante-red"; DURACION="7d"; NTFY=""; DRY=0; UNIT=/etc/systemd/system/vigilante-red.service
while [ $# -gt 0 ]; do case "$1" in
  --repo) REPO="$2"; shift 2;; --datos) DATOS="$2"; shift 2;; --ntfy) NTFY="$2"; shift 2;;
  --duracion) DURACION="$2"; shift 2;; --dry-run) DRY=1; shift;;
  --quitar) systemctl disable --now vigilante-red 2>/dev/null || true; rm -f "$UNIT"; systemctl daemon-reload; echo "Servicio quitado."; exit 0;;
  *) echo "Opción desconocida: $1"; exit 1;; esac; done
[ "$DRY" = 1 ] || [ "$(id -u)" = 0 ] || { echo "Ejecútalo con sudo."; exit 1; }
EXEC="/usr/bin/python3 -I $DIR/vigilante-red.py --duracion $DURACION --datos $DATOS"
[ -n "$REPO" ] && EXEC="$EXEC --tablero $REPO"
[ -n "$NTFY" ] && EXEC="$EXEC --ntfy $NTFY"
CONTENIDO="[Unit]
Description=Vigilante de red (micro cortes)
After=network-online.target
Wants=network-online.target

[Service]
User=$USUARIO
SupplementaryGroups=systemd-journal
ExecStart=$EXEC
Restart=on-failure
RestartSec=15
# Termina bien al acabar la semana (no se reinicia solo)

[Install]
WantedBy=multi-user.target"
if [ "$DRY" = 1 ]; then echo "$CONTENIDO"; exit 0; fi
if [ -n "$REPO" ] && [ "$(sudo -u "$USUARIO" git -C "$REPO" rev-parse --abbrev-ref HEAD)" != "main" ]; then
  echo "ERROR: $REPO no está en la rama main (el tablero lee la principal). Haz 'git checkout main && git pull' o usa un clon exclusivo con --repo."; exit 1; fi
if [ -n "$REPO" ] && ! sudo -u "$USUARIO" env GIT_TERMINAL_PROMPT=0 git -C "$REPO" push --dry-run -q origin HEAD >/dev/null 2>&1; then
  echo "ERROR: con tu usuario no puedo hacer push desde $REPO (credenciales). Configura una clave SSH sin passphrase o un token y prueba 'git push'."; exit 1; fi
mkdir -p "$DATOS"; chown "$USUARIO" "$DATOS"
echo "$CONTENIDO" > "$UNIT"
systemctl daemon-reload && systemctl enable --now vigilante-red
echo "Instalado. Estado:  systemctl status vigilante-red   ·  Log:  journalctl -u vigilante-red -f   ·  Datos: $DATOS"
