#!/usr/bin/env bash
# Lleva al mini PC (ya instalado) los scripts de WoL actuales, sin reinstalar nada. Desde el portátil.
# Uso: aplicar-wol.sh [host]
set -euo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
. "$KIT/config.env"
HOST="${1:-$("$KIT/buscar-minipc.sh")}"
[ -n "$HOST" ] || { echo "No encuentro el mini PC ($MINIPC_MAC) en la red (¿está encendido?)."; exit 1; }
SSHO=(-i "$MINIPC_SSH_KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$PXE_DIR/known_hosts")
R="$MINIPC_USER@$HOST"
scp -q "${SSHO[@]}" "$KIT/en-minipc/wol.sh" "$KIT/en-minipc/wol-apagado.sh" "$R:/tmp/"
ssh "${SSHO[@]}" "$R" "sudo -S -p '' sh -c 'install -m 755 /tmp/wol.sh /opt/minipc/wol.sh && mkdir -p /usr/lib/systemd/system-shutdown && install -m 755 /tmp/wol-apagado.sh /usr/lib/systemd/system-shutdown/minipc-wol && /opt/minipc/wol.sh'" < "$MINIPC_CLAVE_FILE"
