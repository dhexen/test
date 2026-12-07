#!/bin/bash
# Pone la entrada «ubuntu» la primera del orden de arranque UEFI, para que el mini PC
# arranque del disco y no vuelva a intentar el arranque por red (que lo reinstalaría).
command -v efibootmgr >/dev/null && [ -d /sys/firmware/efi ] || { echo "Sin UEFI: nada que hacer"; exit 0; }
out=$(efibootmgr) || exit 0
ubuntu=$(echo "$out" | grep -iE '^Boot[0-9A-F]{4}\*? +ubuntu' | head -1 | sed -E 's/^Boot([0-9A-F]{4}).*/\1/')
[ -n "$ubuntu" ] || { echo "No hay entrada ubuntu"; exit 0; }
order=$(echo "$out" | sed -n 's/^BootOrder: //p')
new="$ubuntu$(echo ",$order" | sed -E "s/,$ubuntu//g")"
[ "$new" = "$order" ] && { echo "Orden ya correcto: $order"; exit 0; }
efibootmgr -o "$new" >/dev/null && echo "Orden de arranque: $order -> $new"
