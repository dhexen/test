#!/bin/bash
# Apaga (o suspende) el mini PC cuando el agente del tablero no tiene trabajo.
# Lo lanza minipc-apagado-inactivo.timer cada 2 minutos. Nunca apaga si:
#  - existe /etc/minipc/no-apagar (o /run/minipc/no-apagar),
#  - el agente del tablero no está en marcha (p. ej. aún no se ha pasado del portátil a este equipo),
#  - hay alguien conectado por SSH o en consola,
#  - Claude está trabajando o el agente tiene órdenes en marcha (git, gh…),
#  - se están instalando actualizaciones (apt, dpkg, unattended-upgrades, minipc-actualizar),
#  - lleva encendido menos de MIN_ENCENDIDO_MIN minutos,
#  - el agente no ha confirmado hace poco que no hay tareas en cola (marca SIN_COLA, la toca cada vuelta completa
#    por los repos sin errores): si no puede leer el tablero (GitHub caído, red…), no se apaga con tareas pendientes.
#    Pasados LIMITE_SIN_CONFIRMAR_MIN sin confirmación, se apaga igualmente para no quedarse encendido para siempre.
#  - el tablero ha puesto tareas en cola hace menos de SENAL_RECIENTE_MIN minutos (el agente aún no las ha cogido:
#    si se apagara ahora, el NAS ya mandó su WoL con el equipo encendido y nadie volvería a encenderlo).
#  - hay una espera de cuota programada (fichero DESPERTAR_HASTA, que escribe el agente) y no se ha podido dejar la
#    alarma de la RTC (rtcwake): apagado así, nadie lo volvería a encender.
# Con una espera de cuota, antes de apagar se programa la alarma de la RTC unos minutos antes de la hora de renovación
# (una sola alarma: si ya hay una para esa hora no se toca; si hay otra más próxima se respeta, y la siguiente se
# programa al despertar, en el siguiente apagado).
# Una sesión de tmux o un Claude lanzado fuera del agente (p. ej. algo que una tarea dejó en segundo plano) solo
# lo mantienen encendido LIMITE_SUELTOS_MIN desde el último trabajo del agente o sesión abierta; después se ignoran.
set -u
CONF=/etc/minipc/minipc.conf
USUARIO=dhexen MODO=poweroff MIN_ENCENDIDO_MIN=6 COMPROBACIONES_INACTIVO=3 DESPERTAR_CADA_MIN=15
SENAL=https://api.github.com/repos/dhexen/tablero/contents/despertar.json?ref=despertar SENAL_RECIENTE_MIN=10
SIN_COLA_MAX_MIN=5 LIMITE_SIN_CONFIRMAR_MIN=120 LIMITE_SUELTOS_MIN=240
[ -f "$CONF" ] && . "$CONF"
SIN_COLA=${SIN_COLA:-/home/$USUARIO/.local/state/tablero-agente/sin-cola}
DESPERTAR_HASTA=${DESPERTAR_HASTA:-$(dirname "$SIN_COLA")/despertar-hasta}
ALARMA_RTC=${ALARMA_RTC:-/sys/class/rtc/rtc0/wakealarm}
ANTELACION_MIN=${ANTELACION_MIN:-3}
ESTADO=/run/minipc/inactivo
TRABAJO=/run/minipc/ultimo-trabajo   # se toca cada vez que hay trabajo del agente o alguien conectado
mkdir -p /run/minipc

ocupado() { echo "Ocupado: $*"; echo 0 > "$ESTADO"; exit 0; }
trabajando() { touch "$TRABAJO"; ocupado "$@"; }
ahora=$(date +%s)
up=$(cut -d. -f1 /proc/uptime)
arranque=$((ahora - up))
edad_min() { local t; t=$(stat -c %Y "$1" 2>/dev/null) || t=0; [ "$t" -lt "$arranque" ] && t=$arranque; echo $(( (ahora - t) / 60 )); }

[ "$MODO" = "nada" ] && ocupado "MODO=nada"
[ -e /etc/minipc/no-apagar ] || [ -e /run/minipc/no-apagar ] && ocupado "hay un fichero no-apagar"

[ "$up" -lt $((MIN_ENCENDIDO_MIN * 60)) ] && ocupado "encendido hace solo $((up / 60)) min"

# Actualizaciones del sistema: cortarlas a medias puede dejar paquetes rotos.
for u in minipc-actualizar apt-daily apt-daily-upgrade; do
  systemctl is-active -q "$u.service" && ocupado "actualizando el sistema ($u)"
done
# Ojo: «unattended-upgrade-shutdown --wait-for-signal» está siempre en marcha y no es una actualización.
pgrep -x 'dpkg|apt|apt-get' >/dev/null && ocupado "actualizando el sistema (apt/dpkg)"
pgrep -f '^[^ ]*python3? [^ ]*/unattended-upgrade( |$)' >/dev/null && ocupado "actualizando el sistema (unattended-upgrade)"

