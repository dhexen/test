#!/usr/bin/env python3
"""Vigilante de red 24/7 para el portátil Linux (una semana por defecto). Solo biblioteca estándar.

  vigilante-red.py [--mac …] [--duracion 7d] [--datos carpeta] [--tablero repo] [--ntfy tema] [--webhook url]
  vigilante-red.py informe <carpeta de datos>

Cada segundo hace ping a la puerta de enlace y a 1.1.1.1 / 8.8.8.8, y vigila el enlace de la tarjeta, sus
contadores de errores, el DNS y el log del kernel. Cuando detecta algo, lo apunta en incidencias.jsonl y:
  - lo avisa por ntfy/webhook si se configuró (opcional),
  - actualiza el campo `notes` de la tarea en .board/tasks.yaml del repo (--tablero) con commit y push.
Al acabar la semana escribe informe-semana.md.
"""
import argparse, collections, csv, importlib.util, json, os, re, signal, socket, statistics, subprocess, sys
import threading, time, urllib.request
from datetime import datetime

AQUI = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("monitor_red", os.path.join(AQUI, "monitor-red.py"))
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)

EXTERNOS = ["1.1.1.1", "8.8.8.8"]
DNS_NOMBRES = ["google.com", "cloudflare.com", "wikipedia.org"]
SEV = {"alta": 0, "media": 1, "baja": 2}
CONT_ERR = ["rx_errors", "tx_errors", "rx_crc_errors", "rx_frame_errors", "rx_fifo_errors", "rx_missed_errors",
            "tx_carrier_errors", "collisions", "rx_length_errors"]
ETH_ERR = re.compile(r"(err|crc|collis|timeout|reset|jabber|align)", re.I)
KERNEL_PAT = re.compile(r"Link is Down|NIC Link is|Reset adapter|Tx Unit Hang|tx timeout|Detected Hardware Unit Hang|watchdog", re.I)


def fecha_corta(ts):
    return datetime.fromtimestamp(ts).strftime("%d/%m %H:%M")


def dur_txt(s):
    s = int(round(s))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60} s"
    return f"{s // 3600} h {s % 3600 // 60} min"


# ------------------------------------------------------------------ tablero (.board/tasks.yaml)
def actualizar_tarea(path, tarea, notas, hoy):
    """Pone `notes` y `updated` de la tarea y `updated` de la cabecera, editando el texto (sin tocar el resto)."""
    with open(path, encoding="utf-8") as f:
        L = f.read().split("\n")
    for i, l in enumerate(L):
        if re.match(r"updated:", l):
            L[i] = f"updated: {hoy}"
            break
    ini = next((i for i, l in enumerate(L) if re.fullmatch(rf"  - id: [\"']?{re.escape(tarea)}[\"']?\s*(#.*)?", l)), None)
    if ini is None:
        raise ValueError(f"No encuentro la tarea {tarea} en {path}")
    fin = next((i for i in range(ini + 1, len(L)) if L[i].startswith("  - id:")), len(L))
    while fin > ini + 1 and L[fin - 1].strip() == "":
        fin -= 1
    linea = "    notes: " + json.dumps(notas, ensure_ascii=False)
    n = next((i for i in range(ini, fin) if L[i].startswith("    notes:")), None)
    if n is not None:
        e = n + 1  # un escalar multilínea ocupa también las líneas siguientes con más sangría
        while e < fin and (L[e].startswith("     ") or L[e].strip() == ""):
            e += 1
        L[n:e] = [linea]
        fin -= (e - n - 1)
    else:
        u = next((i for i in range(ini, fin) if L[i].startswith("    updated:")), fin)
        L.insert(u, linea)
        fin += 1
    u = next((i for i in range(ini, fin) if L[i].startswith("    updated:")), None)
    if u is not None:
        L[u] = f"    updated: {hoy}"
    else:
        L.insert(fin, f"    updated: {hoy}")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    os.replace(tmp, path)


def git(repo, *args):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=120, env=env)


