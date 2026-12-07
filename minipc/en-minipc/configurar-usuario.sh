#!/bin/bash
# Se ejecuta EN el mini PC, como el usuario del agente (lo lanza provisionar.sh por SSH).
# Instala lo que usa el agente del tablero: mise (node, python, ruby), Claude Code y el propio agente.
# Idempotente: se puede repetir. No activa el servicio del agente (eso lo hace cambiar-agente.sh).
set -euo pipefail
export PATH="$HOME/.local/bin:$HOME/.local/share/mise/shims:$PATH"
paso() { echo; echo "== $*"; }

paso "mise (gestor de versiones de node, python y ruby, como en el portátil)"
command -v mise >/dev/null || curl -fsSL https://mise.run | sh
grep -q 'mise activate bash' ~/.bashrc 2>/dev/null || echo 'eval "$(~/.local/bin/mise activate bash)"' >> ~/.bashrc
mkdir -p ~/.config/mise
[ -f ~/.config/mise/config.toml ] || printf '[tools]\nnode = "lts"\npython = "latest"\nruby = "latest"\n\n[settings]\nidiomatic_version_file_enable_tools = ["ruby"]\n' > ~/.config/mise/config.toml
mise trust -q ~/.config/mise/config.toml 2>/dev/null || true
mise install -y node@lts python@latest
# Ruby puede tener que compilarse (varios minutos); si falla no bloquea el agente.
mise install -y ruby@latest || echo "AVISO: no se pudo instalar ruby con mise (no lo necesita el agente)"
mise use -g -y node@lts python@latest >/dev/null
mise reshim
# Rutas estables «lts» y «latest» como en el portátil (el servicio usa .../python/latest/bin/python3).
for t in node:lts python:latest; do
  n=${t%%:*}; a=${t##*:}
  [ -e "$HOME/.local/share/mise/installs/$n/$a" ] || ln -sfn "$(mise where "$n@$a")" "$HOME/.local/share/mise/installs/$n/$a"
done
node --version; python3 --version

paso "Claude Code (instalador nativo, en ~/.local/bin/claude)"
command -v claude >/dev/null || curl -fsSL https://claude.ai/install.sh | bash
claude --version

paso "Agente del tablero (~/tablero)"
if [ -d ~/tablero/.git ]; then git -C ~/tablero pull -q --ff-only; else git clone -q https://github.com/dhexen/tablero.git ~/tablero; fi

CFG=~/.config/tablero-agente; UNIT=~/.config/systemd/user
mkdir -p "$CFG" "$UNIT"; chmod 700 "$CFG"
for f in config.json secretos; do [ -f "$CFG/$f" ] && chmod 600 "$CFG/$f"; done
PY="$HOME/.local/share/mise/installs/python/latest/bin/python3"
cat > "$CFG/entorno" <<EOF
PATH=$HOME/.local/bin:$HOME/.local/share/mise/shims:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
HOME=$HOME
LANG=${LANG:-es_ES.UTF-8}
PYTHONUNBUFFERED=1
EOF
cat > "$UNIT/tablero-agente.service" <<EOF
[Unit]
Description=Agente del tablero (trabaja en las tareas que pasas a «en curso»)
After=network-online.target

[Service]
EnvironmentFile=$CFG/entorno
ExecStart=$PY $HOME/tablero/agente/agente.py
Restart=always
RestartSec=30

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload

paso "GitHub CLI con el token del agente"
if [ -f "$CFG/secretos" ] && grep -q '^GH_TOKEN=' "$CFG/secretos"; then
  if ! gh auth status >/dev/null 2>&1; then
    grep '^GH_TOKEN=' "$CFG/secretos" | cut -d= -f2- | gh auth login --with-token 2>&1 || true
  fi
  gh auth setup-git 2>/dev/null || true
  gh auth status 2>&1 | head -3 || true
fi

paso "Servicios de usuario sin sesión iniciada (linger)"
loginctl enable-linger "$USER" 2>/dev/null || true
echo "Linger: $(loginctl show-user "$USER" -p Linger --value 2>/dev/null)"

paso "Comprobación del agente (sin activarlo)"
# workdir: agente.py --comprobar lo necesita y solo lo crea al arrancar el servicio.
mkdir -p "$(python3 -c 'import json,os,sys; print(os.path.expanduser(json.load(open(sys.argv[1])).get("workdir","~/tablero-agente")))' "$CFG/config.json")"
# Copia temporal de la configuración sin ntfy_topic: que la comprobación no mande avisos al móvil.
TMPC="$(mktemp -d)"; chmod 700 "$TMPC"
python3 -c 'import json,sys; c=json.load(open(sys.argv[1])); c["ntfy_topic"]=""; json.dump(c,open(sys.argv[2],"w"))' "$CFG/config.json" "$TMPC/config.json"
[ -f "$CFG/secretos" ] && install -m 600 "$CFG/secretos" "$TMPC/secretos"
( set -a; . "$CFG/entorno"; set +a
  TABLERO_AGENTE_CONFIG="$TMPC/config.json" "$PY" ~/tablero/agente/agente.py --comprobar ) \
  || echo "AVISO: --comprobar ha indicado problemas (ver arriba)"
rm -rf "$TMPC"
echo
echo "Servicio instalado SIN activar. Estado: $(systemctl --user is-enabled tablero-agente 2>/dev/null || true)"
