#!/usr/bin/env bash
# Atajo: ./monitor-red.sh [duración]   (por defecto 1h). Ej.: ./monitor-red.sh 6h
# Datos e informe en ./captura-red/<fecha>/informe.md. Mejor con sudo para leer el log del kernel y ethtool -S.
DIR="$(cd "$(dirname "$0")" && pwd)"
exec python3 -I "$DIR/monitor-red.py" capturar -d "${1:-1h}" "${@:2}"
