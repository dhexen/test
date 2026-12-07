#!/usr/bin/env bash
# Vigila la instalación del mini PC y la termina sin nadie delante. Corre como servicio de usuario
# (minipc-vigilante.service) en el equipo que sirve el arranque por red:
#   1. Mientras el PXE está «armado», espera el aviso /instalado del instalador y entonces lo desarma
#      (para que el siguiente arranque por red pase al disco y no reinstale).
#   2. Cuando el mini PC responde por SSH, lanza provisionar.sh (reintenta cada 10 min si falla).
#   3. Al acabar para el servidor PXE, avisa por ntfy y se desactiva.
set -uo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
. "$KIT/config.env"
LOG="$PXE_DIR/vigilante.log"
log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }
avisar() {
  local cfg="$HOME/.config/tablero-agente" topic token
  topic="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("ntfy_topic",""))' "$cfg/config.json" 2>/dev/null)"
  [ -n "$topic" ] && [ -z "${MINIPC_SIN_AVISOS:-}" ] || return 0
  token="$(sed -n 's/^NTFY_TOKEN=//p' "$cfg/secretos" 2>/dev/null)"
  curl -fsS -m 15 ${token:+-H "Authorization: Bearer $token"} -H "Title: Mini PC" -d "$1" "https://ntfy.sh/$topic" >/dev/null || true
}
ultimo_intento=0
log "Vigilante en marcha (mini PC $MINIPC_MAC, estado $(cat "$PXE_DIR/estado" 2>/dev/null))"
while true; do
  estado="$(cat "$PXE_DIR/estado" 2>/dev/null || echo armado)"
  case "$estado" in
    armado)
      desde="$(cat "$PXE_DIR/armado-desde" 2>/dev/null || echo 0)"
      logs="$(docker logs --since "$desde" minipc-pxe-http 2>&1)"
      if grep -q 'GET /instalado' <<<"$logs"; then
        "$KIT/servidor-pxe.sh" desarmar >/dev/null
        log "El instalador ha terminado: PXE desarmado (el próximo arranque va al disco)"
        avisar "Ubuntu instalado en el mini PC. Reiniciando y configurando el agente…"
      elif grep -q 'GET /ubuntu.iso' <<<"$logs" && [ ! -e "$PXE_DIR/aviso-iso" ]; then
        touch "$PXE_DIR/aviso-iso"; log "El mini PC ha arrancado por red y está descargando el instalador"
        avisar "El mini PC ha arrancado por red: instalando Ubuntu (borra su disco)."
      fi ;;
    instalado)
      ahora=$(date +%s)
      if [ $((ahora - ultimo_intento)) -ge 600 ]; then
        host="$("$KIT/buscar-minipc.sh")"
        if [ -n "$host" ] && ssh -i "$MINIPC_SSH_KEY" -o BatchMode=yes -o ConnectTimeout=5 \
             -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$PXE_DIR/known_hosts" \
             "$MINIPC_USER@$host" true 2>/dev/null; then
          ultimo_intento=$ahora
          log "Mini PC accesible en $host: aprovisionando (registro en $PXE_DIR/provisionar.log)"
          if "$KIT/provisionar.sh" "$host" > "$PXE_DIR/provisionar.log" 2>&1; then
            echo aprovisionado > "$PXE_DIR/estado"
            MINIPC_DESDE_VIGILANTE=1 "$KIT/servidor-pxe.sh" parar >/dev/null
            log "Aprovisionado. Servidor PXE parado. Vigilante terminado."
            avisar "Mini PC listo ($host). Falta pasarle el agente: minipc/cambiar-agente.sh minipc"
            systemctl --user disable minipc-vigilante.service 2>/dev/null
            exit 0
          else
            log "El aprovisionamiento ha fallado (ver provisionar.log); reintento en 10 min"
          fi
        fi
      fi ;;
    *) log "Estado «$estado»: nada que vigilar"; systemctl --user disable minipc-vigilante.service 2>/dev/null; exit 0 ;;
  esac
  # Armado: mirar a menudo, para desarmar antes de que el mini PC reinicie y vuelva a arrancar por red.
  [ "$estado" = armado ] && sleep 3 || sleep 20
done
