#!/usr/bin/env python3
"""Busca impresoras en la red de casa (T-007): equipos con IPP (631) o RAW (9100) abiertos.

Sirve para comprobar que la HP M140w se ha unido a la wifi de casa y saber su IP.
Funciona en Windows y Linux, sin dependencias:  python buscar-impresora.py [192.168.1]
"""
import concurrent.futures as cf
import re
import socket
import sys
import urllib.request

PUERTOS = (631, 9100)


def red_local():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))  # no envía nada: solo elige la interfaz de salida
        return s.getsockname()[0].rsplit(".", 1)[0]
    finally:
        s.close()


def abiertos(ip):
    r = []
    for p in PUERTOS:
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex((ip, p)) == 0:
                r.append(p)
    return r


def titulo(ip):
    try:
        html = urllib.request.urlopen(f"http://{ip}/", timeout=3).read(20000).decode("utf-8", "replace")
        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
        return m.group(1).strip() if m else ""
    except Exception:
        return ""


def main():
    red = sys.argv[1] if len(sys.argv) > 1 else red_local()
    print(f"Buscando impresoras en {red}.0/24 ...")
    with cf.ThreadPoolExecutor(128) as ex:
        ips = [f"{red}.{i}" for i in range(1, 255)]
        encontradas = [(ip, p) for ip, p in zip(ips, ex.map(abiertos, ips)) if p]
    if not encontradas:
        print("Ninguna. ¿Está encendida y unida a la wifi de casa (no en Wi-Fi Direct)?")
        return 1
    for ip, p in encontradas:
        print(f"{ip}  puertos {p}  {titulo(ip)}")
    print("Añádela en Windows por esa IP y resérvala en el router para que no cambie.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
