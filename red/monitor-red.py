#!/usr/bin/env python3
"""Monitor de micro cortes de red para el portátil Linux (solo biblioteca estándar + ping/ip/ethtool).

  monitor-red.py capturar [-d 2h] [--mac 48:ba:4e:ef:5a:aa] [-o carpeta]   mide y guarda CSV
  monitor-red.py informe  <carpeta>                                        genera informe.md

Qué mide, cada segundo salvo que se diga:
  - ping (1/s) a: puerta de enlace, 1.1.1.1, 8.8.8.8 (y los que añadas con --ping)
  - estado del enlace (carrier, velocidad, dúplex) y contadores de errores de la tarjeta
  - DNS (cada 5 s) al DNS del sistema, al router y a 1.1.1.1
  - conexión TCP/443 (cada 5 s) a Discord, Teams, Steam... (--tcp host:puerto para más)
  - al detectar un corte: traza con mtr/traceroute y mensajes del kernel al final
"""
import argparse, csv, os, re, socket, statistics, struct, subprocess, sys, threading, time
from datetime import datetime

MAC_DEFECTO = "48:ba:4e:ef:5a:aa"
PING_EXTERNOS = ["1.1.1.1", "8.8.8.8"]
TCP_DEFECTO = ["discord.com:443", "teams.microsoft.com:443", "gateway.discord.gg:443",
               "steamcommunity.com:443", "1.1.1.1:443"]
DNS_NOMBRES = ["discord.com", "teams.microsoft.com", "google.com"]
CONTADORES = ["rx_errors", "tx_errors", "rx_dropped", "tx_dropped", "rx_crc_errors", "rx_missed_errors",
              "rx_fifo_errors", "tx_carrier_errors", "collisions", "rx_length_errors", "rx_frame_errors"]
ETHTOOL_CLAVES = re.compile(r"(err|drop|crc|miss|fifo|pause|collis|carrier|align|fragment|jabber|undersize|oversize|timeout|reset)", re.I)


def ahora():
    return time.time()


def fmt(ts):
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


def fmt_full(ts):
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def leer(path, defecto=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return defecto


def parse_dur(s):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([smhd]?)", s.strip())
    if not m:
        sys.exit(f"Duración no válida: {s} (ejemplos: 90s, 30m, 2h, 1d)")
    return float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


# ------------------------------------------------------------------ captura
def buscar_iface(mac):
    for n in sorted(os.listdir("/sys/class/net")):
        if leer(f"/sys/class/net/{n}/address").lower() == mac.lower():
            return n, True
    out = subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True).stdout
    m = re.search(r"dev (\S+)", out)
    return (m.group(1) if m else None), False


def puerta_enlace(iface):
    out = subprocess.run(["ip", "route", "show", "default", "dev", iface], capture_output=True, text=True).stdout
    m = re.search(r"via (\S+)", out)
    if not m:
        out = subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True).stdout
        m = re.search(r"via (\S+)", out)
    return m.group(1) if m else None


def dns_sistema():
    for l in leer("/etc/resolv.conf").splitlines():
        if l.startswith("nameserver"):
            ip = l.split()[1]
            if ":" not in ip and not ip.startswith("127."):
                return ip
    return None


