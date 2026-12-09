#!/bin/bash
# Apaga (o suspende) el mini PC cuando el agente del tablero no tiene trabajo.
# Lo lanza minipc-apagado-inactivo.timer cada 2 minutos. Nunca apaga si:
#  - existe /etc/minipc/no-apagar (o /run/minipc/no-apagar),
#  - el agente del tablero no está en marcha (p. ej. aún no se ha pasado del portátil a este equipo),
#  - hay alguien conectado por SSH o en consola,
#  - Claude está trabajando o el agente tiene órdenes en marcha (git, gh…),
#  - lleva encendido menos de MIN_ENCENDIDO_MIN minutos,
#  - el tablero ha puesto tareas en cola hace menos de SENAL_RECIENTE_MIN minutos (el agente aún no las ha cogido:
#    si se apagara ahora, el NAS ya mandó su WoL con el equipo encendido y nadie volvería a encenderlo).
set -u
CONF=/etc/minipc/minipc.conf
USUARIO=dhexen MODO=poweroff MIN_ENCENDIDO_MIN=6 COMPROBACIONES_INACTIVO=3 DESPERTAR_CADA_MIN=15
SENAL=https://api.github.com/repos/dhexen/tablero/contents/despertar.json?ref=despertar SENAL_RECIENTE_MIN=10
[ -f "$CONF" ] && . "$CONF"
ESTADO=/run/minipc/inactivo
mkdir -p /run/minipc

ocupado() { echo "Ocupado: $*"; echo 0 > "$ESTADO"; exit 0; }

[ "$MODO" = "nada" ] && ocupado "MODO=nada"
[ -e /etc/minipc/no-apagar ] || [ -e /run/minipc/no-apagar ] && ocupado "hay un fichero no-apagar"

up=$(cut -d. -f1 /proc/uptime)
[ "$up" -lt $((MIN_ENCENDIDO_MIN * 60)) ] && ocupado "encendido hace solo $((up / 60)) min"

# PID principal del servicio de usuario (no un «agente.py --comprobar» lanzado a mano).
agente=$(systemctl --machine="$USUARIO@.host" --user show -p MainPID --value tablero-agente 2>/dev/null)
[ -n "$agente" ] && [ "$agente" != 0 ] || ocupado "el agente del tablero no está en marcha"

# Hijos del agente que sean trabajo de verdad (claude, gh, scripts…). Los «git fetch/pull» con los que
# mira los repos cada minuto no cuentan: si no, nunca llegaría a contar varias comprobaciones seguidas.
for h in $(pgrep -P "$agente"); do
  c=$(ps -o comm= -p "$h" 2>/dev/null) || continue
  case "$c" in git|git-remote-ht*|ssh) ;; *) ocupado "el agente tiene procesos en marcha ($c)" ;; esac
done
# Claude lanzado a mano (p. ej. dentro de tmux) o sesiones de tmux abiertas.
pgrep -u "$USUARIO" -x claude >/dev/null && ocupado "Claude está en marcha"
pgrep -u "$USUARIO" -x 'tmux: server' >/dev/null && ocupado "hay una sesión de tmux abierta"

[ -n "$(who)" ] && ocupado "hay sesiones abiertas: $(who | awk '{print $1"@"$2}' | xargs)"
ss -Htn state established '( sport = :22 )' | grep -q . && ocupado "hay conexiones SSH"

n=$(( $(cat "$ESTADO" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$ESTADO"
if [ "$n" -lt "$COMPROBACIONES_INACTIVO" ]; then
  echo "Sin trabajo ($n/$COMPROBACIONES_INACTIVO)"
  exit 0
fi

# Última comprobación, solo antes de apagar (una consulta a GitHub cada ~6 min como mucho): ¿tareas recién puestas?
if [ -n "$SENAL" ] && [ "${SENAL_RECIENTE_MIN:-0}" -gt 0 ]; then
  ts=$(curl -sf -m20 -H "Accept: application/vnd.github.raw" -H "User-Agent: minipc" "$SENAL" \
       | tr -d ' \r\n' | sed -n 's/.*"ts":\([0-9]*\).*/\1/p')
  if [ -n "$ts" ] && [ $(( $(date +%s) - ts )) -lt $((SENAL_RECIENTE_MIN * 60)) ]; then
    ocupado "el tablero puso tareas en cola hace $(( ($(date +%s) - ts) / 60 )) min"
  fi
fi

echo 0 > "$ESTADO"
if [ "${DESPERTAR_CADA_MIN:-0}" -gt 0 ]; then
  rtcwake -m no -s $((DESPERTAR_CADA_MIN * 60)) && echo "Me despertaré solo dentro de $DESPERTAR_CADA_MIN min"
fi
/opt/minipc/wol.sh
echo "Sin trabajo: $MODO"
case "$MODO" in
  suspend) systemctl suspend ;;
  *)       systemctl poweroff ;;
esac
