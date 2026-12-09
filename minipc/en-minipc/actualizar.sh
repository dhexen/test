#!/bin/bash
# Actualizaciones de seguridad del mini PC. Los temporizadores de Ubuntu (apt-daily con hasta 12 h de retraso
# aleatorio) casi nunca llegan a dispararse en un equipo que está encendido solo ratos: del 07/12 al 09/12/2026 no
# se actualizó la lista de paquetes ni una vez, así que unattended-upgrades no encontraba nada que instalar.
# Lo lanza minipc-actualizar.timer a los pocos minutos de cada arranque (y cada 6 h si sigue encendido). Arranca los
# mismos servicios de Ubuntu, que ya respetan sus intervalos (APT::Periodic, 1 día): si toca, refresca la lista e
# instala las actualizaciones de seguridad; si no, no hacen nada. apagado-inactivo.sh no apaga mientras tanto.
# Un kernel nuevo vale desde el siguiente arranque, que llega solo porque el mini PC se apaga y enciende a diario.
set -u
systemctl start apt-daily.service || echo "apt-daily falló"
systemctl start apt-daily-upgrade.service || echo "apt-daily-upgrade falló"
echo "Lista de paquetes de: $(stat -c %y /var/lib/apt/periodic/update-success-stamp 2>/dev/null | cut -d. -f1)"
[ -e /var/run/reboot-required ] && echo "Hay actualizaciones que piden reiniciar: se aplicarán en el próximo arranque"
exit 0
