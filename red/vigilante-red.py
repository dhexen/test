#!/usr/bin/env python3
"""Vigilante de red 24/7 (T-005).

Corre como servicio de usuario de systemd en el portátil durante una semana y vigila la red cableada
(la tarjeta con la MAC indicada): enlace físico, pings frecuentes al router y a internet, servidores DNS,
errores de la tarjeta, cambios del router o de la IP y mensajes del kernel. Cada vez que detecta algo,
reescribe el campo `notes` de la tarea en `.board/tasks.yaml` (rama main, clon propio) y avisa por ntfy.

Solo usa la biblioteca estándar de Python, `ping`, `ip`, `git` y, si están, `ethtool`, `resolvectl` y `journalctl`.
"""
import argparse
import collections
import datetime as dt
import ipaddress
import json
import os
import random
import re
import signal
import socket
import statistics
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

BOARD_URL = "https://dhexen.github.io/tablero/"
GRAVEDADES = ("baja", "media", "alta")

# ---------------------------------------------------------------------------------------------- utilidades


def ahora():
    return dt.datetime.now().astimezone()


def iso(t):
    return t.isoformat(timespec="seconds")


def hora(t):
    """«08/12 10:02:11» a partir de un datetime o de un ISO."""
    if isinstance(t, str):
        t = dt.datetime.fromisoformat(t)
    return t.strftime("%d/%m %H:%M:%S")


