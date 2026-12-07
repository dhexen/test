#!/usr/bin/env python3
"""Cliente DHCP mínimo que se hace pasar por una tarjeta PXE: envía un DHCPDISCOVER y enseña
qué fichero de arranque le ofrece el proxy-DHCP. Uso: cliente_pxe.py MAC ARQ (7 = UEFI x64, 0 = BIOS)
Sale con 0 si recibe oferta PXE, 1 si no recibe nada en 4 s."""
import os
import socket
import struct
import sys

mac = bytes.fromhex(sys.argv[1].replace(":", ""))
arq = int(sys.argv[2])
xid = os.urandom(4)
pkt = struct.pack("!BBBB4sHH4s4s4s4s16s64s128s", 1, 1, 6, 0, xid, 0, 0x8000, b"\0" * 4, b"\0" * 4,
                  b"\0" * 4, b"\0" * 4, mac.ljust(16, b"\0"), b"", b"")
vendor = f"PXEClient:Arch:{arq:05d}:UNDI:003016".encode()
opts = (b"\x63\x82\x53\x63" + b"\x35\x01\x01" + bytes([60, len(vendor)]) + vendor
        + b"\x5d\x02" + struct.pack("!H", arq) + b"\x5e\x03\x01\x03\x10"
        + b"\x61\x11\x00" + os.urandom(16) + b"\x37\x04\x01\x03\x2b\x3c" + b"\xff")
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
s.bind(("0.0.0.0", 68))
s.settimeout(4)
s.sendto(pkt + opts, ("255.255.255.255", 67))
try:
    while True:
        data, src = s.recvfrom(2048)
        if data[4:8] != xid:
            continue
        fichero = data[108:236].split(b"\0")[0].decode()
        siaddr = socket.inet_ntoa(data[20:24])
        o, i, ops = data[240:], 0, {}
        while i < len(o) and o[i] != 255:
            if o[i] == 0:
                i += 1
                continue
            ops[o[i]] = o[i + 2:i + 2 + o[i + 1]]
            i += 2 + o[i + 1]
        print(f"OFERTA de {src[0]}: fichero='{fichero}' servidor={siaddr} "
              f"vendor={ops.get(60, b'').decode()} opción43={'sí' if 43 in ops else 'no'}")
        if not fichero:
            # Como una tarjeta PXE real: sin fichero en la oferta, pide el arranque al proxy en el puerto 4011.
            mi_ip = socket.inet_aton(socket.gethostbyname(socket.gethostname()))
            req = bytearray(pkt + opts[:-1])
            req[12:16] = mi_ip                       # ciaddr: la tarjeta ya tiene IP del router
            req[240 + 6] = 3                         # DHCPREQUEST
            item = 43 in ops and ops[43]
            tipo = b"\x00\x00"
            if item:                                 # menú (opción 43, sub 9): primer elemento
                j = 0
                while j < len(item) and item[j] != 255:
                    if item[j] == 9:
                        tipo = item[j + 2:j + 4]
                        break
                    j += 2 + item[j + 1]
            req += bytes([43, 7, 71, 4]) + tipo + b"\x00\x00" + b"\xff" + b"\xff"
            s.sendto(bytes(req), (src[0], 4011))
            data, src = s.recvfrom(2048)
            fichero = data[108:236].split(b"\0")[0].decode()
            print(f"  puerto 4011: fichero='{fichero}' servidor={socket.inet_ntoa(data[20:24])}")
        sys.exit(0)
except socket.timeout:
    print("sin respuesta")
    sys.exit(1)
