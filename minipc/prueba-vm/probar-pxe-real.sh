#!/usr/bin/env bash
# Prueba el proxy-DHCP con firmware PXE real (QEMU), en una red Docker aislada que imita la LAN:
#   10.77.0.1  "router": dnsmasq normal que reparte IPs (como el router de casa)
#   10.77.0.2  el dnsmasq proxy-DHCP + TFTP del kit, con la plantilla real
#   VM         QEMU con la MAC del mini PC, sin disco, arrancando por red (UEFI con OVMF y BIOS con SeaBIOS/iPXE)
# Éxito = el firmware descarga por TFTP el cargador y GRUB/pxelinux lee su configuración y pide el kernel.
set -euo pipefail
KIT="$(cd "$(dirname "$0")/.." && pwd)"
. "$KIT/config.env"
T=""
limpiar() { docker rm -f minipc-p-router minipc-p-proxy minipc-p-vm >/dev/null 2>&1 || true; docker network rm minipc-prueba >/dev/null 2>&1 || true; [ -z "$T" ] || rm -rf "$T"; }
limpiar; T="$(mktemp -d)"; trap limpiar EXIT
docker network create --subnet 10.77.0.0/24 --gateway 10.77.0.254 minipc-prueba >/dev/null
python3 "$KIT/render.py" "$KIT/pxe/dnsmasq.conf.plantilla" "$T/proxy.conf" MAC="$(echo "$MINIPC_MAC" | tr A-F a-f)" \
  PXE_IFACE=eth0 PXE_SUBNET=10.77.0.0
printf 'port=0\nlog-dhcp\ninterface=eth0\ndhcp-range=10.77.0.100,10.77.0.150,1h\ndhcp-option=3,10.77.0.254\n' > "$T/router.conf"
docker build -q -t minipc-dnsmasq "$KIT/pxe" >/dev/null
docker build -q -t minipc-qemu "$KIT/prueba-vm" >/dev/null
docker run -d --name minipc-p-router --network minipc-prueba --ip 10.77.0.1 --cap-add NET_ADMIN \
  -v "$T/router.conf:/etc/dnsmasq-minipc.conf:ro" minipc-dnsmasq >/dev/null
docker run -d --name minipc-p-proxy --network minipc-prueba --ip 10.77.0.2 --cap-add NET_ADMIN \
  -v "$T/proxy.conf:/etc/dnsmasq-minipc.conf:ro" -v "$PXE_DIR/tftp:/srv/tftp:ro" minipc-dnsmasq >/dev/null
fallos=0
for modo in uefi bios; do
  if [ $modo = uefi ]; then fw="-bios /usr/share/OVMF/OVMF.fd"; espera="grub.cfg"; else fw=""; espera="pxelinux.cfg/default"; fi
  docker run -d --name minipc-p-vm --network minipc-prueba --ip 10.77.0.50 --cap-add NET_ADMIN --device /dev/net/tun \
    --device /dev/kvm minipc-qemu sh -c "
      ip addr flush dev eth0 && ip link add br0 type bridge && ip link set eth0 master br0 &&
      ip tuntap add tap0 mode tap && ip link set tap0 master br0 && ip link set tap0 up && ip link set br0 up &&
      exec qemu-system-x86_64 -enable-kvm -m 1024 $fw -boot n -display none \
        -netdev tap,id=n0,ifname=tap0,script=no,downscript=no -device virtio-net-pci,netdev=n0,mac=$MINIPC_MAC" >/dev/null
  ok=0
  for _ in $(seq 1 45); do
    docker logs minipc-p-proxy 2>&1 | grep -q "sent /srv/tftp/linux" && { ok=1; break; }
    sleep 2
  done
  docker rm -f minipc-p-vm >/dev/null
  echo "--- $modo: registro del proxy"
  docker logs minipc-p-proxy 2>&1 | grep -E "PXE|tftp|sent|failed|error|boot" | grep -v "vendor class" | tail -12
  if [ $ok = 1 ] && docker logs minipc-p-proxy 2>&1 | grep -q "$espera"; then echo "OK    $modo: cargador, configuración y kernel servidos"
  else echo "FALLO $modo"; fallos=$((fallos+1)); fi
  docker restart minipc-p-proxy >/dev/null; sleep 1
done
exit $fallos
