#!/usr/bin/env python3
"""Rellena una plantilla sustituyendo @CLAVE@ por los valores pasados como CLAVE=valor."""
import re
import sys

plantilla, salida, *pares = sys.argv[1:]
valores = dict(p.split("=", 1) for p in pares)
texto = open(plantilla, encoding="utf-8").read()
faltan = sorted(set(re.findall(r"@([A-Z_]+)@", texto)) - set(valores))
if faltan:
    sys.exit(f"{plantilla}: faltan valores para {', '.join(faltan)}")
texto = re.sub(r"@([A-Z_]+)@", lambda m: valores[m.group(1)], texto)
open(salida, "w", encoding="utf-8").write(texto)