def publicar_tablero(repo, tarea, notas, mensaje, log=print):
    """pull --rebase, actualiza la tarea, commit solo de tasks.yaml y push. Devuelve True si quedó publicado."""
    rama = git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if rama not in ("main", "master"):
        log(f"Tablero: {repo} está en la rama «{rama}», no en la principal; no publico (el tablero lee la principal).")
        return False
    tiene_remoto = bool(git(repo, "remote").stdout.strip())
    if git(repo, "status", "--porcelain", "--", ".board/tasks.yaml").stdout.strip():
        log("Tablero: .board/tasks.yaml tiene cambios sin guardar en el clon; no lo toco (usa un clon exclusivo para el vigilante).")
        return False
    for intento in (1, 2):
        if tiene_remoto:
            r = git(repo, "pull", "--rebase", "--autostash", "-q")
            if r.returncode:
                git(repo, "rebase", "--abort")
                log(f"Tablero: git pull falló: {r.stderr.strip()[:200]}")
                return False
        ruta = os.path.join(repo, ".board", "tasks.yaml")
        try:
            actualizar_tarea(ruta, tarea, notas, time.strftime("%Y-%m-%d"))
        except Exception as e:
            log(f"Tablero: no pude actualizar tasks.yaml: {e}")
            git(repo, "checkout", "--", ".board/tasks.yaml")  # estaba limpio (comprobado arriba)
            return False
        git(repo, "add", ".board/tasks.yaml")
        r = git(repo, "commit", "-q", "-m", mensaje, "--", ".board/tasks.yaml")
        if r.returncode:
            log(f"Tablero: git commit falló/sin cambios: {(r.stdout + r.stderr).strip()[:200]}")
            return False
        if not tiene_remoto:
            return True
        r = git(repo, "push", "-q", "origin", f"HEAD:{rama}")
        if r.returncode == 0:
            return True
        log(f"Tablero: git push falló (intento {intento}): {r.stderr.strip()[:200]}")
        git(repo, "reset", "-q", "--keep", "HEAD~1")  # deshace solo mi commit (solo toca tasks.yaml) y reintenta
    return False


# ------------------------------------------------------------------ incidencias
class Incidencias:
    def __init__(self, carpeta, avisar=None):
        self.carpeta = carpeta
        self.abiertas = {}
        self.todas = []
        self.lock = threading.RLock()
        self.avisar = avisar or (lambda *a, **k: None)
        self.f = open(os.path.join(carpeta, "incidencias.jsonl"), "a", buffering=1)
        self.n = 0
        with open(os.path.join(carpeta, "incidencias.jsonl")) as f:  # continúa la numeración tras un reinicio
            for l in f:
                try:
                    self.n = max(self.n, json.loads(l)["id"])
                except Exception:
                    pass
        self.nuevas = 0

    def _escribir(self, ev, inc):
        self.f.write(json.dumps({"evento": ev, **inc}, ensure_ascii=False) + "\n")

    def abrir(self, clave, tipo, sev, detalle, ts=None):
        with self.lock:
            if clave in self.abiertas:
                inc = self.abiertas[clave]
                inc["detalle"] = detalle
                if SEV[sev] < SEV[inc["severidad"]]:  # el corte se alarga: sube de gravedad y avisa
                    inc["severidad"] = sev
                    self._escribir("escalada", inc)
                    if sev == "alta":
                        self.avisar(f"[{sev.upper()}] {inc['tipo']}", detalle, "high")
                return inc, False
            self.n += 1
            inc = dict(id=self.n, tipo=tipo, severidad=sev, inicio=ts or time.time(), fin=None, detalle=detalle)
            self.abiertas[clave] = inc
            self.todas.append(inc)
            self.nuevas += 1
            self._escribir("abierta", inc)
            if sev == "alta":
                self.avisar(f"[{sev.upper()}] {tipo}", detalle, "high")
            return inc, True

    def cerrar(self, clave, ts=None):
        with self.lock:
            inc = self.abiertas.pop(clave, None)
            if not inc:
                return None
            inc["fin"] = ts or time.time()
            self._escribir("cerrada", inc)
            d = inc["fin"] - inc["inicio"]
            if inc["severidad"] != "baja" and d >= 3:
                self.avisar(f"{inc['tipo']} terminó", f"{inc['detalle']} · duró {dur_txt(d)}", "default")
            return inc

    def puntual(self, tipo, sev, detalle, ts=None):
        with self.lock:
            clave = f"{tipo}#{self.n + 1}"
            self.abrir(clave, tipo, sev, detalle, ts)
            self.cerrar(clave, ts)

    def cerrar_todas(self, ts=None):
        for c in list(self.abiertas):
            self.cerrar(c, ts)


