#!/usr/bin/env python3
"""T-005e: compara los cortes hacia el router antes y después de pasar el portátil del switch al router.

Uso: comparar-cortes.py <incidencias.jsonl> <ISO-hora-del-cambio> [<ISO-hora-fin>]
  p. ej. ssh portatil cat ~/.local/state/vigilante-red/incidencias.jsonl > /tmp/inc.jsonl
         comparar-cortes.py /tmp/inc.jsonl 2026-12-09T18:00:00+01:00
Cuenta, antes y después, los cortes (corte_lan, corte_internet, enlace_caido) y las pérdidas sueltas al router.
Ojo: compara horas, no tiempo vigilado; si el «antes» dura más que el «después» mira también los cortes por hora.
"""
import collections, json, sys
from datetime import datetime

TIPOS = ("corte_lan", "corte_internet", "enlace_caido", "perdidas_lan")


def main(a):
    if len(a) < 2:
        sys.exit(__doc__)
    incs = [json.loads(l) for l in open(a[0]) if l.strip()]
    corte = datetime.fromisoformat(a[1])
    fin = datetime.fromisoformat(a[2]) if len(a) > 2 else None
    tramos = {"antes (switch)": [], "después (directo al router)": []}
    for i in incs:
        if i["tipo"] not in TIPOS:
            continue
        t = datetime.fromisoformat(i["inicio"])
        if fin and t > fin:
            continue
        tramos["antes (switch)" if t < corte else "después (directo al router)"].append(i)
    for nombre, lst in tramos.items():
        print(f"\n{nombre}: {len(lst)} incidencias", dict(collections.Counter(i["tipo"] for i in lst)))
        for i in lst:
            print(f"  {i['inicio']} [{i['gravedad']}] {i['tipo']}: {i['detalle'][:110]}")
    horas = lambda x, y: (y - x).total_seconds() / 3600
    if incs:
        ini = datetime.fromisoformat(incs[0]["inicio"])
        ult = fin or datetime.fromisoformat(incs[-1]["inicio"])
        print(f"\nHoras: antes ≈ {horas(ini, corte):.1f} (desde la 1.ª incidencia), después ≈ {horas(corte, ult):.1f}")


main(sys.argv[1:])
