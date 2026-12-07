#!/usr/bin/env bash
# Servidor de arranque por red del mini PC (dos contenedores Docker con red de host, sin sudo):
#   minipc-pxe-dhcp  dnsmasq proxy-DHCP + TFTP, solo responde a la MAC del mini PC
#   minipc-pxe-http  nginx con la ISO y la configuración de autoinstall (puerto PXE_HTTP_PORT)
#
# Uso: servidor-pxe.sh arrancar | parar | estado | armar | desarmar | logs
#   armar     la próxima vez que el mini PC arranque por red, se instala Ubuntu (BORRA SU DISCO)
#   desarmar  el arranque por red solo pasa al disco (lo hace solo el vigilante al acabar la instalación)
set -euo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
. "$KIT/config.env"
ETC="$PXE_DIR/etc"; TFTP="$PXE_DIR/tftp"

aplicar_estado() {
  local e; e="$(cat "$PXE_DIR/estado" 2>/dev/null || echo armado)"
  mkdir -p "$TFTP/grub" "$TFTP/pxelinux.cfg"
  if [ "$e" = armado ]; then
    cp "$ETC/grub-instalar.cfg" "$TFTP/grub/grub.cfg"
    cp "$ETC/pxelinux-instalar.cfg" "$TFTP/pxelinux.cfg/default"
  else
    cp "$ETC/grub-local.cfg" "$TFTP/grub/grub.cfg"
    cp "$ETC/pxelinux-local.cfg" "$TFTP/pxelinux.cfg/default"
  fi
  echo "Arranque por red: $e"
}

case "${1:-estado}" in
  arrancar)
    [ -f "$ETC/dnsmasq.conf" ] || { echo "Primero: $KIT/preparar-pxe.sh"; exit 1; }
    aplicar_estado
    docker build -q -t minipc-dnsmasq "$KIT/pxe" >/dev/null
    docker rm -f minipc-pxe-dhcp minipc-pxe-http >/dev/null 2>&1 || true
    docker run -d --name minipc-pxe-dhcp --restart unless-stopped --net host \
      --cap-add NET_ADMIN --cap-add NET_RAW \
      -v "$ETC/dnsmasq.conf:/etc/dnsmasq-minipc.conf:ro" -v "$TFTP:/srv/tftp:ro" minipc-dnsmasq >/dev/null
    docker run -d --name minipc-pxe-http --restart unless-stopped --net host \
      -v "$ETC/nginx.conf:/etc/nginx/conf.d/default.conf:ro" -v "$PXE_DIR/http:/srv/http:ro" nginx:alpine >/dev/null
    # Vigilante: termina la instalación y aprovisiona solo, aunque nadie esté mirando.
    mkdir -p "$HOME/.config/systemd/user"
    cat > "$HOME/.config/systemd/user/minipc-vigilante.service" <<UNIT
[Unit]
Description=Vigila la instalación del mini PC del agente y lo aprovisiona
After=network-online.target

[Service]
Environment=PATH=$PATH
ExecStart=$KIT/vigilante.sh
Restart=on-failure
RestartSec=60

[Install]
WantedBy=default.target
UNIT
    systemctl --user daemon-reload
    systemctl --user enable minipc-vigilante.service >/dev/null 2>&1
    systemctl --user restart minipc-vigilante.service
    sleep 2
    "$0" estado ;;
  parar)
    docker rm -f minipc-pxe-dhcp minipc-pxe-http >/dev/null 2>&1 || true
    # Desde el propio vigilante solo se paran los contenedores (él se desactiva solo).
    [ -n "${MINIPC_DESDE_VIGILANTE:-}" ] || systemctl --user disable --now minipc-vigilante.service >/dev/null 2>&1 || true
    echo "Servidor PXE parado" ;;
  estado)
    echo "Estado: $(cat "$PXE_DIR/estado" 2>/dev/null || echo 'sin preparar')"
    docker ps -a --filter name=minipc-pxe --format '{{.Names}}: {{.Status}}'
    echo "Vigilante: $(systemctl --user is-active minipc-vigilante.service 2>/dev/null)"
    curl -fsS -o /dev/null -w "HTTP %{http_code} en http://$PXE_IP:$PXE_HTTP_PORT/autoinstall/user-data\n" \
      "http://$PXE_IP:$PXE_HTTP_PORT/autoinstall/user-data" || echo "HTTP no responde" ;;
  armar)    echo armado > "$PXE_DIR/estado"; date +%s > "$PXE_DIR/armado-desde"; rm -f "$PXE_DIR/aviso-iso" "$PXE_DIR/known_hosts"
            aplicar_estado ;;
  desarmar) echo instalado > "$PXE_DIR/estado"; aplicar_estado ;;
  aplicar-estado) aplicar_estado ;;
  logs) docker logs --tail "${2:-50}" minipc-pxe-dhcp 2>&1; docker logs --tail "${2:-50}" minipc-pxe-http 2>&1 ;;
  *) sed -n '2,9p' "$0"; exit 1 ;;
esac
