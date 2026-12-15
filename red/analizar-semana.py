#!/usr/bin/env python3
"""T-005d: analiza los datos de la semana del vigilante de red.

Uso: analizar-semana.py <carpeta> [<ISO-hora-del-cambio-a-router-directo>]
  <carpeta> lleva estado.json, incidencias.jsonl y minutos.jsonl (p. ej. ~/vigilante-red-semana/).
Da: disponibilidad (contadores del vigilante y por día, sumando los cortes registrados), cortes por tipo/día/hora,
pérdidas y picos p99/max por destino de minutos.jsonl, coincidencia de picos externos con picos al router y,
si se da la hora, el antes/después de T-005e (con comparar-cortes.py).
Solo biblioteca estándar.
"""
import collections, json, os, statistics, subprocess, sys
from datetime import datetime, timedelta

ROUTER = "192.168.1.1"
EXTERNOS = ("8.8.8.8", "9.9.9.9")
CORTES = ("corte_lan", "corte_internet", "enlace_caido")
PICO_ROUTER_MS = 50    # un «pico al router» es un máximo del minuto por encima de esto
PICO_EXTERNO_MS = 100  # y uno externo, por encima de esto (lo habitual son ~11 ms)


def jsonl(ruta):
    return [json.loads(l) for l in open(ruta) if l.strip()]


def dur(s):
    h, r = divmod(int(round(s)), 3600)
    return f"{h} h {r // 60:02d} min {r % 60:02d} s" if h else f"{r // 60} min {r % 60:02d} s"


def pct(x, tot):
    return f"{100 * x / tot:.3f} %" if tot else "-"


def por_dias(ini, fin):
    """Reparte [ini, fin] en segundos por día natural."""
    out = collections.Counter()
    while ini < fin:
        sig = min(fin, (ini + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0))
        out[ini.date().isoformat()] += (sig - ini).total_seconds()
        ini = sig
    return out


def p(q, xs):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else None


