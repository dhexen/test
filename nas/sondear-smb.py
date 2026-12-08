#!/usr/bin/env python3
"""Comprueba qué protocolos SMB acepta el NAS: SMB1 debe salir «rechazado» y SMB2 con firma.

Uso: python3 nas/sondear-smb.py [IP]   (por defecto 192.168.1.21; no necesita usuario ni contraseña)
"""
import socket, struct, sys
H = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.21"
def tx(payload):
    s = socket.create_connection((H, 445), 5)
    s.sendall(struct.pack(">I", len(payload)) + payload)
    try:
        hdr = s.recv(4)
        if len(hdr) < 4: return None
        n = struct.unpack(">I", hdr)[0]; d = b""
        while len(d) < n:
            c = s.recv(n - len(d))
            if not c: break
            d += c
        return d
    except Exception as e:
        return None
    finally: s.close()
# SMB1 negotiate solo con NT LM 0.12
dial = b"\x02NT LM 0.12\x00"
smb1 = b"\xffSMB" + b"\x72" + b"\x00"*4 + b"\x18" + struct.pack("<H", 0xc853) + b"\x00"*12 + b"\x00\x00" + struct.pack("<H", 0xfeff) + b"\x00\x00\x00\x00"
smb1 += b"\x00" + struct.pack("<H", len(dial)) + dial
r = tx(smb1)
ok1 = bool(r) and r[:4] == b"\xffSMB" and r[5:9] == b"\0\0\0\0" and len(r) > 34 and struct.unpack("<H", r[33:35])[0] != 0xffff
print("SMB1 (NT1):", "ACEPTADO" if ok1 else "rechazado")
# SMB2 negotiate con 2.0.2
h = b"\xfeSMB" + struct.pack("<HHIHHIIQIIQ16s", 64, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, b"\0"*16)
body = struct.pack("<HHHHI16sQ", 36, 1, 1, 0, 0, b"\x11"*16, 0) + struct.pack("<H", 0x0202)
r = tx(h + body)
if r and r[:4] == b"\xfeSMB":
    st = struct.unpack("<I", r[8:12])[0]; b = r[64:]
    sm, dialect = struct.unpack("<HH", b[2:6])
    print("SMB2: status=0x%08x dialecto=0x%04x firma=%s" % (st, dialect, "obligatoria" if sm & 2 else ("disponible" if sm & 1 else "no")))
else:
    print("SMB2: sin respuesta SMB2", r[:8] if r else r)
