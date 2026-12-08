#!/bin/bash
# Comparte en la red la HP LaserJet MFP M140w conectada por USB al mini PC (T-007).
#
# Usa ipp-usb: la impresora habla IPP por USB (IPP-over-USB) y ipp-usb la publica en la LAN tal cual,
# como si fuera una impresora de red con AirPrint/Mopria (imprimir y escanear por eSCL), anunciada por mDNS.
# No hace falta CUPS ni driver en el mini PC: Ubuntu no trae driver hpcups para la M140w, va «driverless».
#
# Uso, en el mini PC:   sudo ./instalar-en-minipc.sh           # instala y configura
#                       ./instalar-en-minipc.sh comprobar       # sin sudo: ¿la ve? ¿la publica?
set -euo pipefail

CONF=/etc/ipp-usb/ipp-usb.conf

comprobar() {
  echo "== USB"
  if lsusb -d 03f0: 2>/dev/null | grep -q .; then
    lsusb -d 03f0:
    # Clase 7 (impresora), subclase 1, protocolo 4 = IPP-over-USB.
    if lsusb -v -d 03f0: 2>/dev/null | grep -A2 'bInterfaceClass *7 ' | grep -q 'bInterfaceProtocol *4'; then
      echo "La impresora ofrece IPP-over-USB: ipp-usb puede publicarla."
    else
      echo "AVISO: no veo una interfaz IPP-over-USB (clase 7/1/4); ipp-usb no la podrá publicar." >&2
    fi
  else
    echo "No hay ninguna HP conectada por USB." >&2
  fi
  echo "== ipp-usb"
  systemctl is-active ipp-usb || true
  grep -E '^\s*interface' "$CONF" 2>/dev/null || echo "ipp-usb no está instalado"
  echo "== Puertos (60000 = primera impresora)"
  ss -Hltn '( sport >= :60000 )' || true
  if curl -fs -m3 -o /dev/null "http://localhost:60000/"; then
    echo "Responde en http://$(hostname).local:60000/ (página de la impresora) e ipp://$(hostname).local:60000/ipp/print"
  fi
}

[ "${1:-}" = comprobar ] && { comprobar; exit 0; }
[ "$(id -u)" = 0 ] || { echo "Lánzalo con sudo (o «$0 comprobar» para mirar sin cambiar nada)." >&2; exit 1; }

apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y ipp-usb avahi-daemon usbutils curl

# Escuchar en todas las interfaces (por defecto solo en loopback) y anunciarla por DNS-SD.
sed -i -E 's/^(\s*interface\s*=\s*)loopback/\1all/; s/^(\s*dns-sd\s*=\s*)disable/\1enable/' "$CONF"
grep -qE '^\s*interface\s*=\s*all' "$CONF" || { echo "No he podido poner interface = all en $CONF" >&2; exit 1; }

# Si hay cortafuegos activo, abrir el rango de ipp-usb solo a la LAN.
if command -v ufw >/dev/null && ufw status | grep -q 'Status: active'; then
  ufw allow from 192.168.1.0/24 to any port 60000:60010 proto tcp comment 'ipp-usb (impresora)'
fi

# ipp-usb lo arranca udev al enchufar la impresora; si ya está enchufada, reiniciarlo para coger la config.
systemctl restart ipp-usb 2>/dev/null || true
sleep 3
comprobar
