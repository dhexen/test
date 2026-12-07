#!/usr/bin/env bash
# Prueba la instalación completa en una máquina virtual (QEMU/KVM dentro de Docker, sin sudo):
# arranca por red con UEFI, con la MISMA MAC que el mini PC y contra el mismo servidor HTTP y autoinstall.
# La red de la VM es la de usuario de QEMU (su propio TFTP con el árbol de ~/minipc-pxe/tftp), así que
# no sale a la LAN ni se confunde con el mini PC real. La red va antes que el disco en el orden de
# arranque, como en un PC que ya tenía sistema: sirve para comprobar que tras instalar no reinstala.
#
# Uso: probar-en-vm.sh arrancar | parar | captura <fichero.png> | ssh [orden]
# SSH a la VM: puerto 2222 de este equipo.
set -euo pipefail
KIT="$(cd "$(dirname "$0")/.." && pwd)"
. "$KIT/config.env"
VM="$PXE_DIR/vm"; mkdir -p "$VM"
case "${1:-}" in
  arrancar)
    docker build -q -t minipc-qemu "$KIT/prueba-vm" >/dev/null
    docker rm -f minipc-vm >/dev/null 2>&1 || true
    rm -f "$VM/disco.qcow2"
    docker run --rm -v "$VM:/vm" minipc-qemu sh -c 'qemu-img create -q -f qcow2 /vm/disco.qcow2 40G'
    docker run -d --name minipc-vm --net host --device /dev/kvm -v "$VM:/vm" -v "$PXE_DIR/tftp:/srv/tftp:ro" minipc-qemu \
      qemu-system-x86_64 -enable-kvm -machine q35 -cpu host -smp 2 -m 8192 \
        -bios /usr/share/OVMF/OVMF.fd \
        -drive file=/vm/disco.qcow2,if=none,id=d0 -device virtio-blk-pci,drive=d0,bootindex=2 \
        -netdev user,id=n0,tftp=/srv/tftp,bootfile=bootx64.efi,hostfwd=tcp:127.0.0.1:2222-:22 \
        -device virtio-net-pci,netdev=n0,mac="$MINIPC_MAC",bootindex=1 \
        -display none -vga std -serial file:/vm/serie.log -monitor unix:/vm/monitor.sock,server,nowait >/dev/null
    echo "VM en marcha (docker logs minipc-vm; capturas con: $0 captura f.png)" ;;
  parar) docker rm -f minipc-vm >/dev/null 2>&1; echo "VM parada" ;;
  captura)
    docker exec minipc-vm sh -c "echo 'screendump /vm/pantalla.ppm' | socat - UNIX-CONNECT:/vm/monitor.sock >/dev/null"
    sleep 1; python3 "$KIT/prueba-vm/ppm2png.py" "$VM/pantalla.ppm" "${2:-$VM/pantalla.png}" ;;
  ssh) shift; ssh -i "$MINIPC_SSH_KEY" -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
         -o LogLevel=ERROR "$MINIPC_USER@127.0.0.1" "$@" ;;
  *) sed -n '2,10p' "$0"; exit 1 ;;
esac
