#!/usr/bin/env python3
"""Despierta el mini PC por Wake-on-LAN cuando hay tareas en cola para el agente y el mini PC está apagado.

Sustituye al despertar por RTC (DESPERTAR_CADA_MIN=0 en el mini PC): solo se enciende si hay trabajo.
Se lanza cada pocos minutos desde un temporizador de usuario (ver systemd/, en este mismo equipo).

Qué es «hay tareas»: en `.board/tasks.yaml` de la rama por defecto de GitHub, una tarea con
`agent: cola` (en cola para el PC) y `status` pendiente o en_curso. Es lo que escribe el tablero al
encolar una tarea para el PC; el agente cambia `agent` a `trabajando` al cogerla.

Uso:
  despertar-si-hay-tareas.py [--repo RUTA] [--simular]
    (sin --simular comprueba y, si hace falta, envía el WoL; con --simular solo dice qué haría)

Solo despierta el mini PC si el agente del tablero NO está activado en este equipo (si lo está, lo atiende el
portátil y el mini PC se quedaría encendido sin hacer nada).

Requiere que este equipo tenga el repo clonado y acceso a GitHub (git fetch).
Registro: ~/.local/state/minipc/despertar-si-hay-tareas.log
"""
import datetime
import os
import subprocess
import sys

import yaml

KIT = os.path.dirname(os.path.abspath(__file__))
# Repo con .board/tasks.yaml: --repo RUTA, o por defecto el repo que contiene esta carpeta minipc/.
# Ojo: si se instala como copia fuera del repo (instalar-despertar-tareas.sh), hay que pasar --repo.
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


def agente_en_portatil():
    """True si el agente del tablero está activado en ESTE equipo (cambiar-agente.sh portatil).
    Entonces el mini PC no debe despertarse: si no, quedaría encendido sin hacer nada (el agente no está
    en marcha allí, así que el apagado automático nunca lo apagaría)."""
    r = subprocess.run(["systemctl", "--user", "is-enabled", "tablero-agente"], capture_output=True, text=True)
    return r.stdout.strip() == "enabled"


def mini_encendido():
    """True si el mini PC responde (buscar-minipc.sh devuelve su IP solo si está encendido)."""
    out = subprocess.run([os.path.join(KIT, "buscar-minipc.sh")], capture_output=True, text=True, timeout=300)
    return bool(out.stdout.strip())


def main():
    global REPO
    argv = sys.argv[1:]
    simular = "--simular" in argv
    if "--repo" in argv:
        REPO = argv[argv.index("--repo") + 1]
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
    if agente_en_portatil():
        log(f"Hay tareas en cola ({ids}) pero el agente es el del portátil: no despierto el mini PC")
        return 0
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
