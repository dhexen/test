#!/usr/bin/env bash
# Prepara en ~/minipc-pxe todo lo que sirve el arranque por red del mini PC:
# descarga y verifica Ubuntu, genera la clave SSH y la contraseña, y rellena las plantillas.
# No necesita sudo. Se puede repetir sin problema (no vuelve a descargar ni cambia la clave).
set -euo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
. "$KIT/config.env"
[ -n "$PXE_IP" ] || { echo "No encuentro la IP de $PXE_IFACE. Revisa PXE_IFACE en config.env."; exit 1; }

DESC="$PXE_DIR/descargas"; TFTP="$PXE_DIR/tftp"; HTTP="$PXE_DIR/http"; ETC="$PXE_DIR/etc"
mkdir -p "$DESC" "$TFTP" "$HTTP/autoinstall" "$ETC"
BASE="https://releases.ubuntu.com/$UBUNTU_SERIE"
ISO="ubuntu-$UBUNTU_VERSION-live-server-amd64.iso"
NB="ubuntu-$UBUNTU_VERSION-netboot-amd64.tar.gz"

echo "== Descargas de Ubuntu $UBUNTU_VERSION"
( cd "$DESC"
  curl -fsS -o SHA256SUMS "$BASE/SHA256SUMS"
  for f in "$NB" "$ISO"; do
    if ! grep -E " \*?$f\$" SHA256SUMS | sha256sum -c --status 2>/dev/null; then
      echo "Descargando $f…"
      curl -fL -C - -o "$f" "$BASE/$f"
      grep -E " \*?$f\$" SHA256SUMS | sha256sum -c
    else
      echo "$f ya descargado y verificado"
    fi
  done )

echo "== Árbol TFTP (shim/grub firmados para UEFI y pxelinux para BIOS)"
tar -xzf "$DESC/$NB" -C "$TFTP" --strip-components=2 ./amd64/
ln -f "$DESC/$ISO" "$HTTP/ubuntu.iso" 2>/dev/null || cp -f "$DESC/$ISO" "$HTTP/ubuntu.iso"

echo "== Acceso al mini PC"
if [ ! -f "$MINIPC_SSH_KEY" ]; then
  ssh-keygen -q -t ed25519 -N "" -C "$(whoami)@$(hostname)->$MINIPC_HOSTNAME" -f "$MINIPC_SSH_KEY"
  echo "Clave SSH creada: $MINIPC_SSH_KEY"
fi
if [ ! -f "$MINIPC_CLAVE_FILE" ]; then
  mkdir -p "$(dirname "$MINIPC_CLAVE_FILE")"; chmod 700 "$(dirname "$MINIPC_CLAVE_FILE")"
  ( umask 077; openssl rand -base64 18 | tr -d '/+=' > "$MINIPC_CLAVE_FILE" )
  echo "Contraseña de $MINIPC_USER en el mini PC guardada en $MINIPC_CLAVE_FILE"
fi
HASH="$(openssl passwd -6 -stdin < "$MINIPC_CLAVE_FILE")"
# Claves autorizadas: la de este equipo + las que ya entran en este equipo (p. ej. tu PC con Windows).
KEYS_JSON="$(python3 -c '
import json, sys
keys = [open(sys.argv[1]).read().strip()]
try:
    keys += [l.strip() for l in open(sys.argv[2]) if l.strip() and not l.startswith("#")]
except FileNotFoundError:
    pass
print(json.dumps(list(dict.fromkeys(keys))))' "$MINIPC_SSH_KEY.pub" "$HOME/.ssh/authorized_keys")"

MAC="$(echo "$MINIPC_MAC" | tr 'A-F' 'a-f')"
SUBNET="$(ip -4 -o route show dev "$PXE_IFACE" scope link | awk '{print $1}' | grep / | head -1 | cut -d/ -f1)"
LOCALE="${LANG:-es_ES.UTF-8}"
TZ_="$(timedatectl show -p Timezone --value 2>/dev/null || echo Europe/Madrid)"
V=(MAC="$MAC" PXE_IP="$PXE_IP" PXE_HTTP_PORT="$PXE_HTTP_PORT" PXE_IFACE="$PXE_IFACE" PXE_SUBNET="$SUBNET"
   USER="$MINIPC_USER" HOSTNAME="$MINIPC_HOSTNAME" UBUNTU_VERSION="$UBUNTU_VERSION"
   LOCALE="$LOCALE" TIMEZONE="$TZ_" PASSWORD_HASH="$HASH" SSH_KEYS_JSON="$KEYS_JSON")

echo "== Plantillas (servidor $PXE_IP, red $SUBNET, mini PC $MAC)"
R() { python3 "$KIT/render.py" "$1" "$2" "${V[@]}"; }
R "$KIT/autoinstall/user-data.plantilla" "$HTTP/autoinstall/user-data"
: > "$HTTP/autoinstall/meta-data"
: > "$HTTP/autoinstall/vendor-data"
R "$KIT/pxe/grub.cfg.plantilla" "$ETC/grub-instalar.cfg"
R "$KIT/pxe/pxelinux.plantilla" "$ETC/pxelinux-instalar.cfg"
cp "$KIT/pxe/grub-local.cfg" "$ETC/grub-local.cfg"
cp "$KIT/pxe/pxelinux-local.cfg" "$ETC/pxelinux-local.cfg"
R "$KIT/pxe/dnsmasq.conf.plantilla" "$ETC/dnsmasq.conf"
R "$KIT/pxe/nginx.conf" "$ETC/nginx.conf"
tar -czf "$HTTP/en-minipc.tar.gz" -C "$KIT/en-minipc" .
chmod -R a+rX "$TFTP" "$HTTP"
python3 -c 'import yaml' 2>/dev/null && python3 -c '
import sys, yaml; d = yaml.safe_load(open(sys.argv[1])); assert d["autoinstall"]["version"] == 1; print("user-data: YAML válido")' "$HTTP/autoinstall/user-data"

# Si aún no hay estado, queda «armado» (la próxima vez que arranque por red, instala).
[ -f "$PXE_DIR/estado" ] || echo armado > "$PXE_DIR/estado"
"$KIT/servidor-pxe.sh" aplicar-estado
echo "Listo. Arranca el servidor con: $KIT/servidor-pxe.sh arrancar"