# ------------------------------------------------------------------ detector (sin hilos: se alimenta con muestras)
class Detector:
    """Recibe muestras de ping y las evalúa cada segundo. Separado de la E/S para poder probarlo."""

    def __init__(self, inc, hay_gw=True, externos=EXTERNOS):
        self.inc = inc
        self.hay_gw = hay_gw
        self.dest = ["puerta_enlace"] * hay_gw + list(externos)
        self.externos = list(externos)
        self.st = {d: dict(perd=0, ok=0, rtts=collections.deque(maxlen=600), rec=collections.deque(maxlen=5),
                           env=0, perdidos=0, lt=collections.deque(maxlen=50)) for d in self.dest}
        self.ignorar_hasta = 0.0
        self.micro_ult = {}
        self.alerta_traza = None  # callback(ip, id)

    def muestra(self, dest, ts, rtt):
        s = self.st[dest]
        if ts < self.ignorar_hasta:
            return
        s["env"] += 1
        if rtt is None:
            if s["perd"] == 0:
                s["lt"].append(ts)  # solo el inicio de cada racha: un corte largo cuenta como uno
            s["perd"] += 1
            s["ok"] = 0
            s["perdidos"] += 1
        else:
            s["ok"] += 1
            s["perd"] = 0
            s["rtts"].append(rtt)
            s["rec"].append(rtt)
            return
        s["rec"].append(None)

    def suspension(self, t0, t1):
        self.inc.cerrar_todas(t0)
        self.inc.puntual("equipo_suspendido", "baja", f"El equipo estuvo parado/suspendido {dur_txt(t1 - t0)} (no es un fallo de red)", t0)
        self.ignorar_hasta = t1 + 8
        for s in self.st.values():
            s["perd"] = s["ok"] = 0
            s["rec"].clear()

    def evaluar(self, ahora):
        I, st = self.inc, self.st
        gw = st.get("puerta_enlace")
        gw_mal = bool(gw) and gw["perd"] >= 2
        if gw:
            if gw_mal:
                _, nueva = I.abrir("perdida_local", "perdida_local", "alta" if gw["perd"] >= 10 else "media",
                                   f"Se pierde el ping al router (puerta de enlace): {gw['perd']} seguidos", ahora - gw["perd"])
                if nueva and self.alerta_traza:
                    self.alerta_traza("gw", I.n)
            elif gw["ok"] >= 5:
                I.cerrar("perdida_local", ahora)
        for d, s in st.items():  # microcortes de 1 s que nunca llegan a 2 seguidos: se agrupan
            recientes = [t for t in s["lt"] if ahora - t <= 600]
            if len(recientes) >= (3 if d == "puerta_enlace" else 5) and ahora - self.micro_ult.get(d, 0) > 1800:
                self.micro_ult[d] = ahora
                I.puntual("microcortes", "media", f"{len(recientes)} rachas de pérdida en 10 min hacia {d} (microcortes repetidos)", ahora)
        ext = [st[e] for e in self.externos]
        todos_perdidos = bool(ext) and all(e["perd"] >= 3 for e in ext)
        if todos_perdidos and not gw_mal:
            n = min(e["perd"] for e in ext)
            _, nueva = I.abrir("perdida_externa", "perdida_externa", "alta" if n >= 10 else "media",
                               f"Router responde pero no hay salida a internet (1.1.1.1 y 8.8.8.8 perdidos, {n} seguidos): ISP, línea o router",
                               ahora - n)
            if nueva and self.alerta_traza:
                self.alerta_traza(self.externos[0], I.n)
        elif all(e["ok"] >= 5 for e in ext) or gw_mal:
            if not todos_perdidos:
                I.cerrar("perdida_externa", ahora)
        for e in self.externos:  # un solo destino caído mientras el otro va bien: ruta a ese destino
            s = st[e]
            otros = [st[o] for o in self.externos if o != e]
            clave = f"destino_{e}"
            if s["perd"] >= 10 and otros and any(o["ok"] >= 3 for o in otros):
                I.abrir(clave, "destino_inalcanzable", "baja", f"{e} no responde desde hace {s['perd']} s mientras el otro destino sí", ahora - s["perd"])
            elif s["ok"] >= 5:
                I.cerrar(clave, ahora)
        for d in self.dest:  # latencia alta sostenida frente a su línea base
            s = st[d]
            if len(s["rtts"]) < 120 or len(s["rec"]) < 5:
                continue
            base = statistics.median(list(s["rtts"])[:-5]) or 0.3
            umbral = max(80, 6 * base)
            altos = sum(1 for r in s["rec"] if r is not None and r > umbral)
            clave = f"latencia_{d}"
            if altos >= 3:
                I.abrir(clave, "latencia_alta", "baja", f"Latencia alta a {d}: {max(r for r in s['rec'] if r is not None):.0f} ms (normal ≈ {base:.1f} ms)", ahora)
            elif all(r is not None and r < max(40, 3 * base) for r in s["rec"]):
                I.cerrar(clave, ahora)


