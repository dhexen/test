#!/usr/bin/env python3
"""Despierta el mini PC por Wake-on-LAN cuando hay tareas en cola para el agente y el mini PC está apagado.

Sustituye al despertar por RTC (DESPERTAR_CADA_MIN=0 en el mini PC): solo se enciende si hay trabajo.
Se lanza cada pocos minutos desde un temporizador de usuario (ver systemd/, en este mismo equipo).

Qué es «hay tareas»: en `.board/tasks.yaml` de la rama por defecto de GitHub, una tarea con
`agent: cola` (en cola para el PC) y `status` pendiente o en_curso. Es lo que escribe el tablero al
encolar una tarea para el PC; el agente cambia `agent` a `trabajando` al cogerla.

Uso:
  despertar-si-hay-tareas.py            comprueba y, si hace falta, envía el WoL
  despertar-si-hay-tareas.py --simular  solo dice qué haría (no envía nada)

Requiere que este equipo tenga el repo clonado y acceso a GitHub (git fetch).
Registro: ~/.local/state/minipc/despertar-si-hay-tareas.log
"""
import datetime
import os
import subprocess
import sys

import yaml

KIT = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(KIT)
RAMA = "origin/main"
ESTADOS_TRABAJO = {"pendiente", "en_curso"}
LOG = os.path.expanduser("~/.local/state/minipc/despertar-si-hay-tareas.log")


def log(msg):
    linea = f"{datetime.datetime.now():%F %T} {msg}"
    print(linea)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a") as f:
        f.write(linea + "\n")


def tablero_remoto():
    """Lee .board/tasks.yaml de la rama por defecto tras un fetch. Devuelve la lista de tareas."""
    subprocess.run(["git", "-C", REPO, "fetch", "-q", "origin", "main"], check=True, timeout=120)
    texto = subprocess.run(["git", "-C", REPO, "show", f"{RAMA}:.board/tasks.yaml"],
                           check=True, capture_output=True, text=True).stdout
    return (yaml.safe_load(texto) or {}).get("tasks") or []


def tareas_en_cola(tareas):
    return [t for t in tareas
            if t.get("agent") == "cola" and t.get("status") in ESTADOS_TRABAJO]


def mini_encendido():
    """True si el mini PC responde (buscar-minipc.sh devuelve su IP solo si está encendido)."""
    out = subprocess.run([os.path.join(KIT, "buscar-minipc.sh")], capture_output=True, text=True, timeout=300)
    return bool(out.stdout.strip())


def main():
    simular = "--simular" in sys.argv[1:]
    try:
        tareas = tablero_remoto()
    except (subprocess.SubprocessError, yaml.YAMLError) as e:
        log(f"No pude leer el tablero ({e}); no hago nada")
        return 1
    cola = tareas_en_cola(tareas)
    if not cola:
        log("Sin tareas en cola para el PC: no despierto el mini PC")
        return 0
    ids = ", ".join(str(t.get("id", "?")) for t in cola)
    if mini_encendido():
        log(f"Hay tareas en cola ({ids}) y el mini PC ya está encendido: nada que hacer")
        return 0
    if simular:
        log(f"[simular] Hay tareas en cola ({ids}) y el mini PC está apagado: enviaría el WoL")
        return 0
    log(f"Hay tareas en cola ({ids}) y el mini PC está apagado: envío el WoL")
    r = subprocess.run([sys.executable, os.path.join(KIT, "despertar.py")], capture_output=True, text=True)
    log(r.stdout.strip() or r.stderr.strip())
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
