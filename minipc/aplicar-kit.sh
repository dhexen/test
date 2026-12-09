#!/usr/bin/env bash
# Lleva al mini PC (ya instalado) todos los scripts y servicios de en-minipc/ y vuelve a ejecutar instalar-root.sh
# (idempotente: no toca /etc/minipc/minipc.conf si ya existe). Desde el portátil. Uso: aplicar-kit.sh [host]
# Si cambia el parámetro del kernel del watchdog (watchdog.sh), hace falta reiniciar el mini PC para que valga.
set -euo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
. "$KIT/config.env"
HOST="${1:-$("$KIT/buscar-minipc.sh")}"
[ -n "$HOST" ] || { echo "No encuentro el mini PC ($MINIPC_MAC) en la red (¿está encendido?)."; exit 1; }
SSHO=(-i "$MINIPC_SSH_KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$PXE_DIR/known_hosts")
R="$MINIPC_USER@$HOST"
tar -C "$KIT/en-minipc" -cf - . | ssh "${SSHO[@]}" "$R" 'rm -rf /tmp/en-minipc && mkdir /tmp/en-minipc && tar -C /tmp/en-minipc -xf -'
ssh "${SSHO[@]}" "$R" "sudo -S -p '' sh -c 'cp -r /tmp/en-minipc/. /opt/minipc/ && /opt/minipc/instalar-root.sh $MINIPC_USER'" < "$MINIPC_CLAVE_FILE"