# ------------------------------------------------------------------ vigilante (E/S)
class Vigilante:
    def __init__(self, a):
        self.a = a
        self.parar = threading.Event()
        self.lock = threading.Lock()
        self.lock_avisos = threading.Lock()  # aparte: avisar() se llama con self.lock cogido (desde evaluar)
        self.cola_avisos = []
        self.procs = []
        self.ult_traza = 0.0
        self.minuto = {}
        self.fmin = self.fperd = None
        self.t_ini = a.t_ini
        self.t_fin = a.t_fin

    def log(self, msg):
        print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)

    # --- avisos externos (opcionales)
    def avisar(self, titulo, texto, prioridad="default"):
        self.log(f"AVISO {titulo}: {texto}")
        with self.lock_avisos:
            self.cola_avisos.append((titulo, texto, prioridad))

    def hilo_avisos(self):
        while not self.parar.wait(30):
            self.enviar_avisos()

    def enviar_avisos(self):
        if not self.cola_avisos:
            return
        with self.lock_avisos:
            msgs, self.cola_avisos = self.cola_avisos, []
        titulo = msgs[0][0] if len(msgs) == 1 else f"{len(msgs)} avisos de red"
        texto = "\n".join(f"{t}: {x}" for t, x, _ in msgs)[:1500]
        prio = "high" if any(p == "high" for _, _, p in msgs) else "default"
        try:
            if self.a.ntfy:
                req = urllib.request.Request(f"https://ntfy.sh/{self.a.ntfy}", data=texto.encode(),
                                             headers={"Title": titulo.encode("ascii", "replace").decode(), "Priority": prio})
                urllib.request.urlopen(req, timeout=10).read()
            if self.a.webhook:
                req = urllib.request.Request(self.a.webhook, data=json.dumps({"titulo": titulo, "texto": texto}).encode(),
                                             headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=10).read()
        except Exception as e:
            self.log(f"No pude enviar el aviso: {e}")

    # --- ping continuo
    def hilo_ping(self, nombre, ip):
        cmd = ["ping", "-n", "-D", "-O", "-i", "1", "-W", "1", "-I", self.a.iface, ip]
        while not self.parar.is_set():
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
            self.procs.append(p)
            for l in p.stdout:
                m = re.match(r"\[(\d+\.\d+)\] .*icmp_seq=\d+ .*time=([\d.]+) ms", l)
                if m:
                    self.registrar(nombre, ip, float(m.group(1)), float(m.group(2)))
                    continue
                m = re.match(r"\[(\d+\.\d+)\] no answer yet", l)
                if m:
                    self.registrar(nombre, ip, float(m.group(1)), None)
                elif "unreachable" in l.lower() or "sendmsg" in l or "failure" in l.lower():
                    self.registrar(nombre, ip, time.time(), None)
            p.stdout.close()
            p.wait()
            if p in self.procs:
                self.procs.remove(p)
            if not self.parar.wait(1):  # ping murió (p.ej. interfaz caída): cada reintento cuenta como pérdida
                self.registrar(nombre, ip, time.time(), None)

    def registrar(self, nombre, ip, ts, rtt):
        with self.lock:
            self.det.muestra(nombre, ts, rtt)
            if ts < self.det.ignorar_hasta:
                return
            m = int(ts // 60) * 60
            b = self.minuto.setdefault((m, nombre), [])
            b.append(rtt)
            if rtt is None:
                self.fperd.writerow([f"{ts:.3f}", nombre, ip])

    def volcar_minutos(self, hasta):
        with self.lock:
            for (m, nombre), v in sorted(self.minuto.items()):
                if m >= hasta:
                    continue
                ok = [x for x in v if x is not None]
                self.wmin.writerow([datetime.fromtimestamp(m).strftime("%Y-%m-%d %H:%M"), nombre, len(v), len(v) - len(ok),
                                    f"{min(ok):.2f}" if ok else "", f"{statistics.mean(ok):.2f}" if ok else "",
                                    f"{max(ok):.2f}" if ok else ""])
            self.minuto = {k: v for k, v in self.minuto.items() if k[0] >= hasta}
            self.fmin.flush()

    # --- trazas durante un corte
    def traza(self, ip, iid):
        if time.time() - self.ult_traza < 60:
            return
        self.ult_traza = time.time()
        destino = self.a.gw if ip == "gw" else ip
        if not destino:
            return

        def run():
            for cmd in (["mtr", "-n", "-r", "-w", "-c", "5", destino], ["traceroute", "-n", "-w", "1", "-m", "10", destino]):
                try:
                    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
                except Exception:
                    continue
                with open(os.path.join(self.a.datos, "trazas.txt"), "a") as f:
                    f.write(f"=== incidencia #{iid} {datetime.now():%Y-%m-%d %H:%M:%S} {' '.join(cmd)}\n{out}\n")
                return
        threading.Thread(target=run, daemon=True).start()

    # --- enlace y contadores
    def contadores(self):
        base = f"/sys/class/net/{self.a.iface}/statistics/"
        out = {c: int(M.leer(base + c, "0") or 0) for c in CONT_ERR}
        try:
            r = subprocess.run(["ethtool", "-S", self.a.iface], capture_output=True, text=True, timeout=5).stdout
            for l in r.splitlines():
                m = re.match(r"\s*(\S+):\s*(\d+)\s*$", l)
                if m and ETH_ERR.search(m.group(1)) and m.group(1) not in out:
                    out[m.group(1)] = int(m.group(2))
        except Exception:
            pass
        return out

    def hilo_enlace(self):
        base = f"/sys/class/net/{self.a.iface}"
        prev = None
        prev_cont, t_cont = self.contadores(), time.time()
        prev_cc = int(M.leer(f"{base}/carrier_changes", "0") or 0)
        while not self.parar.wait(1):
            ahora = time.time()
            est = (M.leer(f"{base}/carrier"), M.leer(f"{base}/speed"), M.leer(f"{base}/duplex"))
            cc = int(M.leer(f"{base}/carrier_changes", "0") or 0)
            if est[0] == "":  # la interfaz ha desaparecido (USB/driver)
                self.inc.abrir("enlace_caido", "enlace_caido", "alta", f"La interfaz {self.a.iface} no existe/no responde", ahora)
                continue
            if est[0] == "0":
                self.inc.abrir("enlace_caido", "enlace_caido", "alta", "Sin cable/enlace en la tarjeta (carrier=0): cable, puerto o switch", ahora)
            else:
                self.inc.cerrar("enlace_caido", ahora)
            if prev and est[0] == "1" and prev[0] == "1" and (est[1], est[2]) != (prev[1], prev[2]):
                self.inc.puntual("enlace_renegociado", "alta", f"El enlace cambió de {prev[1]} Mb/s {prev[2]} a {est[1]} Mb/s {est[2]}", ahora)
            if cc - prev_cc >= 2 and not (prev and prev[0] != est[0]):
                self.inc.puntual("enlace_flap", "alta", f"El enlace se cortó y volvió {cc - prev_cc} cambios de carrier en menos de 1 s (micro corte del cable)", ahora)
            prev_cc, prev = cc, est
            if ahora - t_cont >= 30:
                cont = self.contadores()
                delta = {k: v - prev_cont.get(k, v) for k, v in cont.items() if v > prev_cont.get(k, v)}
                if delta:
                    self.sin_errores = 0
                    self.inc.abrir("errores_tarjeta", "errores_tarjeta", "media", "Errores nuevos en la tarjeta: " + ", ".join(f"{k} +{v}" for k, v in delta.items()), ahora)
                else:
                    self.sin_errores = getattr(self, "sin_errores", 0) + 1
                    if self.sin_errores >= 2:
                        self.inc.cerrar("errores_tarjeta", ahora)
                prev_cont, t_cont = cont, ahora

    # --- DNS
    def hilo_dns(self):
        srv = []
        for l in M.leer("/etc/resolv.conf").splitlines():
            if l.startswith("nameserver") and ":" not in l.split()[1]:
                srv.append(("sistema", l.split()[1]))
                break
        if self.a.gw:
            srv.append(("router", self.a.gw))
        srv.append(("1.1.1.1", "1.1.1.1"))
        fallos = collections.Counter()
        i = 0
        while not self.parar.wait(10):
            nombre = DNS_NOMBRES[i % len(DNS_NOMBRES)]
            i += 1
            for et, ip in srv:
                est, ms = M.Captura.consulta_dns(ip, nombre)
                clave = f"dns_{et}"
                if est == "ok":
                    fallos[et] = 0
                    if "dns_" + et in self.inc.abiertas:
                        self.inc.cerrar(clave)
                else:
                    fallos[et] += 1
                    gw_mal = self.det.st.get("puerta_enlace", {}).get("perd", 0) >= 2
                    corte = gw_mal or "perdida_externa" in self.inc.abiertas or "enlace_caido" in self.inc.abiertas
                    if fallos[et] >= 2 and not corte and time.time() >= self.det.ignorar_hasta:
                        self.inc.abrir(clave, "dns_fallo", "media", f"El DNS {et} ({ip}) no responde ({est}) desde hace {fallos[et]} consultas")

    # --- log del kernel
    def hilo_kernel(self):
        try:
            p = subprocess.Popen(["journalctl", "-k", "-f", "-n", "0", "-o", "short-iso"], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, text=True)
        except OSError:
            return
        self.procs.append(p)
        for l in p.stdout:
            if self.a.iface in l and KERNEL_PAT.search(l) and time.time() - getattr(self, "ult_kernel", 0) > 60:
                self.ult_kernel = time.time()
                self.inc.puntual("kernel_enlace", "baja", "Kernel: " + l.strip()[-180:])

    # --- publicación en el tablero
    def notas(self):
        todas = self.inc.todas
        c = collections.Counter(i["severidad"] for i in todas if i["tipo"] != "equipo_suspendido")
        env = {d: (s["env"], s["perdidos"]) for d, s in self.det.st.items()}
        disp = lambda ds: (100 * (1 - sum(env[d][1] for d in ds) / max(1, sum(env[d][0] for d in ds)))) if ds else 100
        ext = [d for d in env if d != "puerta_enlace"]
        t = [f"Vigilante de red activo desde {fecha_corta(self.t_ini)} hasta {fecha_corta(self.t_fin)}. Actualizado {fecha_corta(time.time())}.",
             f"Incidencias: {sum(c.values())} ({c['alta']} alta, {c['media']} media, {c['baja']} baja). "
             f"Disponibilidad ping: router {disp(['puerta_enlace'] if 'puerta_enlace' in env else []):.3f} %, internet {disp(ext):.3f} %."]
        rec = [i for i in todas if i["tipo"] != "equipo_suspendido"][-8:]
        if rec:
            t.append("Últimas:")
            for i in reversed(rec):
                d = (i["fin"] or time.time()) - i["inicio"]
                t.append(f"- {fecha_corta(i['inicio'])} · {i['severidad'].upper()} · {i['tipo']} · {dur_txt(d)}{' (sigue abierta)' if not i['fin'] else ''} · {i['detalle']}")
        else:
            t.append("Sin incidencias hasta ahora.")
        t.append(f"Datos e informe en {self.a.datos}. Cuando acabe la semana, pedir al agente que analice `informe-semana.md`.")
        return "\n".join(t)

    def publicar(self, motivo):
        if not self.a.tablero:
            return
        n0 = self.inc.nuevas
        try:
            ok = publicar_tablero(self.a.tablero, self.a.tarea, self.notas(),
                                  f"Red: vigilante ({motivo})", self.log)
        except Exception as e:
            ok = False
            self.log(f"Tablero: error al publicar: {e}")
        self.ult_pub = time.time()  # también si falla: se reintenta pasado publicar_cada, no cada 30 s
        if ok:
            self.log(f"Tablero actualizado ({motivo}).")
            self.inc.nuevas = max(0, self.inc.nuevas - n0)

    def hilo_publicar(self):
        self.ult_pub = time.time()
        ult_alta = 0
        while not self.parar.wait(30):
            urgente = any(i["severidad"] == "alta" and i["id"] > ult_alta for i in self.inc.todas)
            hace = time.time() - self.ult_pub
            if self.inc.nuevas and (hace >= self.a.publicar_cada or (urgente and hace >= 120)):
                ult_alta = self.inc.n
                self.publicar(f"{self.inc.nuevas} incidencias nuevas")
            elif hace >= 86400:
                self.publicar("parte diario")

    def vivo(self, f, *args):
        """Si un hilo muere por una excepción, lo anota y lo relanza (el vigilante tiene que durar una semana)."""
        while not self.parar.is_set():
            try:
                f(*args)
                if self.parar.is_set() or f != self.hilo_kernel:
                    return
                self.parar.wait(30)  # journalctl terminó (rotación del journal): vuelve a engancharse
            except Exception as e:
                self.log(f"Hilo {f.__name__} falló: {e!r}; lo relanzo en 5 s")
                self.parar.wait(5)

    # --- bucle principal
    def correr(self):
        a = self.a
        os.makedirs(a.datos, exist_ok=True)
        nuevo = not os.path.exists(os.path.join(a.datos, "minuto.csv"))
        self.fmin = open(os.path.join(a.datos, "minuto.csv"), "a", newline="")
        self.wmin = csv.writer(self.fmin)
        if nuevo:
            self.wmin.writerow(["minuto", "destino", "enviados", "perdidos", "rtt_min", "rtt_medio", "rtt_max"])
        fp = open(os.path.join(a.datos, "perdidas.csv"), "a", newline="", buffering=1)
        self.fperd = csv.writer(fp)
        self.inc = Incidencias(a.datos, self.avisar)
        self.det = Detector(self.inc, hay_gw=bool(a.gw), externos=a.externos)
        self.det.alerta_traza = self.traza
        hilos = [threading.Thread(target=self.vivo, args=(self.hilo_ping, "puerta_enlace", a.gw))] if a.gw else []
        hilos += [threading.Thread(target=self.vivo, args=(self.hilo_ping, e, e)) for e in a.externos]
        hilos += [threading.Thread(target=self.vivo, args=(f,)) for f in (self.hilo_enlace, self.hilo_dns, self.hilo_kernel, self.hilo_avisos, self.hilo_publicar)]
        for h in hilos:
            h.daemon = True
            h.start()
        self.log(f"Vigilando {a.iface} (gateway {a.gw}) hasta {M.fmt_full(self.t_fin)}. Datos en {a.datos}")
        for h in (signal.SIGTERM, signal.SIGINT):
            signal.signal(h, lambda *_: self.parar.set())
        ult = time.time()
        ult_b = time.clock_gettime(time.CLOCK_BOOTTIME)  # avanza también durante la suspensión y no sufre saltos de NTP
        ult_min = int(ult // 60)
        ult_est = 0
        while not self.parar.wait(1) and time.time() < self.t_fin:
            ahora = time.time()
            b = time.clock_gettime(time.CLOCK_BOOTTIME)
            if b - ult_b > 5:  # el equipo estuvo suspendido/congelado
                with self.lock:
                    self.det.suspension(ahora - (b - ult_b), ahora)
            ult_b = b
            with self.lock:
                self.det.evaluar(ahora)
            if int(ahora // 60) != ult_min:
                ult_min = int(ahora // 60)
                self.volcar_minutos(ult_min * 60)
            if ahora - ult_est >= 60:
                ult_est = ahora
                with open(os.path.join(a.datos, "estado.json"), "w") as f:
                    json.dump({"ultima_vez": ahora, "incidencias": self.inc.n, "abiertas": list(self.inc.abiertas)}, f)
            ult = ahora
        acabado = time.time() >= self.t_fin
        self.parar.set()
        for p in self.procs:
            try:
                p.terminate()
            except Exception:
                pass
        self.inc.cerrar_todas()
        self.volcar_minutos(time.time() + 61)
        fp.close()
        self.fmin.close()
        self.enviar_avisos()
        if acabado:
            informe(a.datos)
            self.avisar("Semana de vigilancia terminada", "Informe en " + os.path.join(a.datos, "informe-semana.md"))
            self.enviar_avisos()
        self.publicar("semana terminada" if acabado else "vigilante parado")


# ------------------------------------------------------------------ informe semanal
def leer_incidencias(datos):
    por_id = {}
    try:
        with open(os.path.join(datos, "incidencias.jsonl")) as f:
            for l in f:
                try:
                    d = json.loads(l)
                    por_id[d["id"]] = d
                except Exception:
                    pass
    except OSError:
        pass
    return [por_id[k] for k in sorted(por_id)]


def informe(datos):
    inc = [i for i in leer_incidencias(datos)]
    reales = [i for i in inc if i["tipo"] != "equipo_suspendido"]
    filas = []
    if os.path.exists(os.path.join(datos, "minuto.csv")):
        with open(os.path.join(datos, "minuto.csv")) as f:
            filas = list(csv.DictReader(f))
    L = []
    w = L.append
    if filas:
        w(f"# Informe de vigilancia de red · {filas[0]['minuto']} → {filas[-1]['minuto']}\n")
    else:
        w("# Informe de vigilancia de red (sin datos de ping)\n")
    por_dest = collections.defaultdict(lambda: [0, 0, [], 0.0, 0])
    por_dia = collections.defaultdict(lambda: [0, 0])
    for r in filas:
        d = por_dest[r["destino"]]
        d[0] += int(r["enviados"]); d[1] += int(r["perdidos"])
        if r["rtt_medio"]:
            d[2].append(float(r["rtt_medio"]))
        d[3] = max(d[3], float(r["rtt_max"] or 0))
        if r["destino"] != "puerta_enlace":
            x = por_dia[r["minuto"][:10]]
            x[0] += int(r["enviados"]); x[1] += int(r["perdidos"])
    w("## 1. Disponibilidad\n")
    w("| Destino | Pings | Perdidos | % pérdida | RTT medio (ms) | RTT máx (ms) |\n|---|---|---|---|---|---|")
    for k, (n, p, rt, mx, _) in sorted(por_dest.items()):
        w(f"| {k} | {n:,} | {p:,} | {100 * p / max(1, n):.3f}% | {statistics.mean(rt) if rt else 0:.2f} | {mx:.0f} |")
    w("\n## 2. Incidencias\n")
    c = collections.Counter((i["tipo"], i["severidad"]) for i in reales)
    if not reales:
        w("**No se detectó ninguna incidencia de red** en todo el periodo.\n")
    else:
        w("| Tipo | Gravedad | Veces | Tiempo total |\n|---|---|---|---|")
        for (t, s), n in sorted(c.items(), key=lambda x: (SEV[x[0][1]], -x[1])):
            tot = sum(((i["fin"] or i["inicio"]) - i["inicio"]) for i in reales if i["tipo"] == t and i["severidad"] == s)
            w(f"| {t} | {s} | {n} | {dur_txt(tot)} |")
        w("\n**Por día** (incidencias · % de pérdida hacia internet):\n\n| Día | Incidencias | % pérdida internet |\n|---|---|---|")
        dias = sorted({datetime.fromtimestamp(i['inicio']).strftime('%Y-%m-%d') for i in reales} | set(por_dia))
        for dia in dias:
            n = sum(1 for i in reales if datetime.fromtimestamp(i["inicio"]).strftime("%Y-%m-%d") == dia)
            e, p = por_dia.get(dia, [0, 0])
            w(f"| {dia} | {n} | {100 * p / max(1, e):.3f}% |")
        horas = collections.Counter(datetime.fromtimestamp(i["inicio"]).hour for i in reales)
        w("\n**Por hora del día** (si se repite a la misma hora: algo programado o interferencia):\n\n```")
        for h in range(24):
            w(f"{h:02d}h {'█' * horas[h]} {horas[h] or ''}")
        w("```\n\n**Detalle** (máx. 150):\n\n| # | Inicio | Gravedad | Tipo | Duración | Detalle |\n|---|---|---|---|---|---|")
        for i in reales[:150]:
            w(f"| {i['id']} | {datetime.fromtimestamp(i['inicio']):%d/%m %H:%M:%S} | {i['severidad']} | {i['tipo']} | "
              f"{dur_txt((i['fin'] or i['inicio']) - i['inicio'])} | {i['detalle'].replace('|', '/')} |")
    w("\n## 3. Diagnóstico orientativo\n")
    tipos = collections.Counter(i["tipo"] for i in reales)
    d = []
    if tipos["enlace_caido"] or tipos["enlace_flap"] or tipos["enlace_renegociado"]:
        d.append(f"**Problemas del enlace físico** ({tipos['enlace_caido']} caídas, {tipos['enlace_flap']} flaps, {tipos['enlace_renegociado']} renegociaciones): "
                 "es lo típico de un **cable** defectuoso, un conector flojo o un puerto del switch/router en mal estado. Cambia primero el cable portátil↔switch; si sigue, prueba otro puerto del switch.")
    if tipos["errores_tarjeta"]:
        d.append("**Errores en la tarjeta** (CRC/frame…): casi siempre cable o conectores; descarta antes de nada el cable.")
    if tipos["perdida_local"] and not (tipos["enlace_caido"] or tipos["enlace_flap"]):
        d.append("**Pérdidas contra el router con el enlace estable**: switch, cable switch↔router o router saturado/fallando. Conecta el portátil directo al router unas horas para aislar el switch.")
    if tipos["perdida_externa"]:
        d.append("**Cortes hacia internet con el router sano**: ISP o línea; guarda las horas de esta tabla para reclamar al operador y pídele que revise la línea y el router.")
    if tipos["latencia_alta"] and not tipos["perdida_local"] and not tipos["perdida_externa"]:
        d.append("**Picos de latencia sin pérdidas**: típico de saturación (bufferbloat) o de un router/switch sobrecargado. Prueba SQM/fq_codel en el router.")
    if tipos["dns_fallo"] and not tipos["perdida_local"] and not tipos["perdida_externa"]:
        d.append("**Fallos de DNS sin cortes de red**: el DNS del router/ISP va mal; usa 1.1.1.1 u 8.8.8.8.")
    if tipos["destino_inalcanzable"]:
        d.append("Hubo destinos que dejaron de responder mientras el otro iba bien: problema de ruta concreto, normalmente del ISP.")
    if tipos["equipo_suspendido"]:
        d.append(f"El portátil se suspendió/congeló {tipos['equipo_suspendido']} vez/veces: esos huecos no cuentan como fallos pero hay que evitar la suspensión.")
    if not d:
        d.append("No hay nada que apunte a un fallo. Si siguen los cortes, el problema puede estar en el otro PC o en un servicio concreto (no en la red).")
    for x in d:
        w(f"- {x}")
    with open(os.path.join(datos, "informe-semana.md"), "w") as f:
        f.write("\n".join(L) + "\n")
    print(f"Informe: {os.path.join(datos, 'informe-semana.md')}")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "informe":
        informe(sys.argv[2])
        return
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mac", default=M.MAC_DEFECTO)
    ap.add_argument("--duracion", default="7d")
    ap.add_argument("--datos", default=os.path.expanduser("~/vigilante-red"))
    ap.add_argument("--tablero", help="ruta de un clon del repo (en la rama principal) cuyo .board/tasks.yaml se actualiza")
    ap.add_argument("--tarea", default="T-005")
    ap.add_argument("--publicar-cada", default="30m", help="cada cuánto publicar incidencias nuevas (las graves, a los 2 min)")
    ap.add_argument("--externos", default=",".join(EXTERNOS), help="IPs externas para el ping, separadas por comas")
    ap.add_argument("--ntfy", help="tema de ntfy.sh para avisar al móvil (opcional)")
    ap.add_argument("--webhook", help="URL a la que POSTear un JSON con cada aviso (opcional)")
    a = ap.parse_args()
    a.publicar_cada = M.parse_dur(a.publicar_cada)
    a.externos = [x for x in a.externos.split(",") if x]
    a.iface, por_mac = M.buscar_iface(a.mac)
    if not a.iface:
        sys.exit("No encuentro ninguna interfaz de red.")
    if not por_mac:
        print(f"AVISO: ninguna interfaz tiene la MAC {a.mac}; uso {a.iface}.")
    for _ in range(60):  # tras el arranque el DHCP puede tardar: espera hasta 2 min la puerta de enlace
        a.gw = M.puerta_enlace(a.iface)
        if a.gw:
            break
        time.sleep(2)
    os.makedirs(a.datos, exist_ok=True)
    pf = os.path.join(a.datos, "inicio.json")  # un reinicio del servicio no alarga la semana
    now = time.time()
    try:
        d = json.load(open(pf))
        a.t_ini, a.t_fin = d["ini"], d["fin"]
    except Exception:
        a.t_ini, a.t_fin = now, now + M.parse_dur(a.duracion)
        json.dump({"ini": a.t_ini, "fin": a.t_fin}, open(pf, "w"))
    if now >= a.t_fin:
        print("La semana de vigilancia ya terminó; regenero el informe.")
        informe(a.datos)
        return
    inhib = None
    for what in ("sleep:handle-lid-switch", "sleep"):  # evita que el portátil se suspenda mientras vigila
        try:
            inhib = subprocess.Popen(["systemd-inhibit", f"--what={what}", "--who=vigilante-red", "--why=Monitorizando la red",
                                      "sleep", "infinity"], stderr=subprocess.DEVNULL)
            time.sleep(0.5)
            if inhib.poll() is None:
                break
        except OSError:
            break
    try:
        Vigilante(a).correr()
    finally:
        if inhib and inhib.poll() is None:
            inhib.terminate()


if __name__ == "__main__":
    main()
