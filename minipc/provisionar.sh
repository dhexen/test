#!/usr/bin/env bash
# Deja el mini PC (ya con Ubuntu) listo para hacer de agente del tablero. Se lanza desde el portátil.
# Copia configuración y secretos del agente, tus ajustes de Claude Code y git, la carpeta enlazada
# rpg-books, e instala mise/node/python/Claude Code/agente con en-minipc/configurar-usuario.sh.
# Uso: provisionar.sh [host]   (por defecto busca el mini PC por su MAC en la LAN)
#      MINIPC_SSH_PORT=2222 provisionar.sh 127.0.0.1   (p. ej. contra la máquina virtual de prueba)
set -euo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
. "$KIT/config.env"
HOST="${1:-$("$KIT/buscar-minipc.sh")}"
[ -n "$HOST" ] || { echo "No encuentro el mini PC ($MINIPC_MAC) en la red."; exit 1; }
PORT="${MINIPC_SSH_PORT:-22}"
SSHO=(-i "$MINIPC_SSH_KEY" -p "$PORT" -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$PXE_DIR/known_hosts"
      -o ConnectTimeout=10 -o BatchMode=yes)
R="$MINIPC_USER@$HOST"
rsh() { ssh "${SSHO[@]}" "$R" "$@"; }
rsy() { rsync -a -e "ssh ${SSHO[*]}" "$@"; }
echo "== Mini PC: $R (puerto $PORT)"
rsh 'cloud-init status --wait >/dev/null 2>&1 || true; hostname; lsb_release -ds; free -h | sed -n 2p; df -h / | tail -1'

echo "== Configuración y secretos del agente"
CFG="$HOME/.config/tablero-agente"
rsh 'mkdir -p ~/.config/tablero-agente && chmod 700 ~/.config/tablero-agente'
# Mismo config.json, pero sin abrir VS Code (el mini PC no tiene escritorio).
python3 -c 'import json,sys; c=json.load(open(sys.argv[1])); c["open_vscode"]=False; print(json.dumps(c, indent=2, ensure_ascii=False))' \
  "$CFG/config.json" | rsh 'umask 077; cat > ~/.config/tablero-agente/config.json'
rsh 'umask 077; cat > ~/.config/tablero-agente/secretos' < "$CFG/secretos"
[ -f "$CFG/repos-descubiertos.json" ] && rsy "$CFG/repos-descubiertos.json" "$R:.config/tablero-agente/"

echo "== git y ajustes de Claude Code (sin tu sesión interactiva: el agente usa CLAUDE_CODE_OAUTH_TOKEN)"
[ -f ~/.gitconfig ] && rsy ~/.gitconfig "$R:"
rsh 'mkdir -p ~/.claude/projects'
for f in settings.json CLAUDE.md skills; do [ -e "$HOME/.claude/$f" ] && rsy "$HOME/.claude/$f" "$R:.claude/"; done
# Memorias de Claude por proyecto (mismas rutas en los dos equipos: mismo usuario y carpetas).
( cd ~/.claude/projects && for m in */memory; do [ -d "$m" ] && rsy --relative -- "./$m" "$R:.claude/projects/" </dev/null; done ) || true

echo "== Carpetas locales enlazadas por algún repo (\"links\" de config.json)"
python3 -c 'import json,sys,os; [print(os.path.expanduser(v)) for v in json.load(open(sys.argv[1])).get("links",{}).values()]' "$CFG/config.json" |
while read -r src; do
  [ -d "$src" ] || continue
  rel="${src#$HOME/}"
  rsh "mkdir -p \"\$HOME/$(dirname "$rel")\"" </dev/null
  echo "  $src ($(du -sh "$src" | cut -f1))"
  # Sin --delete: no borra lo que el agente haya creado allí.
  rsy "$src/" "$R:$rel/" </dev/null
done

echo "== Instalación de herramientas en el mini PC"
rsy "$KIT/en-minipc/configurar-usuario.sh" "$R:/tmp/"
rsh 'bash /tmp/configurar-usuario.sh' 2>&1

echo
echo "Mini PC aprovisionado. Para que pase a ser el agente: $KIT/cambiar-agente.sh minipc"
