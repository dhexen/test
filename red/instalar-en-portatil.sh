#!/usr/bin/env bash
# Instala (o actualiza) el vigilante de red como servicio de usuario de systemd en el portátil, por SSH.
# No necesita sudo: el usuario tiene «linger», así que el servicio sigue sin sesión iniciada.
#
#   red/instalar-en-portatil.sh [host]            instala/actualiza y arranca (host por defecto: portatil)
#   red/instalar-en-portatil.sh [host] --estado   estado del servicio y últimas líneas del log
#   red/instalar-en-portatil.sh [host] --desinstalar
#
# El aviso al móvil usa el mismo tema de ntfy que el agente del tablero (~/.config/tablero-agente en esta
# máquina); para publicar en el tablero usa el token de `gh` del portátil. Ambos quedan solo en el portátil,
# en ~/.config/vigilante-red/config.json (permisos 600), nunca en el repo.
set -euo pipefail

HOST=portatil
ACCION=instalar
for a in "$@"; do
  case "$a" in
    --estado) ACCION=estado ;;
    --desinstalar) ACCION=desinstalar ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) HOST="$a" ;;
  esac
done
AQUI="$(cd "$(dirname "$0")" && pwd)"
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=10 "$HOST")

case "$ACCION" in
  estado)
    "${SSH[@]}" 'systemctl --user --no-pager status vigilante-red | head -12; echo; journalctl --user -u vigilante-red --no-pager -n 25 -o cat'
    exit 0 ;;
  desinstalar)
    "${SSH[@]}" 'systemctl --user disable --now vigilante-red 2>/dev/null; rm -f ~/.config/systemd/user/vigilante-red.service; systemctl --user daemon-reload; echo "Servicio quitado. Los datos siguen en ~/.local/state/vigilante-red"'
    exit 0 ;;
esac

# Configuración para el portátil: tema/token de ntfy de esta máquina (si hay); el token de GitHub lo añade el portátil.
CONFIG_JSON=$(python3 - <<'EOF'
import json, os, pathlib
d = pathlib.Path.home() / ".config/tablero-agente"
cfg = {}
try:
    c = json.loads((d / "config.json").read_text())
    for k in ("ntfy_topic", "ntfy_token", "ntfy_server"):
        if c.get(k):
            cfg[k] = c[k]
except (OSError, ValueError):
    pass
try:
    for line in (d / "secretos").read_text().splitlines():
        if line.startswith("NTFY_TOKEN=") and line.split("=", 1)[1].strip():
            cfg["ntfy_token"] = line.split("=", 1)[1].strip()
except OSError:
    pass
print(json.dumps(cfg))
EOF
)
[[ "$CONFIG_JSON" == *ntfy_topic* ]] || echo "Aviso: no hay tema de ntfy en ~/.config/tablero-agente: el vigilante solo publicará en el tablero."

echo "== Copiando el vigilante a $HOST"
"${SSH[@]}" 'mkdir -p ~/.local/share/vigilante-red ~/.config/vigilante-red ~/.config/systemd/user && chmod 700 ~/.config/vigilante-red'
scp -q -o BatchMode=yes "$AQUI/vigilante-red.py" "$HOST:.local/share/vigilante-red/vigilante-red.py"

echo "== Configurando en $HOST"
# la configuración va por stdin, no por la línea de órdenes (no se ve en `ps`)
REMOTO=$(cat <<'REMOTO'
set -euo pipefail
BASE=~/.local/share/vigilante-red
cfg_in=$(cat)
token=$(gh auth token 2>/dev/null || true)
[ -n "$token" ] || echo "Aviso: «gh auth token» no da token; el push usará la configuración de git normal (puede fallar sin sesión)."
umask 077
CFG_IN="$cfg_in" GH_T="$token" /usr/bin/python3 - <<'EOF'
import json, os, pathlib
p = pathlib.Path.home() / ".config/vigilante-red/config.json"
try:   # se mezcla con lo que ya hubiera: reinstalar desde otra máquina no borra el tema de ntfy
    cfg = json.loads(p.read_text())
except (OSError, ValueError):
    cfg = {}
cfg.update(json.loads(os.environ["CFG_IN"] or "{}"))
if os.environ["GH_T"]:
    cfg["gh_token"] = os.environ["GH_T"]
p.write_text(json.dumps(cfg, indent=1))
p.chmod(0o600)
EOF
umask 022
if [ ! -d "$BASE/repo/.git" ]; then
  git clone -q https://github.com/dhexen/test.git "$BASE/repo"
fi
git -C "$BASE/repo" fetch -q origin main && git -C "$BASE/repo" checkout -q -f -B main origin/main
git -C "$BASE/repo" config user.name "$(git config --global user.name || echo dhexen)"
git -C "$BASE/repo" config user.email "$(git config --global user.email || echo dhexen@users.noreply.github.com)"
# ¿puede hacer push a main con ese token, sin sesión gráfica?
if [ -n "$token" ]; then
  if VIGILANTE_GH_TOKEN="$token" GIT_TERMINAL_PROMPT=0 git -C "$BASE/repo" -c credential.helper= \
       -c 'credential.helper=!f() { echo username=x-access-token; echo "password=$VIGILANTE_GH_TOKEN"; }; f' \
       push --dry-run -q origin HEAD:main 2>/dev/null; then
    echo "Push a main: OK"
  else
    echo "Aviso: el push de prueba a main ha fallado; el vigilante seguirá avisando por ntfy."
  fi
fi
cat > ~/.config/systemd/user/vigilante-red.service <<'UNIT'
[Unit]
Description=Vigilante de red 24/7 durante una semana (T-005 de dhexen/test)

[Service]
# systemd-inhibit evita que el portátil se suspenda (también al cerrar la tapa) mientras vigila
ExecStart=/usr/bin/systemd-inhibit --what=sleep:idle:handle-lid-switch --who=vigilante-red --why="Vigila la red 24/7 (T-005)" --mode=block /usr/bin/python3 -u %h/.local/share/vigilante-red/vigilante-red.py
Restart=on-failure
RestartSec=30
Nice=5

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable -q vigilante-red
systemctl --user restart vigilante-red
sleep 3
systemctl --user --no-pager status vigilante-red | head -8
echo
journalctl --user -u vigilante-red --no-pager -n 10 -o cat
REMOTO
)
printf '%s' "$CONFIG_JSON" | "${SSH[@]}" "bash -c $(printf %q "$REMOTO")"
echo "== Listo. Estado: $0 $HOST --estado"