def main(a):
    if not a:
        sys.exit(__doc__)
    d = a[0]
    estado = json.load(open(os.path.join(d, "estado.json")))
    incs = jsonl(os.path.join(d, "incidencias.jsonl"))
    mins = jsonl(os.path.join(d, "minutos.jsonl"))
    s = estado["segundos"]
    print(f"Datos del {estado['inicio']} al {estado['latido']} ({dur(s['total'])} vigilados)")
    print("\n== Disponibilidad (contadores del vigilante, estado.json) ==")
    print(f"total {s['total']} s · sin router {s['lan']} s ({dur(s['lan'])}) · sin internet {s['internet']} s ({dur(s['internet'])})")
    print(f"router {100 - 100 * s['lan'] / s['total']:.3f} % · internet {100 - 100 * s['internet'] / s['total']:.3f} %")

    cortes = [i for i in incs if i["tipo"] in CORTES and "duracion_s" in i]
    print("\n== Cortes por tipo ==")
    for t in CORTES:
        c = [i for i in cortes if i["tipo"] == t]
        print(f"{t}: {len(c)} cortes, {dur(sum(i['duracion_s'] for i in c))} en total" + (f", el más largo {dur(max(i['duracion_s'] for i in c))}" if c else ""))
    print("\n== Disponibilidad por día (sumando los cortes registrados; el último día es parcial) ==")
    vig = por_dias(datetime.fromisoformat(estado["inicio"]), datetime.fromisoformat(estado["latido"]))
    lan_d, net_d = collections.Counter(), collections.Counter()
    for i in cortes:
        ini = datetime.fromisoformat(i["inicio"])
        reparto = por_dias(ini, ini + timedelta(seconds=i["duracion_s"]))
        for dia, x in reparto.items():
            if i["tipo"] == "corte_lan":
                lan_d[dia] += x
            if i["tipo"] == "corte_internet":
                net_d[dia] += x
    print("día         vigilado   sin router  router      sin internet*  internet")
    for dia in sorted(vig):
        ni = lan_d[dia] + net_d[dia]
        print(f"{dia}  {dur(vig[dia]):>12}  {dur(lan_d[dia]):>9}  {pct(vig[dia] - lan_d[dia], vig[dia]):>9}  {dur(ni):>12}  {pct(vig[dia] - ni, vig[dia]):>9}")
    print("* corte_lan + corte_internet. Los contadores de estado.json pueden dar más segundos que la suma de cortes (cuentan también")
    print(f"  los segundos sin salida a internet fuera de un corte cerrado): suma de cortes lan {dur(sum(lan_d.values()))} frente a {dur(s['lan'])}.")

    print("\n== Incidencias por tipo ==")
    for t, n in collections.Counter(i["tipo"] for i in incs).most_common():
        print(f"{t}: {n}")
    print("\n== Cortes (todos los tipos de corte y pérdidas) por día y por hora ==")
    dias, horas = collections.Counter(), collections.Counter()
    for i in incs:
        if i["tipo"] in CORTES + ("perdidas_lan", "perdidas_internet"):
            dias[i["inicio"][:10]] += 1
            horas[i["inicio"][11:13]] += 1
    print("por día :", dict(sorted(dias.items())))
    print("por hora:", dict(sorted(horas.items())))
    ultimo_lan = max((i["inicio"] for i in incs if i["tipo"] in ("corte_lan", "perdidas_lan")), default=None)
    print(f"último corte/pérdida hasta el router: {ultimo_lan}")

    print("\n== Pérdidas y picos por destino (minutos.jsonl) ==")
    print(f"{len(mins)} minutos con datos")
    for dest in (ROUTER,) + EXTERNOS:
        m = [x[dest] for x in mins if dest in x]
        ok, per = sum(x["ok"] for x in m), sum(x["perdidos"] for x in m)
        p99 = [x["p99"] for x in m if x["p99"] is not None]
        mx = [x["max"] for x in m if x["max"] is not None]
        p50 = [x["p50"] for x in m if x["p50"] is not None]
        con = sum(1 for x in m if x["perdidos"] > 0)
        print(f"{dest}: {ok + per} pings, perdidos {per} ({pct(per, ok + per)}), minutos con alguna pérdida {con}; "
              f"p50 mediano {statistics.median(p50):.1f} ms, p99 mediano {statistics.median(p99):.1f} ms (p99 de los p99 {p(0.99, p99):.1f}), max de max {max(mx):.0f} ms")
    # pérdidas sin contar los minutos de cortes (≥1 destino con >50 % perdido)
    def minuto_cortado(x):
        return any(v["perdidos"] > v["ok"] for v in x.values() if isinstance(v, dict))
    sanos = [x for x in mins if not minuto_cortado(x) and ROUTER in x]
    print(f"Quitando los {len(mins) - len(sanos)} minutos en corte:")
    for dest in (ROUTER,) + EXTERNOS:
        ok, per = sum(x[dest]["ok"] for x in sanos), sum(x[dest]["perdidos"] for x in sanos)
        print(f"  {dest}: perdidos {per} de {ok + per} ({pct(per, ok + per)})")
    pe = [x for x in sanos if any(x[e]["max"] is not None and x[e]["max"] > PICO_EXTERNO_MS for e in EXTERNOS)]
    pr = [x for x in sanos if x[ROUTER]["max"] is not None and x[ROUTER]["max"] > PICO_ROUTER_MS]
    both = [x for x in pe if x[ROUTER]["max"] is not None and x[ROUTER]["max"] > PICO_ROUTER_MS]
    print(f"\n== Coincidencia de picos (minutos sin corte: {len(sanos)}) ==")
    print(f"minutos con pico externo (>{PICO_EXTERNO_MS} ms en 8.8.8.8 o 9.9.9.9): {len(pe)} ({pct(len(pe), len(sanos))})")
    print(f"minutos con pico al router (>{PICO_ROUTER_MS} ms): {len(pr)} ({pct(len(pr), len(sanos))})")
    print(f"coinciden los dos: {len(both)} → de cada 100 picos externos, {100 * len(both) / len(pe) if pe else 0:.0f} llevan pico al router "
          f"(por azar saldrían {100 * len(pr) / len(sanos) if sanos else 0:.1f})")
    ambos = [x for x in sanos if all(x[e]["max"] is not None and x[e]["max"] > PICO_EXTERNO_MS for e in EXTERNOS)]
    print(f"picos simultáneos en los dos destinos externos: {len(ambos)} (si es uno solo, es el destino, no la línea)")
    f = lambda x, d: x[d]["max"] or 0
    fuerte = 300
    print(f"con umbral {fuerte} ms: externos {sum(1 for x in sanos if max(f(x, e) for e in EXTERNOS) > fuerte)}, "
          f"router {sum(1 for x in sanos if f(x, ROUTER) > fuerte)} minutos")
    mxr = sorted(f(x, ROUTER) for x in sanos)
    print(f"máximo del minuto al router: mediana {mxr[len(mxr) // 2]:.0f} ms, p90 {mxr[int(.9 * len(mxr))]:.0f} ms (p99 del minuto: {statistics.median(x[ROUTER]['p99'] for x in sanos):.1f} ms)")
    pe_h = collections.Counter(x["t"][11:13] for x in pe)
    print("picos externos por hora:", dict(sorted(pe_h.items())))

    if len(a) > 1:
        print(f"\n== Antes/después de T-005e (cambio {a[1]}) ==")
        sys.stdout.flush()
        subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "comparar-cortes.py"),
                        os.path.join(d, "incidencias.jsonl"), a[1], estado["latido"]])


main(sys.argv[1:])
