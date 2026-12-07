#!/usr/bin/env python3
"""Convierte la captura PPM (P6) del monitor de QEMU a PNG, sin dependencias."""
import struct
import sys
import zlib

datos = open(sys.argv[1], "rb").read()
campos, pos = [], 2
while len(campos) < 3:
    while datos[pos:pos + 1].isspace():
        pos += 1
    if datos[pos:pos + 1] == b"#":
        pos = datos.index(b"\n", pos)
        continue
    fin = pos
    while not datos[fin:fin + 1].isspace():
        fin += 1
    campos.append(int(datos[pos:fin]))
    pos = fin
ancho, alto, _ = campos
pixeles = datos[pos + 1:]
filas = b"".join(b"\x00" + pixeles[y * ancho * 3:(y + 1) * ancho * 3] for y in range(alto))
trozo = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
png = (b"\x89PNG\r\n\x1a\n" + trozo(b"IHDR", struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0))
       + trozo(b"IDAT", zlib.compress(filas, 6)) + trozo(b"IEND", b""))
open(sys.argv[2], "wb").write(png)
print(sys.argv[2])
