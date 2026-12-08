#!/usr/bin/env python3
"""Busca impresoras en la red de casa (T-007): equipos con IPP (631) o RAW (9100) abiertos.

Sirve para comprobar que la HP M140w se ha unido a la wifi de casa y saber su IP.
Funciona en Windows y Linux, sin dependencias:  python buscar-impresora.py [192.168.1]
"""
import concurrent.futures as cf
import socket
import struct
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


def _attr(tag, nombre, valor):
    n, v = nombre.encode(), valor.encode()
    return bytes([tag]) + struct.pack(">H", len(n)) + n + struct.pack(">H", len(v)) + v


def modelo(ip):
    """Pregunta por IPP (Get-Printer-Attributes) el nombre y el estado de la impresora."""
    cuerpo = (struct.pack(">HHI", 0x0101, 0x000B, 1) + b"\x01"
              + _attr(0x47, "attributes-charset", "utf-8")
              + _attr(0x48, "attributes-natural-language", "es")
              + _attr(0x45, "printer-uri", f"ipp://{ip}/ipp/print") + b"\x03")
    try:
        pet = urllib.request.Request(f"http://{ip}:631/ipp/print", cuerpo, {"Content-Type": "application/ipp"})
        r = urllib.request.urlopen(pet, timeout=4).read()
    except Exception:
        return ""
    attrs, nombre, i = {}, None, 9
    while i < len(r):
        tag = r[i]
        i += 1
        if tag < 0x10:  # separador de grupo
            if tag == 3:
                break
            continue
        nl = struct.unpack(">H", r[i:i + 2])[0]
        nombre = r[i + 2:i + 2 + nl].decode() or nombre
        i += 2 + nl
        vl = struct.unpack(">H", r[i:i + 2])[0]
        attrs.setdefault(nombre, []).append(r[i + 2:i + 2 + vl].decode("utf-8", "replace"))
        i += 2 + vl
    info = (attrs.get("printer-info") or attrs.get("printer-make-and-model") or [""])[0]
    avisos = [a for a in attrs.get("printer-state-reasons", []) if a != "none"]
    return info + (f"  (avisos: {', '.join(avisos)})" if avisos else "")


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
        print(f"{ip}  puertos {p}  {modelo(ip)}")
    print("En Windows, añádela desde «Agregar dispositivo» (por nombre, no por IP) para que la siga aunque cambie la IP.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