def log(msg):
    print(f"{ahora():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def boottime():
    """Reloj que avanza también con el equipo suspendido (el monotónico no)."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def duracion(s):
    if s < 60:
        return f"{s:.1f} s".replace(".", ",")
    if s < 3600:
        return f"{int(s // 60)} min {int(s % 60)} s"
    return f"{int(s // 3600)} h {int(s % 3600 // 60)} min"


def parse_duracion(txt):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([smhd]?)", txt.strip())
    if not m:
        raise argparse.ArgumentTypeError(f"duración no válida: {txt} (ej.: 7d, 12h, 30m, 90s)")
    return float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


def run(cmd, timeout=20, **kw):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess(cmd, 255, "", str(e))


def percentil(vals, p):
    if not vals:
        return None
    s = sorted(vals)
    return s[min(len(s) - 1, int(round(p / 100 * (len(s) - 1))))]


# ---------------------------------------------------------------------------------------------- sistema


def iface_por_mac(mac):
    mac = mac.lower()
    for d in Path("/sys/class/net").iterdir():
        try:
            if (d / "address").read_text().strip().lower() == mac:
                return d.name
        except OSError:
            pass
    return None


def leer_sys(iface, nombre, defecto=None):
    try:
        return (Path("/sys/class/net") / iface / nombre).read_text().strip()
    except OSError:
        return defecto


def estado_enlace(iface):
    def num(n):
        v = leer_sys(iface, n)
        try:
            return int(v)
        except (TypeError, ValueError):
            return None
    return {"carrier": num("carrier"), "speed": num("speed"), "duplex": leer_sys(iface, "duplex"),
            "operstate": leer_sys(iface, "operstate"), "carrier_changes": num("carrier_changes")}


def ip_de(iface):
    r = run(["ip", "-j", "-4", "addr", "show", "dev", iface])
    try:
        for a in json.loads(r.stdout)[0].get("addr_info", []):
            return f"{a['local']}/{a['prefixlen']}"
    except (ValueError, IndexError, KeyError):
        pass
    return None


def gateway_de(iface=None):
    """Puerta de enlace de la ruta por defecto de la tarjeta (sin tarjeta: la de cualquier ruta por defecto)."""
    r = run(["ip", "-j", "-4", "route", "show", "default"] + (["dev", iface] if iface else []))
    try:
        return json.loads(r.stdout)[0]["gateway"]
    except (ValueError, IndexError, KeyError):
        return None


def ruta_por(iface):
    """Si la tarjeta tiene ruta por defecto (salida a internet), None si no se puede saber. Ojo: «ip route get
    ... oif» no sirve, da éxito aunque no haya puerta de enlace."""
    r = run(["ip", "-j", "-4", "route", "show", "default", "dev", iface])
    if r.returncode != 0:
        return None
    try:
        return bool(json.loads(r.stdout or "[]"))
    except ValueError:
        return None


def conexion_de(iface):
    """Nombre de la conexión de NetworkManager de la tarjeta (para el arreglo), o None."""
    r = run(["nmcli", "-t", "-g", "GENERAL.CONNECTION", "device", "show", iface])
    nombre = (r.stdout or "").strip()
    return nombre or None


def mac_de(ip, iface):
    r = run(["ip", "-j", "neigh", "show", ip, "dev", iface])
    try:
        for n in json.loads(r.stdout):
            if n.get("lladdr"):
                return n["lladdr"].lower()
    except ValueError:
        pass
    return None


def dns_de(iface):
    """Servidores DNS que tiene la interfaz (los que repartió el DHCP del router)."""
    r = run(["resolvectl", "dns", iface])
    m = re.search(r":\s*(.*)$", r.stdout.strip())
    if r.returncode == 0 and m:
        return [s for s in m.group(1).split() if re.fullmatch(r"[\d.]+", s)]
    return []


CONTADORES_SYS = ("rx_errors", "tx_errors", "rx_crc_errors", "rx_frame_errors", "rx_missed_errors",
                  "rx_over_errors", "rx_fifo_errors", "tx_carrier_errors", "tx_aborted_errors", "collisions")
ETHTOOL_ERR = re.compile(r"(err|crc|missed|collision|coll|timeout|align|hang|fail|no_buffer)", re.I)
ETHTOOL_IGNORAR = re.compile(r"(_ok$|good|hwtstamp|offload_good|^tx_deferred|tx_single_coll_ok|tx_multi_coll_ok)", re.I)


def contadores(iface):
    out = {}
    for n in CONTADORES_SYS:
        v = leer_sys(iface, f"statistics/{n}")
        if v is not None and v.isdigit():
            out[n] = int(v)
    r = run(["ethtool", "-S", iface])
    for line in r.stdout.splitlines():
        m = re.match(r"\s*([\w.-]+):\s*(\d+)\s*$", line)
        if m and ETHTOOL_ERR.search(m.group(1)) and not ETHTOOL_IGNORAR.search(m.group(1)):
            out["ethtool." + m.group(1)] = int(m.group(2))
    return out


def ecos_recibidos():
    """Respuestas de ping (ICMP echo reply) que han llegado al portátil por cualquier tarjeta."""
    try:
        filas = [l.split() for l in Path("/proc/net/snmp").read_text().splitlines() if l.startswith("Icmp:")]
        return int(dict(zip(filas[0][1:], filas[1][1:]))["InEchoReps"])
    except (OSError, KeyError, IndexError, ValueError):
        return None


def consulta_dns(servidor, nombre="github.com", dispositivo=None, timeout=2.0):
    """Consulta A por UDP directa al servidor (sin la caché del sistema). Devuelve ms o None.
    Con `dispositivo` el socket se ata a esa tarjeta (SO_BINDTODEVICE, sin root desde Linux 5.7). No se ata
    a la IP del cable: si esa IP sale por la wifi, el router la asocia a la MAC de la wifi (ARP flux)."""
    qid = random.randint(0, 65535)
    pkt = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    pkt += b"".join(bytes([len(p)]) + p.encode() for p in nombre.split(".")) + b"\0" + struct.pack(">HH", 1, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(timeout)
        if dispositivo:
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, dispositivo.encode())
            except OSError:
                pass
        t0 = time.monotonic()
        s.sendto(pkt, (servidor, 53))
        while True:
            data, _ = s.recvfrom(4096)
            if len(data) >= 12 and struct.unpack(">H", data[:2])[0] == qid:
                rcode = data[3] & 0x0F
                return (time.monotonic() - t0) * 1000 if rcode in (0, 3) else None
    except OSError:
        return None
    finally:
        s.close()


# ---------------------------------------------------------------------------------------------- pings

RE_REPLY = re.compile(r"icmp_seq=(\d+).*time=([\d.]+) ms")
RE_NOANS = re.compile(r"no answer yet for icmp_seq=(\d+)")


class Ping:
    """`ping` continuo a un destino por la interfaz cableada. Guarda la hora de la última respuesta y,
    por minuto, enviados/perdidos/latencias. Si `ping` muere (interfaz caída), lo relanza."""

    def __init__(self, destino, iface, intervalo=0.2, reloj=time.monotonic):
        self.destino, self.iface, self.intervalo, self.reloj = destino, iface, intervalo, reloj
        self.lock = threading.Lock()
        self.ultima_respuesta = reloj()
        self.minuto = self._vacio()
        self.proc = None
        self.parar = threading.Event()

    @staticmethod
    def _vacio():
        return {"ok": 0, "perdidos": 0, "rtts": []}

    def linea(self, texto):
        """Procesa una línea de `ping -D -n -O`."""
        m = RE_REPLY.search(texto)
        with self.lock:
            if m:
                self.ultima_respuesta = self.reloj()
                self.minuto["ok"] += 1
                self.minuto["rtts"].append(float(m.group(2)))
            elif RE_NOANS.search(texto):
                self.minuto["perdidos"] += 1

    def sin_respuesta(self):
        with self.lock:
            return self.reloj() - self.ultima_respuesta

    def reiniciar_reloj(self):
        with self.lock:
            self.ultima_respuesta = self.reloj()

    def recoger(self):
        with self.lock:
            m, self.minuto = self.minuto, self._vacio()
        return m

    def bucle(self):
        while not self.parar.is_set():
            cmd = ["ping", "-D", "-n", "-O", "-i", str(self.intervalo), "-I", self.iface, self.destino]
            try:
                self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                             bufsize=1)
                with self.proc.stdout:
                    for texto in self.proc.stdout:
                        self.linea(texto)
                        if self.parar.is_set():
                            break
            except OSError as e:
                log(f"ping {self.destino}: {e}")
            finally:
                if self.proc:
                    if self.proc.poll() is None:
                        self.proc.kill()
                    self.proc.wait()
            # con la interfaz caída `ping` sale al momento: contamos el hueco como pérdida y reintentamos
            with self.lock:
                self.minuto["perdidos"] += 1
            self.parar.wait(1)

    def detener(self):
        self.parar.set()
        if self.proc and self.proc.poll() is None:
            self.proc.kill()


# ---------------------------------------------------------------------------------------------- detector


class Detector:
    """Lógica de detección, sin E/S: recibe lecturas y devuelve incidencias (dicts). Así se puede probar."""

    UMBRAL_CORTE = 1.0       # s sin respuesta (5 pings a 0,2 s) para considerar un corte
    UMBRAL_DESTINO = 5.0     # s sin respuesta de un único destino externo con el resto bien
    LAT_LAN_MS = 50.0        # al router, en cable, lo normal es < 2 ms (el router contesta el ping con baja prioridad:
    LAT_LAN_N = 10           # algún pico suelto es normal; avisamos si hay 10 o más en un minuto)

    def __init__(self, externos, pps=5.0):
        self.externos = list(externos)
        self.pps = pps           # pings por segundo y destino
        self.corte = {}          # clave -> {"inicio": datetime, "t0": reloj, "detalle": {...}}
        self.enlace = None
        self.cont = None
        self.gw_mac = None
        self.ip = None
        self.dns_mal = {}        # servidor -> fallos seguidos
        self.dns_estado = {}     # servidor -> "ok" | "mal"
        self.base_ext = collections.deque(maxlen=60)   # medianas por minuto de internet
        self.gracia_hasta = 0.0  # tras volver el cable o reanudar, unos segundos sin juzgar los pings
        self.sin_ruta = False    # el portátil no tiene ruta a internet por el cable: sus pérdidas no son de la red
        self.lan_volvio = -1e9   # reloj en que el router volvió a responder tras su último corte

    # -- enlace físico
    GRACIA = 15.0

    def ver_enlace(self, e, cuando, reloj=None):
        out = []
        prev, self.enlace = self.enlace, e
        if prev is None:
            if e["carrier"] == 1 and (e["speed"] or 0) > 0 and e["speed"] < 1000:
                out.append(inc("enlace_lento", "alta", cuando,
                               f"La tarjeta cableada negocia a {e['speed']} Mb/s {e['duplex'] or ''}, no a 1000 Mb/s. "
                               "En equipos gigabit suele ser un cable dañado o de 2 pares, un conector mal crimpado "
                               "o un puerto del switch/router defectuoso.", clave=f"velocidad:{e['speed']}"))
            if e["carrier"] != 1:
                out.append(inc("enlace_caido", "alta", cuando, "Al arrancar el vigilante el cable no tiene enlace."))
            return out
        cambios = (e["carrier_changes"] or 0) - (prev["carrier_changes"] or 0)
        if prev["carrier"] == 1 and e["carrier"] != 1:
            self.corte["enlace"] = {"inicio": cuando, "t0": reloj}
        elif prev["carrier"] != 1 and e["carrier"] == 1:
            c = self.corte.pop("enlace", None)
            ini = c["inicio"] if c else cuando
            out += self._soltar_lan()   # lo perdido mientras no había cable es la caída del cable, no del router
            self.corte.pop("internet", None)
            if reloj is not None:
                self.gracia_hasta = reloj + self.GRACIA   # DHCP/ARP tardan un poco: ya contamos la caída del cable
            out.append(inc("enlace_caido", "alta", ini,
                           f"El enlace físico del cable se cayó y volvió a {e['speed']} Mb/s {e['duplex'] or ''}.",
                           fin=cuando))
        elif cambios >= 2 and e["carrier"] == 1:
            out += self._soltar_lan()
            self.corte.pop("internet", None)
            if reloj is not None:
                self.gracia_hasta = reloj + self.GRACIA
            out.append(inc("enlace_caido", "alta", cuando,
                           f"El enlace físico parpadeó ({cambios} cambios en un segundo) sin que llegáramos a verlo caído."))
        if (e["carrier"] == 1 and prev["carrier"] == 1 and e["speed"] != prev["speed"]
                and (e["speed"] or 0) > 0 and (prev["speed"] or 0) > 0):
            out.append(inc("enlace_lento" if e["speed"] < 1000 else "enlace_renegociado", "alta", cuando,
                           f"El enlace cambió de {prev['speed']} a {e['speed']} Mb/s.",
                           clave=f"velocidad:{e['speed']}" if e["speed"] < 1000 else None, quita="velocidad:"))
        if e["carrier"] == 1 and prev["carrier"] == 1 and e["duplex"] != prev["duplex"]:
            out.append(inc("enlace_renegociado", "alta", cuando, f"El dúplex cambió de {prev['duplex']} a {e['duplex']}."))
        return out

    FUSION = 3.0   # s: si el router vuelve a callar antes de esto, es el mismo corte (respuestas sueltas en medio)

    def _texto_lan(self, c, d):
        if not c.get("cerrando") and c.get("cable"):
            return f"El router dejó de responder {duracion(d)}; coincidió con una caída del cable."
        sueltas = c.get("sueltas", 0)
        return (f"El router no respondió durante {duracion(d)} con el cable conectado"
                + (f", con {sueltas} respuesta{'s' if sueltas > 1 else ''} suelta{'s' if sueltas > 1 else ''} en medio"
                   if sueltas else "")
                + (" (internet también caído)." if c["detalle"].get("internet_tambien")
                   else " (internet sí respondía: raro, mira el switch)."))

    def _cerrar(self, clave, tipo, grav, texto, reloj, cuando, n_caidos=1):
        """Cierra un corte y devuelve su incidencia (o ninguna). Si el corte estaba «cerrándose», acaba cuando se
        cerró, no ahora."""
        c = self.corte.pop(clave, None)
        if not c:
            return []
        if c.get("cerrando"):
            reloj, cuando = c["cerrando"]
        d = reloj - c["t0"]
        if d < self.UMBRAL_CORTE:
            return []
        # Si las respuestas siguieron llegando (a la otra tarjeta), no era un corte: el router mandaba
        # lo del cable a la MAC de la wifi (ARP flux). Solo se puede ver mientras dura, con el contador global.
        if tipo != "destino_caido" and c.get("ecos", 0) >= 0.5 * n_caidos * self.pps * d and d >= 2:
            return [inc("arp_flux", "baja", c["inicio"],
                        f"Durante {duracion(d)} los pings por el cable no volvieron por el cable, pero las respuestas "
                        "sí llegaron al portátil por la otra tarjeta (wifi): el router asoció la IP del cable a la MAC "
                        "de la wifi. Es un efecto de tener el portátil con cable y wifi en la misma red, no un corte.",
                        fin=cuando, duracion_s=round(d, 1))]
        g = "alta" if (grav == "media" and d >= 10) else grav
        return [inc(tipo, g, c["inicio"], texto(c, d), fin=cuando, duracion_s=round(d, 1))]

    def _soltar_lan(self):
        """El cable se cayó o parpadeó: un corte del router en curso se lo come la caída del cable, pero uno que ya
        había terminado (router de vuelta, esperando por si volvía a callar) se da por bueno."""
        c = self.corte.get("lan")
        if c and c.get("cerrando"):
            r, w = c["cerrando"]
            return self._cerrar("lan", "corte_lan", "media", self._texto_lan, r, w, n_caidos=1 + len(self.externos))
        self.corte.pop("lan", None)
        return []

    # -- pings: sin_resp = {destino: segundos sin respuesta}; gw es el router
    def ver_pings(self, gw, sin_resp, cuando, reloj, ecos=0):
        """ecos: respuestas de ping llegadas al portátil (por cualquier tarjeta) desde la última llamada."""
        out = []
        for c in self.corte.values():
            if not c.get("cerrando"):   # con el router de vuelta, los ecos son los suyos
                c["ecos"] = c.get("ecos", 0) + (ecos or 0)
        if reloj < self.gracia_hasta:
            return out
        enlace_ok = not self.enlace or self.enlace["carrier"] == 1
        gw_caido = gw is not None and sin_resp.get(gw, 0) >= self.UMBRAL_CORTE
        # sin ruta por el cable, los pings a internet no salen: no dicen nada de la red (ver ver_ruta)
        ext = [] if self.sin_ruta else [d for d in self.externos if d in sin_resp]
        ext_caidos = [d for d in ext if sin_resp[d] >= self.UMBRAL_CORTE]
        todos_ext = bool(ext) and len(ext_caidos) == len(ext)

        def abrir(clave, segs, detalle):
            if clave not in self.corte:
                ini = cuando - dt.timedelta(seconds=segs)
                self.corte[clave] = {"inicio": ini, "t0": reloj - segs, "detalle": detalle}

        def cerrar(clave, tipo, grav, texto, n_caidos=1):
            out.extend(self._cerrar(clave, tipo, grav, texto, reloj, cuando, n_caidos))

        # corte hacia el router (LAN: cable, switch o puertos LAN del router). Cuando el router vuelve, el corte
        # queda «cerrándose» FUSION segundos: si vuelve a callar, es el mismo corte con respuestas sueltas en medio.
        lan = self.corte.get("lan")
        n_lan = 1 + len(ext)
        if gw_caido and enlace_ok:
            if lan and lan.get("cerrando"):
                del lan["cerrando"]
                lan["sueltas"] = lan.get("sueltas", 0) + 1
            abrir("lan", sin_resp[gw], {"internet_tambien": todos_ext})
        elif lan and not enlace_ok:
            lan["cable"] = True
            cerrar("lan", "corte_lan", "media", self._texto_lan, n_caidos=n_lan)
        elif lan and not gw_caido:
            if todos_ext and not lan.get("cerrando"):
                lan["detalle"]["internet_tambien"] = True
            if not lan.get("cerrando"):
                lan["cerrando"] = (reloj, cuando)
                self.lan_volvio = reloj
            elif reloj - lan["cerrando"][0] >= self.FUSION:
                cerrar("lan", "corte_lan", "media", self._texto_lan, n_caidos=n_lan)
        lan = self.corte.get("lan")
        if lan and todos_ext and not lan.get("cerrando"):
            lan["detalle"]["internet_tambien"] = True

        # corte de internet con el router respondiendo (router/ONT/operador). Si el router acaba de volver, solo
        # cuenta desde que volvió, y si internet vuelve en menos de FUSION s es la cola del corte del router.
        if todos_ext and not gw_caido and enlace_ok:
            segs = min(sin_resp[d] for d in ext)
            tras_lan = reloj - self.lan_volvio < self.FUSION + segs
            if tras_lan:
                segs = min(segs, max(0.0, reloj - self.lan_volvio))
            abrir("internet", segs, {"tras_lan": tras_lan})
        elif "internet" in self.corte and not todos_ext:
            c = self.corte["internet"]
            if c["detalle"].get("tras_lan") and reloj - c["t0"] < self.FUSION:
                self.corte.pop("internet")
            else:
                cerrar("internet", "corte_internet", "media", lambda c, d:
                       f"Sin salida a internet durante {duracion(d)} con el router respondiendo (router, fibra u operador).",
                       n_caidos=len(ext))
        elif "internet" in self.corte and gw_caido:
            self.corte.pop("internet")   # pasa a ser un corte de LAN

        # un solo destino externo caído con el resto bien
        for d in ext:
            clave = "destino:" + d
            if sin_resp[d] >= self.UMBRAL_DESTINO and not todos_ext and not gw_caido:
                abrir(clave, sin_resp[d], {})
            elif clave in self.corte and (sin_resp[d] < self.UMBRAL_CORTE or todos_ext or gw_caido):
                if todos_ext or gw_caido:
                    self.corte.pop(clave)
                else:
                    cerrar(clave, "destino_caido", "baja", lambda c, dd, d=d:
                           f"{d} no respondió durante {duracion(dd)} mientras los demás destinos sí.")
        return out

    AVISO_EN_CURSO = 60.0   # un corte que dura más de esto se avisa ya, sin esperar a que acabe

    def avisos_en_curso(self, reloj, cuando):
        """Aviso (una vez) de los cortes que llevan más de AVISO_EN_CURSO segundos y siguen abiertos."""
        que = {"lan": "el router no responde por el cable", "internet": "no hay salida a internet (el router sí responde)",
               "enlace": "el cable está desconectado o sin enlace"}
        out = []
        for clave, c in self.corte.items():
            if (clave in que and not c.get("avisado") and not c.get("cerrando") and c.get("t0") is not None
                    and reloj - c["t0"] >= self.AVISO_EN_CURSO):
                c["avisado"] = True
                out.append(inc("corte_en_curso", "alta", c["inicio"],
                               f"Corte en curso desde las {hora(c['inicio'])}: {que[clave]} "
                               f"(lleva {duracion(reloj - c['t0'])}). Avisaré otra vez cuando acabe, con su duración."))
        return out

    def ver_ruta(self, tiene_ruta, cuando, conexion=None):
        """tiene_ruta: si hay ruta a internet por el cable (None: no se sabe). Sin ruta, las pérdidas a internet por
        el cable son del portátil, no de la red: se avisa con el arreglo y no se cuentan como cortes."""
        out = []
        if tiene_ruta is False and not self.sin_ruta:
            self.sin_ruta = True
            for clave in [k for k in self.corte if k == "internet" or k.startswith("destino:")]:
                self.corte.pop(clave)
            arreglo = (f'nmcli connection up "{conexion}"' if conexion else "nmcli connection up <conexión del cable>")
            out.append(inc("sin_ruta", "alta", cuando,
                           "El portátil se ha quedado sin ruta a internet por el cable (la tarjeta tiene IP y el router "
                           "responde, pero no hay puerta de enlace). No es un fallo de la red: pasa cuando el cable se cae y "
                           "vuelve y NetworkManager no rehace las rutas, sobre todo con concesiones DHCP infinitas como las "
                           "de este router. Mientras dure, las pérdidas a internet por el cable no se cuentan. Arreglo, en "
                           f"el portátil: {arreglo} (o desconectar y conectar el cable desde el menú de red).",
                           clave="sin_ruta"))
        elif tiene_ruta and self.sin_ruta:
            self.sin_ruta = False
            out.append(inc("ruta_recuperada", "baja", cuando,
                           "El portátil vuelve a tener ruta a internet por el cable: se vuelve a medir internet.",
                           quita="sin_ruta"))
        return out

    def cortes_en_curso(self, reloj):
        return {k: reloj - v["t0"] for k, v in self.corte.items() if v.get("t0") is not None and not v.get("cerrando")}

    # -- estadística por minuto: {destino: {"ok", "perdidos", "rtts"}}
    def ver_minuto(self, gw, datos, cuando, en_corte):
        out = []
        g = datos.get(gw)
        if g and not en_corte:
            if g["perdidos"] >= 3:
                total = g["ok"] + g["perdidos"]
                out.append(inc("perdidas_lan", "media", cuando,
                               f"{g['perdidos']} pings al router perdidos sueltos en un minuto "
                               f"({100 * g['perdidos'] / max(total, 1):.1f} %) sin llegar a cortarse.".replace(".", ",", 1)))
            altos = [r for r in g["rtts"] if r > self.LAT_LAN_MS]
            if len(altos) >= self.LAT_LAN_N:
                out.append(inc("latencia_lan", "baja", cuando,
                               f"{len(altos)} pings al router tardaron más de {self.LAT_LAN_MS:.0f} ms en un minuto "
                               f"(máx. {max(altos):.0f} ms; lo normal en cable es < 2 ms)."))
        rtts_ext = [r for d in self.externos if d in datos for r in datos[d]["rtts"]]
        perd_ext = sum(datos[d]["perdidos"] for d in self.externos if d in datos)
        if rtts_ext:
            base = statistics.median(self.base_ext) if len(self.base_ext) >= 10 else None
            if base and not en_corte:
                lim = max(100.0, 4 * base)
                altos = [r for r in rtts_ext if r > lim]
                if len(altos) >= 5:
                    out.append(inc("latencia_internet", "baja", cuando,
                                   f"{len(altos)} pings a internet por encima de {lim:.0f} ms en un minuto "
                                   f"(máx. {max(altos):.0f} ms; lo habitual es ~{base:.0f} ms)."))
            self.base_ext.append(statistics.median(rtts_ext))
        if not en_corte and not self.sin_ruta and perd_ext >= 6 and (not g or g["perdidos"] < 3):
            out.append(inc("perdidas_internet", "baja", cuando,
                           f"{perd_ext} pings a internet perdidos sueltos en un minuto con el router respondiendo bien."))
        return out

    # -- contadores de error de la tarjeta
    def ver_contadores(self, c, cuando):
        prev, self.cont = self.cont, c
        if prev is None:
            return []
        delta = {k: v - prev[k] for k, v in c.items() if k in prev and v > prev[k]}
        if not delta:
            return []
        txt = ", ".join(f"{k.replace('ethtool.', '')} +{v}" for k, v in sorted(delta.items()))
        return [inc("errores_tarjeta", "media", cuando, f"La tarjeta cableada ha contado errores: {txt}.")]

    # -- router (MAC) e IP propia
    def ver_identidad(self, gw, gw_mac, ip, cuando):
        out = []
        if gw_mac:
            if self.gw_mac and gw_mac != self.gw_mac:
                out.append(inc("router_cambiado", "alta", cuando,
                               f"La MAC del router {gw} cambió de {self.gw_mac} a {gw_mac}: otro equipo responde con la "
                               "IP del router (conflicto de IP, un segundo router/repetidor o suplantación ARP)."))
            self.gw_mac = gw_mac
        if ip:
            if self.ip and ip != self.ip:
                out.append(inc("ip_cambiada", "media", cuando, f"La IP del portátil cambió de {self.ip} a {ip} (renovación DHCP)."))
            self.ip = ip
        return out

    # -- servidores DNS: resultados = {servidor: ms | None}
    def ver_dns(self, resultados, repartidos, cuando, en_corte):
        out = []
        for s, ms in resultados.items():
            if ms is None:
                if en_corte or (self.sin_ruta and not es_local(s)):   # sin ruta por el cable no llega a internet
                    self.dns_mal[s] = 0
                    continue
                self.dns_mal[s] = self.dns_mal.get(s, 0) + 1
                if self.dns_mal[s] >= 3 and self.dns_estado.get(s) != "mal":
                    self.dns_estado[s] = "mal"
                    extra = " Es uno de los DNS que reparte el router por DHCP a todos los equipos." if s in repartidos else ""
                    if repartidos and s == repartidos[0]:
                        extra = (" Es el DNS PRINCIPAL que reparte el router por DHCP: cada equipo espera a que falle "
                                 "antes de probar el siguiente, lo que da esperas y fallos de conexión aleatorios.")
                    out.append(inc("dns_caido", "alta" if extra else "media", cuando,
                                   f"El servidor DNS {s} no responde.{extra}", clave=f"dns:{s}"))
            else:
                self.dns_mal[s] = 0
                if self.dns_estado.get(s) == "mal":
                    out.append(inc("dns_recuperado", "baja", cuando, f"El servidor DNS {s} vuelve a responder ({ms:.0f} ms).",
                                   quita=f"dns:{s}"))
                self.dns_estado[s] = "ok"
        return out


RE_KERNEL = re.compile(r"(NIC Link is|Hardware Unit Hang|NETDEV WATCHDOG|transmit queue .* timed out|Reset adapter|"
                       r"PCIe Bus Error|AER:|link becomes ready|carrier lost|Detected Tx Unit Hang)", re.I)
RE_KERNEL_GRAVE = re.compile(r"(Hang|WATCHDOG|timed out|Reset adapter|PCIe Bus Error|AER:)", re.I)


def es_local(ip):
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


def inc(tipo, gravedad, inicio, detalle, fin=None, duracion_s=None, clave=None, quita=None):
    """clave: condición permanente (p. ej. «dns:IP») que no se vuelve a avisar tras un reinicio mientras siga igual;
    quita: prefijo de las condiciones que deja de haber (p. ej. al recuperarse un DNS)."""
    d = {"tipo": tipo, "gravedad": gravedad, "inicio": iso(inicio), "detalle": detalle}
    if clave:
        d["clave"] = clave
    if quita:
        d["quita"] = quita
    if fin is not None:
        d["fin"] = iso(fin)
    if duracion_s is not None:
        d["duracion_s"] = duracion_s
    return d


# ---------------------------------------------------------------------------------------------- tablero

NOMBRES = {
    "corte_lan": "Cortes hacia el router", "corte_internet": "Cortes de internet (router bien)",
    "enlace_caido": "Caídas del cable", "enlace_lento": "Enlace a menos de 1 Gb/s",
    "enlace_renegociado": "Renegociaciones del enlace", "errores_tarjeta": "Errores de la tarjeta",
    "perdidas_lan": "Pérdidas sueltas al router", "perdidas_internet": "Pérdidas sueltas a internet",
    "latencia_lan": "Picos de latencia al router", "latencia_internet": "Picos de latencia a internet",
    "destino_caido": "Un destino externo caído", "dns_caido": "DNS que no responde",
    "dns_recuperado": "DNS recuperado", "router_cambiado": "Cambio de MAC del router",
    "ip_cambiada": "Cambio de IP", "kernel": "Avisos del kernel", "suspendido": "Portátil suspendido (no es fallo)",
    "vigilante": "Avisos del propio vigilante", "arp_flux": "Respuestas por la wifi (no es corte)",
    "corte_en_curso": "Cortes largos (aviso mientras duraban)", "sin_ruta": "Portátil sin ruta por el cable (no es la red)",
    "ruta_recuperada": "Ruta por el cable recuperada",
}


def yaml_str(v):
    """Cadena YAML entre comillas dobles (JSON es YAML válido) sin caracteres de control raros."""
    v = re.sub(r"[\x00-\x08\x0b-\x1f\x7f\x85\u2028\u2029]", " ", v)
    return json.dumps(v, ensure_ascii=False)


def editar_tarea(texto, tarea, campos, hoy):
    """Reescribe en el YAML (como texto, para no tocar el resto) los `campos` de la tarea y el `updated` de la
    tarea y de la cabecera. Devuelve (texto_nuevo, estado_de_la_tarea) o (None, None) si no está la tarea."""
    lines = texto.split("\n")
    ini = next((i for i, l in enumerate(lines) if re.match(r"^(\s*)- id:\s*[\"']?%s[\"']?\s*$" % re.escape(tarea), l)), None)
    if ini is None:
        return None, None
    sangria = len(re.match(r"^(\s*)", lines[ini]).group(1))
    F = sangria + 2
    fin = ini + 1
    while fin < len(lines):
        l = lines[fin]
        if l.strip() and (len(l) - len(l.lstrip())) <= sangria:
            break
        fin += 1
    bloque = lines[ini:fin]
    estado = None
    for l in bloque:
        m = re.match(r"^ {%d}status:\s*[\"']?(\w+)" % F, l)
        if m:
            estado = m.group(1)
    for clave, valor in list(campos.items()) + [("updated", hoy)]:
        val = valor if clave == "updated" else yaml_str(valor)
        pat = re.compile(r"^ {%d}%s:" % (F, re.escape(clave)))
        j = next((k for k, l in enumerate(bloque) if pat.match(l)), None)
        nueva = " " * F + f"{clave}: {val}"
        if j is None:
            # después de `status:` o, si no hay, al final de los campos simples del bloque
            k = next((k for k, l in enumerate(bloque) if re.match(r"^ {%d}status:" % F, l)), len(bloque) - 1)
            bloque.insert(k + 1, nueva)
        else:
            k = j + 1   # quitamos también las líneas de continuación (escalares multilínea, con líneas en blanco)
            while k < len(bloque):
                if bloque[k].strip():
                    if (len(bloque[k]) - len(bloque[k].lstrip())) <= F:
                        break
                    k += 1
                else:
                    sig = next((m for m in range(k, len(bloque)) if bloque[m].strip()), None)
                    if sig is None or (len(bloque[sig]) - len(bloque[sig].lstrip())) <= F:
                        break
                    k = sig
            bloque[j:k] = [nueva]
    lines[ini:fin] = bloque
    out = "\n".join(lines)
    out = re.sub(r"(?m)^updated:.*$", f"updated: {hoy}", out, count=1)
    return out, estado


class Tablero:
    """Publica en `.board/tasks.yaml` de la rama main desde un clon dedicado (reset duro: el clon es solo nuestro)."""

    def __init__(self, repo, tarea, rama="main", token=None, dry=False):
        self.repo, self.tarea, self.rama, self.token, self.dry = Path(repo), tarea, rama, token, dry

    def git(self, *args, timeout=90):
        cmd = ["git", "-C", str(self.repo)]
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        if self.token:
            cmd += ["-c", "credential.helper=",
                    "-c", "credential.helper=!f() { echo username=x-access-token; echo \"password=$VIGILANTE_GH_TOKEN\"; }; f"]
            env["VIGILANTE_GH_TOKEN"] = self.token
        return run(cmd + list(args), timeout=timeout, env=env)

    def publicar(self, notes, resumen):
        if self.dry:
            log(f"[sin publicar] notes de {self.tarea}:\n{notes}")
            return True
        for intento in range(1, 4):
            # un git cortado por un reinicio del servicio puede dejar cerrojos; el clon es solo nuestro
            for lock in (".git/index.lock", ".git/HEAD.lock", f".git/refs/heads/{self.rama}.lock"):
                (self.repo / lock).unlink(missing_ok=True)
            r = self.git("fetch", "-q", "origin", self.rama)
            if r.returncode != 0:
                log(f"git fetch falló: {r.stderr.strip()[:300]}")
                return False
            for args in (("checkout", "-q", "-f", "-B", self.rama, f"origin/{self.rama}"),
                         ("reset", "-q", "--hard", f"origin/{self.rama}")):
                r = self.git(*args)
                if r.returncode != 0:
                    log(f"git {args[0]} falló: {r.stderr.strip()[:300]}")
                    return False
            f = self.repo / ".board" / "tasks.yaml"
            try:
                texto = f.read_text(encoding="utf-8")
            except OSError as e:
                log(f"No puedo leer {f}: {e}")
                return False
            nuevo, estado = editar_tarea(texto, self.tarea, {"notes": notes}, dt.date.today().isoformat())
            if nuevo is None:
                log(f"La tarea {self.tarea} no está en {self.rama}: no publico en el tablero.")
                return False
            if estado == "hecho":
                log(f"{self.tarea} está en «hecho»: ya no la toco.")
                return True
            if nuevo == texto:
                return True
            if nuevo.count("- id:") != texto.count("- id:"):
                log("La edición de tasks.yaml no cuadra (cambia el número de tareas): no la publico.")
                return False
            f.write_text(nuevo, encoding="utf-8")
            r = self.git("commit", "-q", "-m", f"Vigilante de red: {self.tarea} · {resumen}", "--", ".board/tasks.yaml")
            if r.returncode != 0:
                log(f"git commit falló: {(r.stderr or r.stdout).strip()[:300]}")
                return False
            r = self.git("push", "-q", "origin", f"HEAD:{self.rama}")
            if r.returncode == 0:
                log(f"Tablero actualizado ({resumen}).")
                return True
            log(f"git push rechazado (intento {intento}): {r.stderr.strip()[:300]}")
            time.sleep(5 * intento)
        return False


def avisar_ntfy(cfg, titulo, mensaje, prioridad=3, tags=("satellite_antenna",), tarea=None):
    topic = cfg.get("ntfy_topic")
    if not topic:
        return False
    url_tablero = BOARD_URL + (f"#tarea={tarea}" if tarea else "")
    payload = {"topic": topic, "title": titulo, "message": mensaje[:1500], "priority": prioridad, "tags": list(tags),
               "click": url_tablero, "actions": [{"action": "view", "label": "Tablero", "url": url_tablero}]}
    headers = {"Content-Type": "application/json"}
    if cfg.get("ntfy_token"):
        headers["Authorization"] = f"Bearer {cfg['ntfy_token']}"
    for intento in range(3):
        try:
            req = urllib.request.Request(cfg.get("ntfy_server", "https://ntfy.sh").rstrip("/"),
                                         data=json.dumps(payload).encode(), method="POST", headers=headers)
            with urllib.request.urlopen(req, timeout=15) as r:
                log(f"Aviso ntfy enviado («{titulo}», HTTP {r.status}).")
                return True
        except Exception as e:  # noqa: BLE001 — el aviso nunca debe tumbar al vigilante
            log(f"ntfy falló (intento {intento + 1}): {e}")
            time.sleep(5 * (intento + 1))
    return False


# ---------------------------------------------------------------------------------------------- vigilante


class Vigilante:
    def __init__(self, args, cfg):
        self.args, self.cfg = args, cfg
        self.dir = Path(args.estado).expanduser()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.f_estado = self.dir / "estado.json"
        self.f_inc = self.dir / "incidencias.jsonl"
        self.f_stats = self.dir / "minutos.jsonl"
        self.lock = threading.Lock()
        self.lock_pub = threading.Lock()   # una publicación cada vez (aviso de inicio, bucle y final)
        self.parar = threading.Event()
        self.estado = self._cargar_estado()
        self.incidencias = self._cargar_incidencias()
        self._ajustar_contadores()
        self.iface = iface_por_mac(args.mac)
        if not self.iface:
            raise SystemExit(f"No encuentro ninguna interfaz con la MAC {args.mac}")
        # sin ruta por el cable, el router es el de la otra ruta por defecto (la wifi va al mismo router)
        self.gw = args.router or gateway_de(self.iface) or gateway_de()
        self.externos = args.ping
        self.det = Detector(self.externos, 1 / args.intervalo)
        destinos = ([self.gw] if self.gw else []) + self.externos
        self.pings = {d: Ping(d, self.iface, args.intervalo) for d in destinos}
        self.tablero = Tablero(args.repo, args.tarea, args.rama, cfg.get("gh_token"), dry=args.sin_publicar)
        self.dns_repartidos = []
        self.sin_ruta_n = 0       # comprobaciones seguidas sin ruta por el cable (con enlace)
        self.dns_ultimo = {}
        self.segundos = {"total": 0, "lan": 0, "internet": 0}
        self.segundos.update(self.estado.get("segundos", {}))

    # -- persistencia
    def _cargar_estado(self):
        try:
            e = json.loads(self.f_estado.read_text())
        except (OSError, ValueError):
            e = {}
        if "inicio" not in e:
            e["inicio"] = iso(ahora())
        e.setdefault("publicadas", 0)
        e.setdefault("avisadas", e["publicadas"])
        return e

    def _guardar_estado(self):
        with self.lock:
            self.estado["segundos"] = dict(self.segundos)
            self.estado["latido"] = iso(ahora())
            tmp = self.f_estado.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.estado, ensure_ascii=False, indent=1))
            tmp.replace(self.f_estado)

    def _cargar_incidencias(self):
        out = []
        try:
            for l in self.f_inc.read_text().splitlines():
                try:
                    out.append(json.loads(l))
                except ValueError:
                    pass
        except OSError:
            pass
        return out

    @staticmethod
    def _momento(i):
        """Cuándo se registró una incidencia (las antiguas no lo guardan: su fin o, si no, su inicio)."""
        try:
            return dt.datetime.fromisoformat(i.get("registrada") or i.get("fin") or i["inicio"])
        except (KeyError, TypeError, ValueError):
            return None

    def _ajustar_contadores(self):
        """«publicadas» y «avisadas» son posiciones en incidencias.jsonl. Si el fichero se ha recortado a mano, pueden
        pasar del total y entonces no se publicaría nada nuevo: se recalculan con la hora de la última publicación."""
        n = len(self.incidencias)
        for clave, cuando in (("publicadas", "ultima_publicacion"), ("avisadas", "ultimo_aviso")):
            if self.estado.get(clave, 0) <= n:
                continue
            ref = self.estado.get(cuando) or self.estado.get("ultima_publicacion")
            k = n
            try:
                ref = dt.datetime.fromisoformat(ref)
                k = 0
                for pos, i in enumerate(self.incidencias):
                    m = self._momento(i)
                    if m is not None and m <= ref:
                        k = pos + 1
            except (TypeError, ValueError):   # sin fecha o rota: se da todo por publicado antes que repetir
                k = n
            log(f"«{clave}» ({self.estado[clave]}) pasaba del total de incidencias ({n}): lo dejo en {k}")
            self.estado[clave] = k

    def registrar(self, lista):
        for i in lista:
            with self.lock:
                conds = self.estado.setdefault("condiciones", [])
                if i.get("quita"):   # «quita» va antes: un cambio 100 → 10 Mb/s quita la vieja y pone la nueva
                    conds[:] = [c for c in conds if not c.startswith(i["quita"])]
                if i.get("clave"):
                    if i["clave"] in conds:   # ya avisada antes de un reinicio y sigue igual
                        log(f"(sigue igual, ya avisado) {i['detalle']}")
                        continue
                    conds.append(i["clave"])
                i["n"] = max([len(self.incidencias)] + [x.get("n", 0) for x in self.incidencias]) + 1
                i["registrada"] = iso(ahora())
                self.incidencias.append(i)
                with self.f_inc.open("a") as f:
                    f.write(json.dumps(i, ensure_ascii=False) + "\n")
            log(f"INCIDENCIA [{i['gravedad']}] {i['tipo']}: {i['detalle']}")

    def olvidar(self, prefijo):
        """Quita en silencio condiciones que ya no se dan (p. ej. tras un reinicio, el DNS ya responde)."""
        with self.lock:
            conds = self.estado.get("condiciones", [])
            conds[:] = [c for c in conds if not c.startswith(prefijo)]

    # -- tiempo
    @property
    def inicio(self):
        return dt.datetime.fromisoformat(self.estado["inicio"])

    @property
    def fin(self):
        return self.inicio + dt.timedelta(seconds=self.args.duracion)

    # -- hilos
    def hilo(self, nombre, fn):
        def envoltura():
            while not self.parar.is_set():
                try:
                    fn()
                    return
                except Exception as e:  # noqa: BLE001 — un fallo en un hilo no debe dejar al vigilante ciego
                    log(f"El hilo {nombre} falló: {e!r}; lo relanzo en 10 s")
                    self.parar.wait(10)
        t = threading.Thread(target=envoltura, name=nombre, daemon=True)
        t.start()
        return t

    def bucle_principal(self):
        """Cada 0,2 s: enlace, pings, suspensión. Cada minuto: estadística. Cada 30 s: contadores e identidad."""
        mono0, boot0 = time.monotonic(), boottime()
        prox_min = time.monotonic() + 60
        prox_30 = time.monotonic()
        seg_prev = time.monotonic()
        ecos_prev = ecos_recibidos()
        perturbado = -1e9   # último instante con corte, caída de cable o periodo de gracia
        while not self.parar.is_set():
            self.parar.wait(0.2)
            reloj, cuando = time.monotonic(), ahora()
            # suspensión: el reloj de arranque avanza y el monotónico no
            salto = (boottime() - boot0) - (reloj - mono0)
            if salto > 5:
                self.registrar([inc("suspendido", "baja", cuando - dt.timedelta(seconds=salto),
                                    f"El portátil estuvo suspendido {duracion(salto)}: ese rato no se vigiló.", fin=cuando)])
                mono0, boot0 = reloj, boottime()
                for p in self.pings.values():
                    p.reiniciar_reloj()
                self.det.corte.clear()
                self.det.gracia_hasta = reloj + self.det.GRACIA
                perturbado = reloj
                for p in self.pings.values():
                    p.recoger()
                continue
            enlace = estado_enlace(self.iface)
            nuevas = self.det.ver_enlace(enlace, cuando, reloj)
            if enlace["carrier"] == 1 and (enlace["speed"] or 0) >= 1000:
                self.olvidar("velocidad:")
            sin_resp = {d: p.sin_respuesta() for d, p in self.pings.items()}
            ecos = ecos_recibidos()
            delta_ecos = (ecos - ecos_prev) if (ecos is not None and ecos_prev is not None and ecos >= ecos_prev) else 0
            ecos_prev = ecos
            nuevas += self.det.ver_pings(self.gw, sin_resp, cuando, reloj, delta_ecos)
            nuevas += self.det.avisos_en_curso(reloj, cuando)
            with self.lock:   # lo que resultó ser ARP flux no cuenta como tiempo sin red
                for i in nuevas:
                    if i["tipo"] == "arp_flux":
                        self.segundos["lan"] = max(0, self.segundos["lan"] - int(i["duracion_s"]))
                        self.segundos["internet"] = max(0, self.segundos["internet"] - int(i["duracion_s"]))
            self.registrar(nuevas)
            if self.det.corte or nuevas or reloj < self.det.gracia_hasta:
                perturbado = reloj
            # contabilidad de disponibilidad (por segundos)
            if reloj - seg_prev >= 1:
                seg_prev = reloj
                cortes = self.det.cortes_en_curso(reloj)
                with self.lock:
                    self.segundos["total"] += 1
                    if "lan" in cortes or "enlace" in self.det.corte:
                        self.segundos["lan"] += 1
                    if "lan" in cortes or "internet" in cortes or "enlace" in self.det.corte:
                        self.segundos["internet"] += 1
            if reloj >= prox_30:
                prox_30 = reloj + 30
                self.registrar(self.det.ver_contadores(contadores(self.iface), cuando))
                tiene_ruta = ruta_por(self.iface)
                # al desenchufar, NetworkManager quita la ruta: solo cuenta si falta con el cable conectado dos veces
                enlace_ok = "enlace" not in self.det.corte and reloj >= self.det.gracia_hasta
                self.sin_ruta_n = self.sin_ruta_n + 1 if (tiene_ruta is False and enlace_ok) else 0
                if self.sin_ruta_n >= 2 and not self.det.sin_ruta:
                    self.registrar(self.det.ver_ruta(False, cuando, conexion_de(self.iface)))
                    for c in list(self.estado.get("condiciones", [])):   # los DNS de internet: no se sabe
                        if c.startswith("dns:") and not es_local(c[4:]):
                            self.olvidar(c)
                            self.det.dns_estado.pop(c[4:], None)
                elif tiene_ruta:
                    if self.det.sin_ruta:
                        for p in self.pings.values():   # que las pérdidas de cuando no había ruta no abran un corte
                            p.reiniciar_reloj()
                    self.registrar(self.det.ver_ruta(True, cuando))
                    self.olvidar("sin_ruta")
                gw = self.args.router or gateway_de(self.iface) or self.gw or gateway_de()
                if gw and gw != self.gw:   # tras reiniciar, el DHCP puede no haber dado ruta todavía
                    log(f"Router: {self.gw} → {gw}")
                    if self.gw in self.pings:
                        self.pings.pop(self.gw).detener()
                    self.registrar(self.det._soltar_lan())   # un corte ya terminado no se pierde
                    self.gw = gw
                    self.pings[gw] = Ping(gw, self.iface, self.args.intervalo)
                    self.hilo(f"ping {gw}", self.pings[gw].bucle)
                self.registrar(self.det.ver_identidad(gw, mac_de(gw, self.iface) if gw else None, ip_de(self.iface), cuando))
            if reloj >= prox_min:
                prox_min = reloj + 60
                datos = {d: p.recoger() for d, p in self.pings.items()}
                en_corte = reloj - perturbado < 70
                self.registrar(self.det.ver_minuto(self.gw, datos, cuando, en_corte))
                fila = {"t": iso(cuando)}
                for d, m in datos.items():
                    fila[d] = {"ok": m["ok"], "perdidos": m["perdidos"],
                               "p50": percentil(m["rtts"], 50), "p99": percentil(m["rtts"], 99),
                               "max": max(m["rtts"]) if m["rtts"] else None}
                with self.f_stats.open("a") as f:
                    f.write(json.dumps(fila) + "\n")
                self._guardar_estado()
            if cuando >= self.fin:
                self.parar.set()

    def bucle_dns(self):
        while not self.parar.is_set():
            self.dns_repartidos = dns_de(self.iface) or self.dns_repartidos
            servidores = list(dict.fromkeys(self.dns_repartidos + self.args.dns))
            # un DNS avisado como caído que el router ya no reparte (lo han quitado del DHCP): se da por resuelto
            for c in list(self.estado.get("condiciones", [])):
                if c.startswith("dns:") and c[4:] not in servidores:
                    self.det.dns_estado.pop(c[4:], None)
                    self.registrar([inc("dns_recuperado", "baja", ahora(),
                                        f"El router ya no reparte el DNS {c[4:]}: deja de vigilarse.", quita=c)])
                    self.olvidar(c)
            res = {s: consulta_dns(s, dispositivo=self.iface) for s in servidores}
            self.dns_ultimo = res
            for srv, ms in res.items():
                if ms is not None:
                    self.olvidar(f"dns:{srv}")
            en_corte = bool(self.det.corte)
            self.registrar(self.det.ver_dns(res, self.dns_repartidos, ahora(), en_corte))
            self.parar.wait(10)

    def bucle_kernel(self):
        cmd = ["journalctl", "-k", "-f", "-n", "0", "-o", "short-iso", "--no-pager"]
        try:
            pci = Path(f"/sys/class/net/{self.iface}/device").resolve().name
        except OSError:
            pci = None
        try:
            driver = Path(f"/sys/class/net/{self.iface}/device/driver").resolve().name
        except OSError:
            driver = None
        marcas = [m for m in (self.iface, pci, driver) if m]
        avisado = False
        vistos = {}   # mensaje normalizado -> última vez (para no repetir el mismo aviso en ráfaga)
        while not self.parar.is_set():
            t0 = time.monotonic()
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
            try:
                with p.stdout:
                    for l in p.stdout:
                        if self.parar.is_set():
                            break
                        if RE_KERNEL.search(l) and any(m in l for m in marcas):
                            grave = bool(RE_KERNEL_GRAVE.search(l))
                            msg = l.split(": ", 1)[-1].strip()
                            clave = re.sub(r"\d+", "#", msg)
                            if time.monotonic() - vistos.get(clave, -1e9) < 300:
                                continue
                            vistos[clave] = time.monotonic()
                            if grave or "NIC Link is" not in l:   # las caídas de enlace ya las ve sysfs
                                self.registrar([inc("kernel", "alta" if grave else "baja", ahora(),
                                                    "Kernel: " + msg[:300])])
            finally:
                if p.poll() is None:
                    p.kill()
                err = (p.stderr.read() or "").strip()
                p.stderr.close()
                p.wait()
            if time.monotonic() - t0 < 5 and not self.parar.is_set() and not avisado:
                avisado = True
                self.registrar([inc("vigilante", "baja", ahora(),
                                    f"No puedo leer el log del kernel ({err[:150] or 'journalctl sale enseguida'}): "
                                    "no veré cuelgues ni resets de la tarjeta.")])
            self.parar.wait(30)

    # -- publicación
    def notes(self, final=False):
        e = estado_enlace(self.iface)
        with self.lock:
            incs = list(self.incidencias)
            seg = dict(self.segundos)
        ahora_ = ahora()
        dia = min(7, (ahora_ - self.inicio).days + 1)
        total = max(seg["total"], 1)
        disp_lan = 100 * (1 - seg["lan"] / total)
        disp_int = 100 * (1 - seg["internet"] / total)
        reales = [i for i in incs if i["tipo"] not in ("suspendido", "dns_recuperado", "vigilante", "arp_flux")]
        cuenta = collections.Counter(i["tipo"] for i in reales)
        cab = "INFORME FINAL del vigilante de red" if final else "Vigilante de red en marcha"
        out = [f"{cab} · portátil, cable {self.iface} · actualizado {hora(ahora_)}",
               f"Semana: del {self.inicio:%d/%m %H:%M} al {self.fin:%d/%m %H:%M}" + ("" if final else f" (día {dia} de 7)"),
               f"Enlace ahora: " + (f"{e['speed']} Mb/s {e['duplex']}" if e["carrier"] == 1 else "SIN ENLACE")
               + (" ⚠ debería ser 1000 Mb/s" if e["carrier"] == 1 and e["speed"] and e["speed"] < 1000 else ""),
               f"Disponibilidad: router {disp_lan:.3f} % · internet {disp_int:.3f} % ({duracion(seg['total'])} vigilados)".replace(".", ","),
               ""]
        mal = [s for s, ms in self.dns_ultimo.items() if ms is None]
        if mal:
            out.append("DNS sin respuesta ahora: " + ", ".join(mal)
                       + (f" (el router reparte por DHCP: {', '.join(self.dns_repartidos)})" if self.dns_repartidos else ""))
        if cuenta:
            out.append(f"Incidencias: {len(reales)} — " + ", ".join(f"{NOMBRES.get(t, t)}: {n}" for t, n in cuenta.most_common()))
        else:
            out.append("Sin incidencias de red por ahora.")
        cortes = [i for i in reales if i["tipo"] in ("corte_lan", "corte_internet", "enlace_caido")]
        if cortes:
            por_hora = collections.Counter(dt.datetime.fromisoformat(i["inicio"]).hour for i in cortes)
            out.append("Horas con más cortes: " + ", ".join(f"{h:02d}h ({n})" for h, n in por_hora.most_common(3)))
        diag = diagnostico(incs, e)   # todas: necesita los «DNS recuperado»
        if diag:
            out += ["", "Lo que apuntan los datos:"] + [f"• {d}" for d in diag]
        ult = [i for i in incs if i["tipo"] != "dns_recuperado"][-12:]
        if ult:
            out += ["", "Últimas incidencias (la más reciente arriba):"]
            for i in reversed(ult):
                out.append(f"- {hora(i['inicio'])} · {i['gravedad'].upper()} · {i['detalle']}")
        out += ["", f"Datos completos en el portátil: {self.dir} (incidencias.jsonl, minutos.jsonl"
                + (", informe-final.md)" if final else ")")]
        txt = "\n".join(out)
        return txt[:6000]

    def publicar(self, motivo, prioridad=3, final=False, tablero=True, siempre=False):
        """Reescribe `notes` en el tablero y avisa por ntfy de las incidencias aún no avisadas.
        Tablero y ntfy llevan cada uno su contador: si uno falla, al reintentar no se repite el otro.
        Sin incidencias nuevas solo avisa al móvil si `siempre` (inicio, parte diario, informe final).
        Devuelve (tablero_ok, ntfy_ok)."""
        with self.lock_pub:
            with self.lock:
                hasta = len(self.incidencias)
                nuevas = self.incidencias[self.estado["avisadas"]:]
            ok = True
            if tablero:
                ok = self.tablero.publicar(self.notes(final=final), motivo)
                if ok:
                    with self.lock:
                        self.estado["publicadas"] = hasta
                        self.estado["ultima_publicacion"] = iso(ahora())
            nuevas = [i for i in nuevas if i["tipo"] != "dns_recuperado"] or nuevas
            if nuevas:
                cuerpo = "\n".join(f"{hora(i['inicio'])} [{i['gravedad']}] {i['detalle']}" for i in nuevas[-8:])
                if len(nuevas) > 8:
                    cuerpo = f"(+{len(nuevas) - 8} más en el tablero)\n" + cuerpo
            else:
                cuerpo = self.notes(final=final).split("\n\n")[0]
            if not ok and not self.args.sin_publicar:
                cuerpo += "\n(No he podido actualizar el tablero; lo reintento.)"
            titulo = "Vigilante de red: informe final" if final else f"Red: {motivo}"
            avisado = (not self.cfg.get("ntfy_topic") or not (nuevas or siempre)
                       or avisar_ntfy(self.cfg, titulo, cuerpo, prioridad, tarea=f"dhexen/test:{self.args.tarea}"))
            if avisado:
                with self.lock:
                    self.estado["avisadas"] = hasta
                    self.estado["ultimo_aviso"] = iso(ahora())
            self._guardar_estado()
            return ok, avisado

    def bucle_publicar(self):
        """Agrupa: publica 60 s después de la primera incidencia sin publicar (para juntar las que van seguidas).
        Si hay alguna alta, enseguida; si la peor es media, como mucho cada 10 min; si solo hay bajas, cada hora.
        Si falla el tablero o ntfy, reintenta solo esa parte, con esperas crecientes (hasta 1 h).
        Además, un parte diario a las 21:00 aunque no haya nada."""
        ultima = 0.0
        espera = {"tablero": 0.0, "ntfy": 0.0}     # no reintentar antes de...
        fallos = {"tablero": 0, "ntfy": 0}

        def anotar(parte, bien):
            fallos[parte] = 0 if bien else fallos[parte] + 1
            espera[parte] = 0.0 if bien else time.monotonic() + min(3600, 60 * 2 ** (fallos[parte] - 1))

        while not self.parar.is_set():
            self.parar.wait(10)
            with self.lock:
                pend_t = [i for i in self.incidencias[self.estado["publicadas"]:] if i["tipo"] != "dns_recuperado"]
                pend_n = [i for i in self.incidencias[self.estado["avisadas"]:] if i["tipo"] != "dns_recuperado"]
                parte_hecho = self.estado.get("parte")
            hoy, mono = ahora(), time.monotonic()
            if hoy.hour == 21 and parte_hecho != hoy.date().isoformat() and mono >= espera["tablero"]:
                ok_t, ok_n = self.publicar("parte diario", 2, siempre=True)
                anotar("tablero", ok_t)
                anotar("ntfy", ok_n)
                if ok_t:
                    with self.lock:
                        self.estado["parte"] = hoy.date().isoformat()
                    ultima = mono
                continue
            pend = pend_t or pend_n
            if not pend:
                continue
            edad = (hoy - dt.datetime.fromisoformat(pend[0]["inicio"])).total_seconds()
            grav = max((i["gravedad"] for i in pend), key=GRAVEDADES.index)
            if edad < 60 or mono - ultima < {"alta": 0, "media": 600, "baja": 3600}[grav]:
                continue
            tipos = collections.Counter(NOMBRES.get(i["tipo"], i["tipo"]) for i in pend)
            motivo = ", ".join(f"{t.lower()} ({n})" if n > 1 else t.lower() for t, n in tipos.most_common(3))
            prio = {"alta": 4, "media": 3, "baja": 2}[grav]
            if pend_t and mono >= espera["tablero"]:
                ok_t, ok_n = self.publicar(motivo, prio)
                anotar("tablero", ok_t)
                anotar("ntfy", ok_n)
                ultima = mono
            elif not pend_t and pend_n and mono >= espera["ntfy"]:
                _, ok_n = self.publicar(motivo, prio, tablero=False)   # el tablero ya está al día
                anotar("ntfy", ok_n)

    def informe_final(self):
        with self.lock:
            incs = list(self.incidencias)
        e = estado_enlace(self.iface)
        lineas = ["# Informe final del vigilante de red", "", self.notes(final=True), "", "## Todas las incidencias", "",
                  "| # | Inicio | Duración | Gravedad | Tipo | Detalle |", "|---|---|---|---|---|---|"]
        for i in incs:
            d = duracion(i["duracion_s"]) if i.get("duracion_s") else ""
            lineas.append(f"| {i.get('n', '')} | {hora(i['inicio'])} | {d} | {i['gravedad']} | {NOMBRES.get(i['tipo'], i['tipo'])} "
                          f"| {i['detalle'].replace('|', '/')} |")
        lineas += ["", "## Diagnóstico", ""] + [f"- {d}" for d in diagnostico(incs, e)]
        (self.dir / "informe-final.md").write_text("\n".join(lineas) + "\n")

    def ejecutar(self):
        if self.estado.get("finalizado"):
            log(f"La semana de vigilancia ya terminó ({self.estado['finalizado']}). No hago nada.")
            return
        if ahora() >= self.fin:
            self.terminar()
            return
        if self.estado.get("latido"):
            parado = (ahora() - dt.datetime.fromisoformat(self.estado["latido"])).total_seconds()
            if parado > 180:
                self.registrar([inc("vigilante", "baja", dt.datetime.fromisoformat(self.estado["latido"]),
                                    f"El vigilante estuvo parado {duracion(parado)} (portátil apagado o reiniciado): "
                                    "ese rato no se vigiló.", fin=ahora())])
        log(f"Vigilando {self.iface} (router {self.gw}, externos {', '.join(self.externos)}) hasta {self.fin:%d/%m %H:%M}")
        self._guardar_estado()
        for d, p in self.pings.items():
            self.hilo(f"ping {d}", p.bucle)
        self.hilo("dns", self.bucle_dns)
        self.hilo("kernel", self.bucle_kernel)
        self.hilo("publicar", self.bucle_publicar)
        if not self.estado.get("arrancado"):
            with self.lock:
                self.estado["arrancado"] = iso(ahora())
            self.hilo("aviso-inicio", self._aviso_inicio)
        try:
            self.hilo("principal", self.bucle_principal).join()
        finally:
            for p in self.pings.values():
                p.detener()
        if ahora() >= self.fin:
            self.terminar()
        else:
            self._guardar_estado()

    def _aviso_inicio(self):
        self.parar.wait(40)   # deja que salgan las primeras incidencias (enlace lento, DNS caído)
        if not self.parar.is_set():
            self.publicar("vigilante en marcha", 3, siempre=True)

    def terminar(self):
        self.parar.set()
        self.informe_final()
        for intento in range(10):   # el informe final importa: reintenta unos minutos si la red falla justo ahora
            ok_t, _ = self.publicar("informe final", 4, final=True, siempre=True)
            if ok_t:
                break
            time.sleep(60)
        with self.lock:
            self.estado["finalizado"] = iso(ahora())
        self._guardar_estado()
        log("Semana terminada: informe final escrito y publicado.")


def diagnostico(incs, enlace):
    c = collections.Counter(i["tipo"] for i in incs)
    out, resuelto = [], []

    def ultimo(tipo):
        ts = [i["inicio"] for i in incs if i["tipo"] == tipo]
        return f" (el último, {hora(max(ts))})" if ts else ""

    lento_ahora = bool(enlace and enlace.get("carrier") == 1 and 0 < (enlace.get("speed") or 1000) < 1000)
    # DNS: cuenta solo si su última noticia es que falla (no si se recuperó o el router dejó de repartirlo)
    dns = {}
    for i in incs:
        if i["tipo"] == "dns_caido":   # las antiguas no guardan la clave: la IP va en el texto
            m = re.search(r"DNS (\S+) no responde", i["detalle"])
            dns[i.get("clave") or ("dns:" + m.group(1) if m else "dns:?")] = True
        elif i["tipo"] == "dns_recuperado" and i.get("quita"):
            for k in dns:
                if k == i["quita"]:
                    dns[k] = False
    dns_mal = [k for k, v in dns.items() if v]
    va_a_1000 = bool(enlace and enlace.get("carrier") == 1 and (enlace.get("speed") or 0) >= 1000)
    if c["enlace_lento"] and va_a_1000:
        resuelto.append("el enlace a menos de 1 Gb/s (ahora va a 1000 Mb/s)")
    if dns and not dns_mal:
        resuelto.append("el DNS que no respondía")
    if lento_ahora:
        out.append("El cable del portátil va a 100 Mb/s en una red gigabit: cambia el cable (que sea Cat5e/Cat6 de 8 hilos) "
                   "y prueba otro puerto del switch. Mira también a qué velocidad van los otros PCs y el cable switch-router "
                   "(luces del switch, o en Windows: Estado de Ethernet → Velocidad): un tramo a 100 Mb/s o con errores "
                   "da cortes raros.")
    if c["enlace_caido"] or c["enlace_renegociado"]:
        out.append("El enlace físico se cae o renegocia" + ultimo("enlace_caido" if c["enlace_caido"] else "enlace_renegociado")
                   + ": cable, conector o puerto del switch. Prueba cambiando cable y puerto. Si coincide con cuando tocaste "
                   "el cable, no cuenta.")
    if c["errores_tarjeta"]:
        out.append("Hay errores en la tarjeta (CRC/alineación): típico de cable dañado o interferencias.")
    if dns_mal:
        out.append("Un DNS que reparte el router no responde: quítalo de la configuración DHCP del router (o pon un DNS que funcione, "
                   "p. ej. 9.9.9.9 u 8.8.8.8; el 1.1.1.1 lo intercepta el router). Con un DNS principal muerto cada nombre nuevo tarda segundos o falla, y las apps que "
                   "reconectan (juegos, Teams) pueden dar error mientras otras con conexión abierta (Discord) siguen.")
    if c["corte_lan"]:
        con_int = sum(1 for i in incs if i["tipo"] == "corte_lan" and "internet también" in i["detalle"])
        out.append(f"{c['corte_lan']} cortes hasta el router con el cable conectado ({con_int} con internet también caído)"
                   f"{ultimo('corte_lan')}: "
                   "fallo del switch o del router en la parte LAN. Prueba conectar el PC directo al router para descartar el switch.")
    if c["corte_internet"]:
        out.append(f"{c['corte_internet']} cortes de internet con el router respondiendo{ultimo('corte_internet')}: "
                   "router/ONT u operador. "
                   "Mira el registro del router a esas horas y, si se repite, díselo al operador con las horas.")
    if c["router_cambiado"]:
        out.append("Ha cambiado la MAC del router: hay otro equipo con la IP del router (conflicto de IP o un segundo router).")
    if c["perdidas_lan"] or c["latencia_lan"]:
        out.append("Pérdidas o latencia sueltas hasta el router: switch saturado o defectuoso, o el router sobrecargado.")
    if c["arp_flux"]:
        out.append("El router manda a veces lo del cable del portátil a su wifi (ARP flux): el portátil tiene cable y wifi en la "
                   "misma red y el cable no tiene ruta a la red local. No afecta a los otros PCs; para el portátil, mejor "
                   "apagar la wifi mientras esté con cable.")
    if c["latencia_internet"] or c["perdidas_internet"]:
        out.append("Picos de latencia o pérdidas hacia internet con la LAN bien: saturación de la línea (bufferbloat) u operador.")
    if resuelto:
        out.append("Ya resuelto: " + " y ".join(resuelto) + ".")
    return out


# ---------------------------------------------------------------------------------------------- main


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--mac", default="48:ba:4e:ef:5a:aa", help="MAC de la tarjeta cableada a vigilar")
    ap.add_argument("--duracion", type=parse_duracion, default=parse_duracion("7d"), help="cuánto vigilar (7d)")
    ap.add_argument("--router", help="IP del router (por defecto la puerta de enlace de la interfaz)")
    ap.add_argument("--ping", nargs="+", default=["8.8.8.8", "9.9.9.9"],
                    help="destinos externos (1.1.1.1 no sirve: en esta red lo contesta el propio router)")
    ap.add_argument("--dns", nargs="*", default=["9.9.9.9"], help="DNS extra a vigilar además de los del DHCP")
    ap.add_argument("--intervalo", type=float, default=0.2, help="segundos entre pings (mínimo 0,2 sin root)")
    ap.add_argument("--estado", default="~/.local/state/vigilante-red", help="carpeta de datos")
    ap.add_argument("--repo", default="~/.local/share/vigilante-red/repo", help="clon dedicado de dhexen/test")
    ap.add_argument("--tarea", default="T-005")
    ap.add_argument("--rama", default="main")
    ap.add_argument("--config", default="~/.config/vigilante-red/config.json",
                    help="JSON con ntfy_topic, ntfy_token (opcional) y gh_token (opcional)")
    ap.add_argument("--sin-publicar", action="store_true", help="no toca el tablero (solo log); ntfy sí si hay tema")
    ap.add_argument("--probar-aviso", action="store_true", help="manda un aviso de prueba por ntfy y sale")
    args = ap.parse_args(argv)
    args.repo = str(Path(args.repo).expanduser())
    try:
        cfg = json.loads(Path(args.config).expanduser().read_text())
    except (OSError, ValueError):
        cfg = {}
    if args.probar_aviso:
        ok = avisar_ntfy(cfg, "Vigilante de red: prueba", "Si ves esto, los avisos del vigilante llegan bien.",
                         3, tarea=f"dhexen/test:{args.tarea}")
        sys.exit(0 if ok else 1)
    v = Vigilante(args, cfg)
    signal.signal(signal.SIGTERM, lambda *_: v.parar.set())
    signal.signal(signal.SIGINT, lambda *_: v.parar.set())
    v.ejecutar()


if __name__ == "__main__":
    main()
