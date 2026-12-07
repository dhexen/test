#!/usr/bin/env python3
"""Enciende el mini PC con Wake-on-LAN (paquete mágico) por todas las interfaces IPv4 de este equipo.

Uso: despertar.py [MAC]   (por defecto la de config.env)
No necesita root: es un UDP de difusión a los puertos 9 y 7.
"""
import ipaddress
import os
import re
import socket
import subprocess
import sys

kit = os.path.dirname(os.path.abspath(__file__))
mac = sys.argv[1] if len(sys.argv) > 1 else re.search(
    r'MINIPC_MAC="\$\{MINIPC_MAC:-([0-9A-Fa-f:]+)\}"', open(os.path.join(kit, "config.env")).read()).group(1)
raw = bytes.fromhex(mac.replace(":", "").replace("-", ""))
assert len(raw) == 6, f"MAC no válida: {mac}"
paquete = b"\xff" * 6 + raw * 16

enviados = 0
for linea in subprocess.run(["ip", "-4", "-o", "addr"], capture_output=True, text=True).stdout.splitlines():
    partes = linea.split()
    iface, cidr = partes[1], partes[3]
    if iface == "lo" or iface.startswith(("docker", "br-", "veth")):
        continue
    red = ipaddress.ip_interface(cidr)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.bind((str(red.ip), 0))
        for destino in (str(red.network.broadcast_address), "255.255.255.255"):
            for puerto in (9, 7):
                s.sendto(paquete, (destino, puerto))
                enviados += 1
    print(f"Paquete mágico para {mac} enviado por {iface} ({red.network})")
if not enviados:
    sys.exit("No he encontrado ninguna interfaz de red por la que enviarlo")