# PID principal del servicio de usuario (no un «agente.py --comprobar» lanzado a mano).
agente=$(systemctl --machine="$USUARIO@.host" --user show -p MainPID --value tablero-agente 2>/dev/null)
[ -n "$agente" ] && [ "$agente" != 0 ] || ocupado "el agente del tablero no está en marcha"

# Hijos del agente que sean trabajo de verdad (claude, gh, scripts…). Los «git fetch/pull» con los que
# mira los repos cada minuto no cuentan: si no, nunca llegaría a contar varias comprobaciones seguidas.
for h in $(pgrep -P "$agente"); do
  c=$(ps -o comm= -p "$h" 2>/dev/null) || continue
  case "$c" in git|git-remote-ht*|ssh) ;; *) trabajando "el agente tiene procesos en marcha ($c)" ;; esac
done

[ -n "$(who)" ] && trabajando "hay sesiones abiertas: $(who | awk '{print $1"@"$2}' | xargs)"
ss -Htn state established '( sport = :22 )' | grep -q . && trabajando "hay conexiones SSH"

# El servicio registra un latido mientras comprueba una cabecera, también cuando espera a GitHub.
validando="$(dirname "$SIN_COLA")/validando"
if [ -f "$validando" ]; then
  latido=$(stat -c %Y "$validando" 2>/dev/null || echo 0)
  if [ "$latido" -ge "$arranque" ] && [ "$latido" -le "$ahora" ] && [ "$((ahora - latido))" -lt 180 ]; then
    trabajando "el Tablero está validando"
  fi
fi

# Claude lanzado a mano o dejado por una tarea, y sesiones de tmux: cuentan, pero no para siempre.
sueltos=""
pgrep -u "$USUARIO" -x claude >/dev/null && sueltos="Claude fuera del agente"
pgrep -u "$USUARIO" -x 'tmux: server' >/dev/null && sueltos="${sueltos:+$sueltos y }una sesión de tmux"
if [ -n "$sueltos" ]; then
  m=$(edad_min "$TRABAJO")
  [ "$m" -lt "$LIMITE_SUELTOS_MIN" ] && ocupado "hay $sueltos (se ignorará a los $LIMITE_SUELTOS_MIN min sin trabajo del agente; van $m)"
  echo "Ignoro $sueltos: $m min sin trabajo del agente ni sesiones"
fi

# ¿Ha confirmado el agente hace poco que no hay tareas en cola? (las versiones sin la marca no la escriben)
if [ -e "$SIN_COLA" ]; then
  m=$(( (ahora - $(stat -c %Y "$SIN_COLA")) / 60 ))
  if [ "$m" -ge "$SIN_COLA_MAX_MIN" ]; then
    sin=$(edad_min "$SIN_COLA")
    [ "$sin" -lt "$LIMITE_SIN_CONFIRMAR_MIN" ] && \
      ocupado "el agente no confirma que la cola esté vacía desde hace $sin min (¿no puede leer el tablero?)"
    echo "El agente lleva $sin min sin confirmar la cola vacía: apago igualmente"
  fi
fi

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
  if [ -n "$ts" ] && [ $((ahora - ts)) -lt $((SENAL_RECIENTE_MIN * 60)) ]; then
    ocupado "el tablero puso tareas en cola hace $(( (ahora - ts) / 60 )) min"
  fi
fi

# Espera de cuota: el agente deja en DESPERTAR_HASTA la hora (ISO) de la renovación más próxima.
alarma_cuota=0
if [ -s "$DESPERTAR_HASTA" ]; then
  hasta=$(date -d "$(head -n1 "$DESPERTAR_HASTA")" +%s 2>/dev/null || echo 0)
  if [ "$hasta" -gt "$ahora" ]; then
    objetivo=$((hasta - ANTELACION_MIN * 60))
    [ "$objetivo" -lt $((ahora + 120)) ] && ocupado "la renovación de la cuota es inminente ($(( (hasta - ahora) / 60 )) min)"
    actual=$(cat "$ALARMA_RTC" 2>/dev/null || echo 0)
    [ -n "$actual" ] || actual=0
    if [ "$actual" -gt "$ahora" ] && [ "$actual" -le $((objetivo + 60)) ]; then
      echo "Ya hay una alarma de la RTC a las $(date -d @"$actual" +%H:%M) (para $(date -d @"$objetivo" +%H:%M)): no la toco"
    elif rtcwake -m no -t "$objetivo" >/dev/null 2>&1; then
      echo "Alarma de la RTC a las $(date -d @"$objetivo" +%H:%M) por la espera de cuota"
    else
      ocupado "no he podido programar la alarma de la RTC para la espera de cuota"
    fi
    alarma_cuota=1
  fi
fi

echo 0 > "$ESTADO"
if [ "$alarma_cuota" = 0 ] && [ "${DESPERTAR_CADA_MIN:-0}" -gt 0 ]; then
  rtcwake -m no -s $((DESPERTAR_CADA_MIN * 60)) && echo "Me despertaré solo dentro de $DESPERTAR_CADA_MIN min"
fi
/opt/minipc/wol.sh
echo "Sin trabajo: $MODO"
case "$MODO" in
  suspend) systemctl suspend ;;
  *)       systemctl poweroff ;;
esac