class Captura:
    def __init__(self, a):
        self.a = a
        self.parar = threading.Event()
        self.lock = threading.Lock()
        self.ficheros = {}
        self.ult_fallo = 0.0
        self.t0 = ahora()
        os.makedirs(a.salida, exist_ok=True)

    def csv(self, nombre, cabecera):
        f = open(os.path.join(self.a.salida, nombre), "w", newline="", buffering=1)
        w = csv.writer(f)
        w.writerow(cabecera)
        self.ficheros[nombre] = (f, w)

    def fila(self, nombre, *vals):
        f, w = self.ficheros[nombre]
        with self.lock:
            w.writerow(vals)

    # --- ping continuo: un proceso ping por destino, con marca de tiempo (-D) y avisos de pérdida (-O)
    def hilo_ping(self, nombre, ip, intervalo=1.0):
        cmd = ["ping", "-n", "-D", "-O", "-i", str(intervalo), "-W", "1", ip]
        if self.a.iface_ok:
            cmd[1:1] = ["-I", self.a.iface]
        while not self.parar.is_set():
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
            self.procs.append(p)
            for l in p.stdout:
                m = re.match(r"\[(\d+\.\d+)\] .*icmp_seq=(\d+) .*time=([\d.]+) ms", l)
                if m:
                    self.fila("ping.csv", m.group(1), nombre, ip, m.group(2), m.group(3))
                    continue
                m = re.match(r"\[(\d+\.\d+)\] no answer yet for icmp_seq=(\d+)", l)
                if m:
                    self.fila("ping.csv", m.group(1), nombre, ip, m.group(2), "")
                    self.ult_fallo = ahora()
                    self.fallo_en(nombre, ip)
                    continue
                if "Network is unreachable" in l or "sendmsg" in l or "Destination" in l:
                    self.fila("ping.csv", f"{ahora():.6f}", nombre, ip, "", "")
                    self.ult_fallo = ahora()
            p.wait()
            if not self.parar.is_set():
                time.sleep(1)  # ping murió (p.ej. red caída del todo): reintenta

    def fallo_en(self, nombre, ip):
        """Dispara (como mucho 1 vez cada 60 s) una traza cuando falla un destino externo."""
        if nombre == "puerta_enlace" or ahora() - self.ult_traza < 60:
            return
        self.ult_traza = ahora()
        threading.Thread(target=self.traza, args=(ip,), daemon=True).start()

    def traza(self, ip):
        ts = ahora()
        if subprocess.run(["which", "mtr"], capture_output=True).returncode == 0:
            cmd = ["mtr", "-n", "-r", "-w", "-c", "5", ip]
        elif subprocess.run(["which", "traceroute"], capture_output=True).returncode == 0:
            cmd = ["traceroute", "-n", "-w", "1", "-m", "10", ip]
        else:
            return
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
        except Exception as e:
            out = f"fallo: {e}"
        with self.lock:
            with open(os.path.join(self.a.salida, "trazas.txt"), "a") as f:
                f.write(f"=== {fmt_full(ts)}  {' '.join(cmd)}\n{out}\n")

    # --- enlace y contadores
    def hilo_enlace(self):
        ifc, base = self.a.iface, f"/sys/class/net/{self.a.iface}"
        last = None
        n = 0
        while not self.parar.is_set():
            ts = ahora()
            estado = (leer(f"{base}/carrier"), leer(f"{base}/operstate"), leer(f"{base}/speed"),
                      leer(f"{base}/duplex"), leer(f"{base}/carrier_changes"))
            cont = [leer(f"{base}/statistics/{c}", "") for c in CONTADORES]
            rxtx = [leer(f"{base}/statistics/{c}", "") for c in ("rx_packets", "tx_packets", "rx_bytes", "tx_bytes")]
            if estado != last or n % 10 == 0:
                self.fila("enlace.csv", f"{ts:.3f}", *estado, *cont, *rxtx)
                last = estado
            n += 1
            self.parar.wait(0.5)

    def hilo_ethtool(self):
        if subprocess.run(["which", "ethtool"], capture_output=True).returncode != 0:
            return
        while not self.parar.is_set():
            ts = ahora()
            try:
                out = subprocess.run(["ethtool", "-S", self.a.iface], capture_output=True, text=True, timeout=5).stdout
            except Exception:
                out = ""
            for l in out.splitlines():
                m = re.match(r"\s*(\S+):\s*(\d+)\s*$", l)
                if m and ETHTOOL_CLAVES.search(m.group(1)):
                    self.fila("ethtool.csv", f"{ts:.3f}", m.group(1), m.group(2))
            self.parar.wait(10)

    # --- DNS (consulta UDP mínima, sin caché del sistema)
    @staticmethod
    def consulta_dns(servidor, nombre, timeout=2.0):
        qid = os.urandom(2)
        q = qid + struct.pack(">HHHHH", 0x0100, 1, 0, 0, 0)
        q += b"".join(bytes([len(p)]) + p.encode() for p in nombre.split(".")) + b"\0" + struct.pack(">HH", 1, 1)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(timeout)
        t = time.monotonic()
        try:
            s.sendto(q, (servidor, 53))
            r, _ = s.recvfrom(1500)
            ms = (time.monotonic() - t) * 1000
            if r[:2] != qid:
                return "id_incorrecto", ""
            rcode = r[3] & 0xF
            return ("ok" if rcode == 0 else f"rcode{rcode}"), f"{ms:.1f}"
        except socket.timeout:
            return "timeout", ""
        except OSError as e:
            return f"error:{e.errno}", ""
        finally:
            s.close()

    def hilo_dns(self):
        servidores = [("sistema", dns_sistema()), ("router", self.a.gw), ("1.1.1.1", "1.1.1.1")]
        servidores = [(n, ip) for n, ip in servidores if ip]
        i = 0
        while not self.parar.is_set():
            nombre = DNS_NOMBRES[i % len(DNS_NOMBRES)]
            i += 1
            for etiqueta, ip in servidores:
                ts = ahora()
                est, ms = self.consulta_dns(ip, nombre)
                self.fila("dns.csv", f"{ts:.3f}", etiqueta, ip, nombre, est, ms)
            self.parar.wait(5)

    # --- TCP
    def hilo_tcp(self, destinos):
        while not self.parar.is_set():
            for d in destinos:
                host, port = d.rsplit(":", 1)
                ts = ahora()
                t = time.monotonic()
                try:
                    ip = socket.gethostbyname(host)
                except OSError:
                    self.fila("tcp.csv", f"{ts:.3f}", d, "", "dns_fallo", "")
                    continue
                try:
                    s = socket.create_connection((ip, int(port)), timeout=3)
                    ms = (time.monotonic() - t) * 1000
                    s.close()
                    self.fila("tcp.csv", f"{ts:.3f}", d, ip, "ok", f"{ms:.1f}")
                except socket.timeout:
                    self.fila("tcp.csv", f"{ts:.3f}", d, ip, "timeout", "")
                except OSError as e:
                    self.fila("tcp.csv", f"{ts:.3f}", d, ip, f"error:{e.errno}", "")
            self.parar.wait(5)

    def correr(self):
        a = self.a
        self.procs = []
        self.ult_traza = 0.0
        self.csv("ping.csv", ["ts", "destino", "ip", "seq", "rtt_ms"])
        self.csv("enlace.csv", ["ts", "carrier", "operstate", "speed", "duplex", "carrier_changes"] + CONTADORES +
                 ["rx_packets", "tx_packets", "rx_bytes", "tx_bytes"])
        self.csv("ethtool.csv", ["ts", "contador", "valor"])
        self.csv("dns.csv", ["ts", "servidor", "ip", "nombre", "estado", "ms"])
        self.csv("tcp.csv", ["ts", "destino", "ip", "estado", "ms"])
        hilos = []
        if a.gw:
            hilos.append(threading.Thread(target=self.hilo_ping, args=("puerta_enlace", a.gw)))
        for ip in PING_EXTERNOS + a.ping:
            hilos.append(threading.Thread(target=self.hilo_ping, args=(ip, ip)))
        hilos += [threading.Thread(target=self.hilo_enlace), threading.Thread(target=self.hilo_ethtool),
                  threading.Thread(target=self.hilo_dns),
                  threading.Thread(target=self.hilo_tcp, args=(TCP_DEFECTO + a.tcp,))]
        for h in hilos:
            h.daemon = True
            h.start()
        fin = self.t0 + a.duracion
        print(f"Capturando hasta las {fmt_full(fin)} (Ctrl-C para parar antes). Datos en {a.salida}")
        try:
            while ahora() < fin and not self.parar.is_set():
                time.sleep(1)
                if int(ahora() - self.t0) % 60 == 0:
                    print(f"  {fmt(ahora())}  llevo {int(ahora() - self.t0) // 60} min", flush=True)
        except KeyboardInterrupt:
            print("\nParando…")
        self.parar.set()
        for p in self.procs:
            try:
                p.terminate()
            except Exception:
                pass
        time.sleep(1.5)
        self.kernel_log()
        for f, _ in self.ficheros.values():
            f.close()

    def kernel_log(self):
        desde = datetime.fromtimestamp(self.t0).strftime("%Y-%m-%d %H:%M:%S")
        for cmd in (["journalctl", "-k", "--no-pager", "-o", "short-iso", "--since", desde],
                    ["dmesg", "--time-format", "iso"]):
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            except Exception:
                continue
            if r.returncode == 0 and r.stdout.strip():
                pat = re.compile(re.escape(self.a.iface) + r"|link is|NIC Link|carrier|e1000|igc|igb|r8169|tx timeout|reset", re.I)
                lineas = [l for l in r.stdout.splitlines() if pat.search(l)]
                with open(os.path.join(self.a.salida, "kernel.log"), "w") as f:
                    f.write("\n".join(lineas) + "\n")
                return
        with open(os.path.join(self.a.salida, "kernel.log"), "w") as f:
            f.write("(no se pudo leer el log del kernel: ejecuta con sudo o añade tu usuario al grupo systemd-journal)\n")


