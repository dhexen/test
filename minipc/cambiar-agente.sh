#!/usr/bin/env bash
# Decide qué equipo hace de agente del tablero. Nunca deja los dos a la vez (cogerían las mismas tareas).
# Uso: cambiar-agente.sh minipc     para el agente del portátil y lo activa en el mini PC
#      cambiar-agente.sh portatil   al revés
#      cambiar-agente.sh estado
# Si el agente que se va a parar está trabajando en una tarea, se niega (salvo con --forzar).
# OJO: no lo lances desde una tarea del propio agente (se pararía a sí mismo a mitad).
set -euo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
. "$KIT/config.env"
HOST="${MINIPC_HOST:-$("$KIT/buscar-minipc.sh")}"
FORZAR=0; [[ " $* " == *" --forzar "* ]] && FORZAR=1
ORDEN="$(printf "%s\n" "$@" | grep -vx -- --forzar | head -1)"
SSHO=(-i "$MINIPC_SSH_KEY" -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new
      -o UserKnownHostsFile="$PXE_DIR/known_hosts")
rsh() { [ -n "$HOST" ] || { echo "El mini PC no está encendido (prueba: $KIT/despertar.py)"; exit 1; }
        ssh "${SSHO[@]}" "$MINIPC_USER@$HOST" "$@"; }
# ¿Trabajando? = el agente tiene hijos que no son sus «git fetch» periódicos (claude, gh…).
trabajando='pid=$(systemctl --user show -p MainPID --value tablero-agente); [ "${pid:-0}" != 0 ] && ps -o comm= --ppid "$pid" | grep -qvE "^(git|git-remote-ht.*|ssh)$"'

estado() {
  echo "Portátil: $(systemctl --user is-active tablero-agente) / $(systemctl --user is-enabled tablero-agente 2>/dev/null)"
  if [ -n "$HOST" ]; then
    echo "Mini PC ($HOST): $(rsh 'echo $(systemctl --user is-active tablero-agente) / $(systemctl --user is-enabled tablero-agente 2>/dev/null)')"
  else
    echo "Mini PC: apagado o no encontrado"
  fi
}

case "${ORDEN:-estado}" in
  minipc)
    if bash -c "$trabajando" && [ $FORZAR = 0 ]; then
      echo "El agente del portátil está trabajando en una tarea. Espera a que acabe o usa --forzar."; exit 1
    fi
    rsh true
    systemctl --user disable --now tablero-agente
    rsh 'systemctl --user enable --now tablero-agente'
    echo "Hecho: el agente está ahora en el mini PC."; estado ;;
  portatil)
    if [ -n "$HOST" ]; then
      if rsh "$trabajando" && [ $FORZAR = 0 ]; then
        echo "El agente del mini PC está trabajando en una tarea. Espera a que acabe o usa --forzar."; exit 1
      fi
      rsh 'systemctl --user disable --now tablero-agente'
    else
      echo "AVISO: el mini PC está apagado; al encenderse arrancaría su agente. Enciéndelo y repite para desactivarlo."
      exit 1
    fi
    systemctl --user enable --now tablero-agente
    echo "Hecho: el agente está ahora en el portátil."; estado ;;
  estado) estado ;;
  *) sed -n '2,8p' "$0"; exit 1 ;;
esac
