#!/usr/bin/env bash
# Prueba el dnsmasq proxy-DHCP con la configuración real (plantilla rellenada) en una red Docker aislada:
# la MAC del mini PC debe recibir la oferta PXE (UEFI -> bootx64.efi, BIOS -> pxelinux.0) y otra MAC, nada.
set -euo pipefail
KIT="$(cd "$(dirname "$0")/.." && pwd)"
. "$KIT/config.env"
T="$(mktemp -d)"; trap 'docker rm -f minipc-prueba-dhcp >/dev/null 2>&1; docker network rm minipc-prueba >/dev/null 2>&1; rm -rf "$T"' EXIT
docker network create --subnet 10.77.0.0/24 minipc-prueba >/dev/null
python3 "$KIT/render.py" "$KIT/pxe/dnsmasq.conf.plantilla" "$T/dnsmasq.conf" MAC="$(echo "$MINIPC_MAC" | tr A-F a-f)" \
  PXE_IFACE=eth0 PXE_SUBNET=10.77.0.0
docker build -q -t minipc-dnsmasq "$KIT/pxe" >/dev/null
docker run -d --name minipc-prueba-dhcp --network minipc-prueba --ip 10.77.0.2 --cap-add NET_ADMIN \
  -v "$T/dnsmasq.conf:/etc/dnsmasq-minipc.conf:ro" -v "$PXE_DIR/tftp:/srv/tftp:ro" minipc-dnsmasq >/dev/null
sleep 2
fallos=0
prueba() {  # mac arq esperado
  local r; r="$(docker run --rm --network minipc-prueba -v "$KIT/prueba-vm:/p:ro" python:3-alpine \
               python3 /p/cliente_pxe.py "$1" "$2" || true)"
  if [[ "$r" == *"$3"* ]]; then echo "OK    $1 arq=$2: $r"; else echo "FALLO $1 arq=$2: $r (esperaba: $3)"; fallos=$((fallos+1)); fi
}
prueba "$MINIPC_MAC" 7 "fichero='bootx64.efi' servidor=10.77.0.2"
prueba "$MINIPC_MAC" 9 "fichero='bootx64.efi' servidor=10.77.0.2"
prueba "$MINIPC_MAC" 0 "fichero='pxelinux.0' servidor=10.77.0.2"
prueba 52:54:00:12:34:56 7 "sin respuesta"
echo "--- registro de dnsmasq"; docker logs minipc-prueba-dhcp 2>&1 | grep -E "PXE|proxy|ignored|tftp" | tail -8
exit $fallos