def cmd_capturar(a):
    iface, por_mac = buscar_iface(a.mac)
    if not iface:
        sys.exit("No encuentro ninguna interfaz de red.")
    if not por_mac:
        print(f"AVISO: no hay ninguna interfaz con la MAC {a.mac}; uso {iface} (la de la ruta por defecto).")
    a.iface, a.iface_ok = iface, True
    if leer(f"/sys/class/net/{iface}/operstate") == "down":
        print(f"AVISO: {iface} está caída ahora mismo.")
    a.gw = puerta_enlace(iface)
    a.duracion = parse_dur(a.duracion)
    a.salida = a.salida or os.path.join("captura-red", datetime.now().strftime("%Y%m%d-%H%M%S"))
    c = Captura(a)
    meta = {"inicio": c.t0, "iface": iface, "mac_pedida": a.mac, "iface_por_mac": por_mac, "gateway": a.gw or "",
            "duracion_s": a.duracion, "host": socket.gethostname(),
            "driver": os.path.basename(os.path.realpath(f"/sys/class/net/{iface}/device/driver")),
            "mac": leer(f"/sys/class/net/{iface}/address")}
    os.makedirs(a.salida, exist_ok=True)
    with open(os.path.join(a.salida, "meta.txt"), "w") as f:
        f.write("\n".join(f"{k}={v}" for k, v in meta.items()) + "\n")
        try:
            f.write("\n--- ethtool\n" + subprocess.run(["ethtool", iface], capture_output=True, text=True).stdout)
            f.write("\n--- ethtool -i\n" + subprocess.run(["ethtool", "-i", iface], capture_output=True, text=True).stdout)
            f.write("\n--- ethtool -a (pause)\n" + subprocess.run(["ethtool", "-a", iface], capture_output=True, text=True).stdout)
            f.write("\n--- ethtool --show-eee\n" + subprocess.run(["ethtool", "--show-eee", iface], capture_output=True, text=True).stdout)
        except FileNotFoundError:
            f.write("\n(ethtool no instalado: sudo apt install ethtool)\n")
        f.write("\n--- ip -s link\n" + subprocess.run(["ip", "-s", "link", "show", iface], capture_output=True, text=True).stdout)
    c.correr()
    print("Captura terminada. Generando informe…")
    cmd_informe(argparse.Namespace(carpeta=a.salida))


