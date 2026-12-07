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

for t in curl openssl python3 xorriso docker ssh-keygen; do
  command -v "$t" >/dev/null || { echo "Falta «$t»."; exit 1; }
done

echo "== Descargas de Ubuntu $UBUNTU_VERSION"
( cd "$DESC"
  curl -fsS -o SHA256SUMS "$BASE/SHA256SUMS"
  iso_ok() { grep -E " \*?$ISO\$" SHA256SUMS | sha256sum -c --status 2>/dev/null; }
  if iso_ok; then
    echo "$ISO ya descargada y verificada"
  else
    echo "Descargando $ISO (unos 3 GB)…"
    curl -fL -C - -o "$ISO" "$BASE/$ISO" || true
    iso_ok || { rm -f "$ISO"; curl -fL -o "$ISO" "$BASE/$ISO"; }
    grep -E " \*?$ISO\$" SHA256SUMS | sha256sum -c
  fi
  [ -s "$NB" ] || curl -fL -o "$NB" "$BASE/$NB" )

echo "== Árbol TFTP (shim/grub firmados para UEFI y pxelinux para BIOS)"
# Se extrae aparte y se copia encima: $TFTP está montado en el contenedor y no se puede borrar.
NBX="$(mktemp -d)"
tar -xzf "$DESC/$NB" -C "$NBX" --strip-components=2 ./amd64/
rsync -a --delete --exclude grub/grub.cfg --exclude pxelinux.cfg/default "$NBX/" "$TFTP/"
rm -rf "$NBX"
# Ubuntu no publica la suma del tarball netboot: se comprueba que kernel, initrd y shim son
# idénticos a los de la ISO (que sí está verificada). grubx64.efi es el GRUB de red, firmado por
# Canonical (con Secure Boot lo valida el propio shim).
TMPV="$(mktemp -d)"; trap 'rm -rf "$TMPV"' EXIT
xorriso -osirrox on -indev "$DESC/$ISO" -extract /casper/vmlinuz "$TMPV/linux" \
  -extract /casper/initrd "$TMPV/initrd" -extract /EFI/boot/bootx64.efi "$TMPV/bootx64.efi" 2>/dev/null
for f in linux initrd bootx64.efi; do
  cmp -s "$TMPV/$f" "$TFTP/$f" || { echo "ERROR: $f del netboot no coincide con el de la ISO verificada"; exit 1; }
done
echo "netboot: linux, initrd y bootx64.efi coinciden con la ISO verificada"
ln -f "$DESC/$ISO" "$HTTP/ubuntu.iso" 2>/dev/null || cp -f "$DESC/$ISO" "$HTTP/ubuntu.iso"
# Kernel e initrd también por HTTP: GRUB los baja de ahí (rápido y con reintentos de TCP); por TFTP
# el initrd (~100 MB) falló en el mini PC real (kernel panic «unable to mount root fs»).
mkdir -p "$HTTP/boot"
for f in linux initrd; do ln -f "$TFTP/$f" "$HTTP/boot/$f" 2>/dev/null || cp -f "$TFTP/$f" "$HTTP/boot/$f"; done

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
   LOCALE="$LOCALE" TIMEZONE="$TZ_" PASSWORD_HASH="$HASH" SSH_KEYS_JSON="$KEYS_JSON"
   MINIPC_IP="$MINIPC_IP" LAN_GATEWAY="$LAN_GATEWAY")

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
if [ -f "$PXE_DIR/estado" ]; then "$KIT/servidor-pxe.sh" aplicar-estado; else "$KIT/servidor-pxe.sh" armar; fi
echo "Listo. Arranca el servidor con: $KIT/servidor-pxe.sh arrancar"