# ------------------------------------------------------------------ informe
def leer_csv(carpeta, nombre):
    try:
        with open(os.path.join(carpeta, nombre), newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def percentil(v, p):
    if not v:
        return 0.0
    v = sorted(v)
    return v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))]


def rachas_perdida(muestras):
    """muestras: [(ts, rtt|None)] ordenadas. Devuelve [(inicio, fin, nº perdidos)] de pérdidas consecutivas."""
    out, ini, n, ult = [], None, 0, None
    for ts, r in muestras:
        if r is None:
            if ini is None:
                ini = ts
            n += 1
            ult = ts
        elif ini is not None:
            out.append((ini, ult, n))
            ini, n = None, 0
    if ini is not None:
        out.append((ini, ult, n))
    return out


def cmd_informe(a):
    d = a.carpeta
    meta = dict(l.split("=", 1) for l in leer(os.path.join(d, "meta.txt")).splitlines() if "=" in l and not l.startswith("-"))
    ping = leer_csv(d, "ping.csv")
    if not ping:
        sys.exit(f"No hay datos de ping en {d}")
    por = {}
    for r in ping:
        try:
            ts = float(r["ts"])
        except ValueError:
            continue
        por.setdefault(r["destino"], []).append((ts, float(r["rtt_ms"]) if r["rtt_ms"] else None))
    for v in por.values():
        v.sort()
    t_ini = min(v[0][0] for v in por.values())
    t_fin = max(v[-1][0] for v in por.values())
    dur = t_fin - t_ini
    L = []
    w = L.append
    w(f"# Informe de red · {fmt_full(t_ini)} → {fmt_full(t_fin)} ({dur / 60:.1f} min)\n")
    w(f"- Equipo: `{meta.get('host', '?')}` · interfaz `{meta.get('iface', '?')}` (MAC `{meta.get('mac', '?')}`, driver `{meta.get('driver', '?')}`)")
    if meta.get("iface_por_mac") == "False":
        w(f"- ⚠️ La MAC pedida (`{meta.get('mac_pedida')}`) no se encontró; se midió con otra interfaz.")
    w(f"- Puerta de enlace: `{meta.get('gateway') or 'no detectada'}`\n")

    # ---- resumen ping
    w("## 1. Ping por destino\n")
    w("| Destino | Enviados | Perdidos | % pérdida | RTT mín | RTT med | p95 | p99 | RTT máx | Jitter | Cortes |")
    w("|---|---|---|---|---|---|---|---|---|---|---|")
    resumen, cortes = {}, {}
    for dest, v in por.items():
        rtts = [r for _, r in v if r is not None]
        perd = len(v) - len(rtts)
        jit = statistics.mean(abs(x - y) for x, y in zip(rtts, rtts[1:])) if len(rtts) > 1 else 0
        rc = rachas_perdida(v)
        cortes[dest] = rc
        resumen[dest] = dict(n=len(v), perd=perd, med=statistics.median(rtts) if rtts else 0, p99=percentil(rtts, 99), jit=jit)
        w(f"| {dest} | {len(v)} | {perd} | {100 * perd / max(1, len(v)):.2f}% | {min(rtts, default=0):.1f} | "
          f"{resumen[dest]['med']:.1f} | {percentil(rtts, 95):.1f} | {resumen[dest]['p99']:.1f} | {max(rtts, default=0):.1f} | "
          f"{jit:.2f} | {len(rc)} |")
    w("\n(RTT en ms. «Cortes» = rachas de pérdidas consecutivas; «jitter» = variación media entre pings seguidos.)\n")

    # ---- cortes y correlación
    gw_v = por.get("puerta_enlace")
    ext = [k for k in por if k != "puerta_enlace"]
    w("## 2. Cortes y picos de latencia\n")
    todos = sorted((ini, fin, n, dest) for dest, rc in cortes.items() for ini, fin, n in rc)
    cl_local = cl_ext_solo = cl_todos = 0
    if todos:
        w("| Hora | Destino | Paquetes perdidos | Duración aprox. | ¿Cae la puerta de enlace? | ¿Caen todos los externos? |")
        w("|---|---|---|---|---|---|")
        for ini, fin, n, dest in todos[:60]:
            gw_cae = bool(gw_v) and any(i - 2 <= fin and f + 2 >= ini for i, f, _ in cortes.get("puerta_enlace", []))
            ext_caen = sum(1 for e in ext if any(i - 2 <= fin and f + 2 >= ini for i, f, _ in cortes.get(e, [])))
            todos_ext = bool(ext) and ext_caen == len(ext)
            if dest == "puerta_enlace":
                cl_local += 1
            elif gw_cae:
                cl_local += 1
            else:
                cl_ext_solo += 1
            cl_todos += todos_ext
            w(f"| {fmt(ini)} | {dest} | {n} | {max(fin - ini, 1):.0f} s | {'**sí**' if gw_cae else 'no'} | {'sí' if todos_ext else f'{ext_caen}/{len(ext)}'} |")
        if len(todos) > 60:
            w(f"\n(… y {len(todos) - 60} más; ver ping.csv)")
    else:
        w("No hubo ninguna pérdida de ping en toda la captura.")
    w("")
    picos = []
    for dest, v in por.items():
        med = resumen[dest]["med"] or 0.5
        for ts, r in v:
            if r is not None and r > max(50, 10 * med):
                picos.append((ts, dest, r))
    if picos:
        w(f"**Picos de latencia** (>50 ms y >10× la mediana): {len(picos)}. Los 15 peores:\n")
        w("| Hora | Destino | RTT ms |\n|---|---|---|")
        for ts, dest, r in sorted(picos, key=lambda x: -x[2])[:15]:
            w(f"| {fmt(ts)} | {dest} | {r:.0f} |")
        w("")

    # ---- enlace
    w("## 3. Enlace físico y contadores de la tarjeta\n")
    en = leer_csv(d, "enlace.csv")
    eventos = []
    if en:
        prev = None
        for r in en:
            k = (r["carrier"], r["speed"], r["duplex"])
            if prev and k != prev:
                eventos.append((float(r["ts"]), prev, k))
            prev = k
        cc = [int(r["carrier_changes"]) for r in en if r["carrier_changes"].isdigit()]
        if eventos:
            w("**Cambios de enlace detectados:**\n\n| Hora | Antes (carrier/velocidad/dúplex) | Después |\n|---|---|---|")
            for ts, p, n in eventos:
                w(f"| {fmt(ts)} | {p[0]}/{p[1]}/{p[2]} | {n[0]}/{n[1]}/{n[2]} |")
        else:
            w("Sin cambios de enlace durante la captura (carrier/velocidad/dúplex estables).")
        if len(cc) > 1:
            w(f"\n`carrier_changes` del kernel: {cc[0]} → {cc[-1]} (+{cc[-1] - cc[0]}).")
        sp = {r["speed"] for r in en if r["speed"] and r["carrier"] == "1"}
        w(f"\nVelocidad vista: {', '.join(sorted(sp)) or '?'} Mb/s · dúplex: {', '.join(sorted({r['duplex'] for r in en if r['duplex']})) or '?'}")
        w("\n| Contador | Inicio | Fin | Δ |\n|---|---|---|---|")
        errores_cont = 0
        for c in CONTADORES:
            vals = [int(r[c]) for r in en if r.get(c, "").isdigit()]
            if vals:
                dlt = vals[-1] - vals[0]
                if c in ("rx_errors", "tx_errors", "rx_crc_errors", "rx_frame_errors", "rx_missed_errors", "rx_fifo_errors", "tx_carrier_errors", "collisions"):
                    errores_cont += max(0, dlt)
                w(f"| {c} | {vals[0]} | {vals[-1]} | {dlt} |")
        rx = [int(r["rx_packets"]) for r in en if r.get("rx_packets", "").isdigit()]
        if rx:
            w(f"\nPaquetes recibidos durante la captura: {rx[-1] - rx[0]:,}")
    else:
        errores_cont = 0
        w("Sin datos de enlace.")
    et = leer_csv(d, "ethtool.csv")
    if et:
        ser = {}
        for r in et:
            ser.setdefault(r["contador"], []).append(int(r["valor"]))
        cambios = {k: (v[0], v[-1]) for k, v in ser.items() if v[-1] != v[0]}
        w("\n**Contadores `ethtool -S` que han cambiado:** " + ("\n" if cambios else "ninguno."))
        if cambios:
            w("| Contador | Inicio | Fin | Δ |\n|---|---|---|---|")
            for k, (a0, a1) in sorted(cambios.items(), key=lambda x: -(x[1][1] - x[1][0])):
                w(f"| {k} | {a0} | {a1} | {a1 - a0} |")
    kl = leer(os.path.join(d, "kernel.log"))
    w("\n**Mensajes del kernel sobre la red:**\n")
    w("```\n" + (kl[-3000:] if kl else "(sin mensajes relevantes)") + "\n```\n")

    # ---- dns / tcp
    w("## 4. DNS y conexiones TCP\n")
    dn = leer_csv(d, "dns.csv")
    dns_fallos = tcp_fallos = 0
    if dn:
        w("| Servidor DNS | Consultas | Fallos | RTT med ms | p99 ms | Máx ms |\n|---|---|---|---|---|---|")
        for srv in sorted({r["servidor"] for r in dn}):
            rs = [r for r in dn if r["servidor"] == srv]
            ms = [float(r["ms"]) for r in rs if r["ms"]]
            bad = len(rs) - len([r for r in rs if r["estado"] == "ok"])
            dns_fallos += bad
            w(f"| {srv} ({rs[0]['ip']}) | {len(rs)} | {bad} | {statistics.median(ms) if ms else 0:.1f} | {percentil(ms, 99):.1f} | {max(ms, default=0):.1f} |")
    tc = leer_csv(d, "tcp.csv")
    if tc:
        w("\n| Destino TCP | Intentos | Fallos | Conexión med ms | p99 ms | Máx ms |\n|---|---|---|---|---|---|")
        for dst in sorted({r["destino"] for r in tc}):
            rs = [r for r in tc if r["destino"] == dst]
            ms = [float(r["ms"]) for r in rs if r["ms"]]
            bad = len(rs) - len(ms)
            tcp_fallos += bad
            w(f"| {dst} | {len(rs)} | {bad} | {statistics.median(ms) if ms else 0:.0f} | {percentil(ms, 99):.0f} | {max(ms, default=0):.0f} |")
        malos = [r for r in tc if r["estado"] != "ok"][:15]
        if malos:
            w("\nPrimeros fallos TCP: " + ", ".join(f"{fmt(float(r['ts']))} {r['destino']} ({r['estado']})" for r in malos))
    tz = leer(os.path.join(d, "trazas.txt"))
    if tz:
        w("\n## 5. Trazas tomadas durante cortes\n\n```\n" + tz[:6000] + "\n```")

    # ---- diagnóstico
    w("\n## Diagnóstico automático (orientativo)\n")
    d_ = []
    g = resumen.get("puerta_enlace")
    hay_cortes = bool(todos)
    if not hay_cortes and not eventos and not errores_cont and not dns_fallos and not tcp_fallos and not picos:
        d_.append("**No se ha visto ningún problema en esta captura.** Los micro cortes son esporádicos: repite la captura más tiempo "
                  "(varias horas) y, si es posible, durante un momento en que te pase (cuando lo notes, apunta la hora). "
                  "Mira también si el fallo es solo del ordenador de sobremesa: lanza este script a la vez allí y compara.")
    if eventos:
        d_.append(f"**El enlace físico cambió {len(eventos)} vez/veces** (carrier o velocidad/dúplex). Si bajó a 100 o 10 Mb/s o cayó el carrier: "
                  "cable defectuoso o mal crimpado, conector flojo, puerto del switch/router o negociación (EEE). Cambia primero el cable del portátil al switch.")
    if errores_cont:
        d_.append(f"**Hay errores en la tarjeta (Δ={errores_cont})** (CRC/frame/fifo/missed…): apunta a cable/conectores o interferencias; con CRC subiendo es casi seguro el cable.")
    if g and g["perd"] and cl_local:
        d_.append(f"**Pierdes paquetes contra tu propio router ({g['perd']}).** El fallo está dentro de casa: cable portátil↔switch, switch, cable switch↔router o el router. "
                  "Prueba a puentear el switch (portátil directo al router) para aislarlo.")
    if cl_ext_solo and not (g and g["perd"]):
        d_.append(f"**{cl_ext_solo} corte(s) solo hacia fuera con la puerta de enlace sana**: el problema está más allá del router (ISP, línea, saturación del router/NAT) "
                  "o el router tarda en reenviar. Si coincide con cortes simultáneos a 1.1.1.1 y 8.8.8.8 es el ISP; si solo cae uno, es la ruta a ese destino.")
    if picos and not hay_cortes:
        d_.append("**Hay picos de latencia sin pérdida:** típico de bufferbloat (alguien subiendo/descargando satura la línea) o de un switch/router sobrecargado. "
                  "Haz la captura mientras otro equipo carga o descarga y mira si coinciden; activa SQM/QoS (fq_codel/cake) en el router si puedes.")
    if dns_fallos and not hay_cortes:
        d_.append(f"**{dns_fallos} fallos de DNS sin pérdida de ping:** el DNS que da el router va mal; configura 1.1.1.1/8.8.8.8 en el router o en el equipo.")
    if tcp_fallos and not hay_cortes and not dns_fallos:
        d_.append(f"**{tcp_fallos} fallos TCP con ping sano:** ese servicio concreto (o su ruta) falla, no tu red local. Encaja con «solo me pasa en ciertos servidores».")
    if hay_cortes and cl_todos and not cl_local:
        d_.append("**Los externos caen a la vez mientras la puerta de enlace no:** huele a ISP/línea.")
    if not d_:
        d_.append("Hay incidencias leves; revisa las tablas de arriba.")
    for x in d_:
        w(f"- {x}")
    w("\n*Los datos crudos están en los CSV de esta carpeta (ping.csv, enlace.csv, ethtool.csv, dns.csv, tcp.csv).*")
    ruta = os.path.join(d, "informe.md")
    with open(ruta, "w") as f:
        f.write("\n".join(L) + "\n")
    print(f"Informe: {ruta}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    c = sp.add_parser("capturar")
    c.add_argument("-d", "--duracion", default="1h")
    c.add_argument("--mac", default=MAC_DEFECTO)
    c.add_argument("-o", "--salida")
    c.add_argument("--ping", action="append", default=[], help="IP extra a la que hacer ping (repetible)")
    c.add_argument("--tcp", action="append", default=[], help="host:puerto extra (repetible)")
    c.set_defaults(f=cmd_capturar)
    i = sp.add_parser("informe")
    i.add_argument("carpeta")
    i.set_defaults(f=cmd_informe)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
