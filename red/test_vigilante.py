"""Tests del vigilante de red: python3 -m unittest red/test_vigilante.py (o desde red/: python3 -m unittest)."""
import datetime as dt
import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

AQUI = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("vigilante", AQUI / "vigilante-red.py")
V = importlib.util.module_from_spec(spec)
spec.loader.exec_module(V)

GW, E1, E2 = "192.168.1.1", "8.8.8.8", "9.9.9.9"
T0 = dt.datetime(2026, 12, 8, 10, 0, 0, tzinfo=dt.timezone.utc)
ENLACE_OK = {"carrier": 1, "speed": 1000, "duplex": "full", "operstate": "up", "carrier_changes": 2}


def cuando(s):
    return T0 + dt.timedelta(seconds=s)


class Simulacion:
    """Avanza el detector segundo a segundo con los destinos que «no responden» en cada instante."""

    def __init__(self):
        self.d = V.Detector([E1, E2])
        self.d.ver_enlace(dict(ENLACE_OK), cuando(0), 0)
        self.ultimo = {GW: 0.0, E1: 0.0, E2: 0.0}
        self.incs = []

    def paso(self, t, caidos=(), enlace=None, ecos=0):
        for dest in self.ultimo:
            if dest not in caidos:
                self.ultimo[dest] = t
        if enlace:
            self.incs += self.d.ver_enlace(enlace, cuando(t), t)
        sin = {k: t - v for k, v in self.ultimo.items()}
        self.incs += self.d.ver_pings(GW, sin, cuando(t), t, ecos)

    def correr(self, desde, hasta, caidos=(), enlace=None, paso=0.2, ecos=0):
        t = desde
        while t < hasta - 1e-9:
            self.paso(round(t, 1), caidos, enlace, ecos)
            t += paso


class TestDetector(unittest.TestCase):
    def test_enlace_lento_al_arrancar(self):
        d = V.Detector([E1])
        incs = d.ver_enlace(dict(ENLACE_OK, speed=100), cuando(0))
        self.assertEqual([i["tipo"] for i in incs], ["enlace_lento"])
        self.assertIn("100 Mb/s", incs[0]["detalle"])

    def test_sin_cortes_no_hay_incidencias(self):
        s = Simulacion()
        s.correr(0, 30)
        self.assertEqual(s.incs, [])

    def test_corte_lan_corto_es_media_y_largo_alta(self):
        s = Simulacion()
        s.correr(0, 5)
        s.correr(5, 8, caidos=(GW, E1, E2))       # 3 s sin router ni internet
        s.correr(8, 20)
        s.correr(20, 35, caidos=(GW, E1, E2))     # 15 s
        s.correr(35, 40)
        cortes = [i for i in s.incs if i["tipo"] == "corte_lan"]
        self.assertEqual(len(cortes), 2, s.incs)
        self.assertEqual(cortes[0]["gravedad"], "media")
        self.assertAlmostEqual(cortes[0]["duracion_s"], 3.0, delta=0.5)
        self.assertIn("internet también", cortes[0]["detalle"])
        self.assertEqual(cortes[1]["gravedad"], "alta")
        self.assertNotIn("corte_internet", [i["tipo"] for i in s.incs])

    def test_respuestas_por_la_wifi_no_son_corte(self):
        s = Simulacion()
        s.correr(0, 5, ecos=3)
        s.correr(5, 30, caidos=(GW, E1, E2), ecos=3)   # 15 respuestas/s siguen llegando, pero no al socket del cable
        s.correr(30, 34, ecos=3)
        self.assertEqual([i["tipo"] for i in s.incs], ["arp_flux"], s.incs)

    def test_corte_real_con_alguna_respuesta_ajena_sigue_siendo_corte(self):
        s = Simulacion()
        s.correr(0, 5, ecos=3)
        s.correr(5, 15, caidos=(GW, E1, E2), ecos=0.4)  # 2 ecos/s de otro programa: muy por debajo de 15/s
        s.correr(15, 19, ecos=3)
        self.assertEqual([i["tipo"] for i in s.incs], ["corte_lan"])

    def test_microcorte_por_debajo_del_umbral_no_cuenta(self):
        s = Simulacion()
        s.correr(0, 5)
        s.correr(5, 5.6, caidos=(GW, E1, E2))     # 0,6 s: 3 pings, por debajo de 1 s
        s.correr(5.6, 10)
        self.assertEqual(s.incs, [])

    def test_corte_internet_con_router_bien(self):
        s = Simulacion()
        s.correr(0, 5)
        s.correr(5, 9, caidos=(E1, E2))
        s.correr(9, 12)
        self.assertEqual([i["tipo"] for i in s.incs], ["corte_internet"])
        self.assertIn("router respondiendo", s.incs[0]["detalle"])

    def test_corte_largo_se_avisa_mientras_dura(self):
        s = Simulacion()
        s.correr(0, 5)
        avisos = []
        t = 5.0
        while t < 80:
            s.paso(round(t, 1), caidos=(GW, E1, E2))
            avisos += s.d.avisos_en_curso(round(t, 1), cuando(t))
            t += 0.2
        self.assertEqual([i["tipo"] for i in avisos], ["corte_en_curso"])   # una sola vez
        self.assertEqual(avisos[0]["gravedad"], "alta")
        self.assertIn("router no responde", avisos[0]["detalle"])
        s.correr(80, 85)
        self.assertEqual([i["tipo"] for i in s.incs], ["corte_lan"])        # y al acabar, el corte con su duración

    def test_sin_ruta_no_cuenta_como_corte_de_internet(self):
        s = Simulacion()
        s.correr(0, 5)
        incs = s.d.ver_ruta(False, cuando(5), "Conexión cableada 1")
        self.assertEqual([i["tipo"] for i in incs], ["sin_ruta"])
        self.assertIn('nmcli connection up "Conexión cableada 1"', incs[0]["detalle"])
        self.assertEqual(s.d.ver_ruta(False, cuando(6)), [])                  # no repite
        s.correr(5, 60, caidos=(E1, E2))                                       # internet «caído» por el cable
        self.assertEqual(s.incs, [])
        s.correr(60, 61, caidos=(GW, E1, E2))                                  # el router sí se sigue vigilando
        s.correr(61, 70, caidos=(GW, E1, E2))
        s.correr(70, 74, caidos=(E1, E2))
        self.assertEqual([i["tipo"] for i in s.incs], ["corte_lan"])
        vuelta = s.d.ver_ruta(True, cuando(74))
        self.assertEqual([i["tipo"] for i in vuelta], ["ruta_recuperada"])
        self.assertEqual(s.d.ver_ruta(True, cuando(75)), [])

    def test_sin_ruta_los_dns_de_internet_no_se_dan_por_caidos(self):
        d = V.Detector([E1])
        d.ver_ruta(False, cuando(0))
        res = {"192.168.1.145": None, "8.8.8.8": None}
        incs = []
        for k in range(4):
            incs += d.ver_dns(res, ["192.168.1.145", "8.8.8.8"], cuando(k), False)
        self.assertEqual([i["clave"] for i in incs], ["dns:192.168.1.145"])

    def test_sin_ruta_el_minuto_no_cuenta_perdidas_a_internet(self):
        d = V.Detector([E1, E2])
        datos = {GW: {"ok": 290, "perdidos": 0, "rtts": [0.6] * 290},
                 E1: {"ok": 0, "perdidos": 283, "rtts": []}, E2: {"ok": 0, "perdidos": 283, "rtts": []}}
        self.assertEqual([i["tipo"] for i in d.ver_minuto(GW, datos, cuando(0), False)], ["perdidas_internet"])
        d.ver_ruta(False, cuando(1))
        self.assertEqual(d.ver_minuto(GW, datos, cuando(60), False), [])

    def test_ruta_desconocida_no_cambia_nada(self):
        d = V.Detector([E1])
        self.assertEqual(d.ver_ruta(None, cuando(0)), [])
        self.assertFalse(d.sin_ruta)

    def test_ruta_por_mira_la_ruta_por_defecto(self):
        orig = V.run
        try:
            for salida, rc, esperado in [("[]", 0, False), ('[{"dst":"default","gateway":"192.168.1.1"}]', 0, True),
                                         ("", 255, None)]:
                V.run = lambda cmd, salida=salida, rc=rc: subprocess.CompletedProcess(cmd, rc, salida, "")
                self.assertIs(V.ruta_por("enp0s31f6"), esperado)
        finally:
            V.run = orig

    def test_un_destino_caido_es_baja(self):
        s = Simulacion()
        s.correr(0, 2)
        s.correr(2, 12, caidos=(E2,))
        s.correr(12, 14)
        self.assertEqual([(i["tipo"], i["gravedad"]) for i in s.incs], [("destino_caido", "baja")])
        self.assertIn(E2, s.incs[0]["detalle"])

    def test_caida_de_cable_no_duplica_corte_lan(self):
        s = Simulacion()
        s.correr(0, 2)
        abajo = dict(ENLACE_OK, carrier=0, carrier_changes=3)
        s.correr(2, 6, caidos=(GW, E1, E2), enlace=abajo)
        arriba = dict(ENLACE_OK, carrier_changes=4)
        s.correr(6, 9, caidos=(GW, E1, E2), enlace=arriba)   # tras volver, DHCP/ARP tardan: periodo de gracia
        s.correr(9, 30, enlace=arriba)
        tipos = [i["tipo"] for i in s.incs]
        self.assertEqual(tipos.count("enlace_caido"), 1, s.incs)
        self.assertNotIn("corte_lan", tipos)

    def test_parpadeo_del_cable_no_se_achaca_al_router(self):
        s = Simulacion()
        s.correr(0, 2)
        s.correr(2, 3.4, caidos=(GW, E1, E2))     # ya va 1,4 s sin respuesta: corte abierto
        parpadeo = dict(ENLACE_OK, carrier_changes=4)
        s.correr(3.4, 6, caidos=(GW, E1, E2), enlace=parpadeo)   # se ve el parpadeo
        s.correr(6, 25, enlace=parpadeo)
        self.assertEqual([i["tipo"] for i in s.incs], ["enlace_caido"], s.incs)

    def test_velocidad_desconocida_no_es_lenta(self):
        d = V.Detector([E1])
        self.assertEqual(d.ver_enlace(dict(ENLACE_OK, speed=-1), cuando(0)), [])

    def test_parpadeo_y_cambio_de_velocidad(self):
        d = V.Detector([E1])
        d.ver_enlace(dict(ENLACE_OK), cuando(0))
        incs = d.ver_enlace(dict(ENLACE_OK, carrier_changes=4), cuando(1))
        self.assertEqual([i["tipo"] for i in incs], ["enlace_caido"])
        incs = d.ver_enlace(dict(ENLACE_OK, carrier_changes=4, speed=100), cuando(2))
        self.assertEqual([i["tipo"] for i in incs], ["enlace_lento"])

    def test_minuto_perdidas_y_latencia(self):
        d = V.Detector([E1, E2])
        bien = {"ok": 300, "perdidos": 0, "rtts": [12.0] * 300}
        for k in range(12):   # línea base de internet
            self.assertEqual(d.ver_minuto(GW, {GW: dict(bien, rtts=[0.7] * 300), E1: bien, E2: bien}, cuando(k * 60), False), [])
        datos = {GW: {"ok": 295, "perdidos": 5, "rtts": [0.7] * 285 + [80.0] * 10},
                 E1: {"ok": 300, "perdidos": 0, "rtts": [12.0] * 290 + [400.0] * 10}, E2: bien}
        tipos = {i["tipo"] for i in d.ver_minuto(GW, datos, cuando(800), False)}
        self.assertEqual(tipos, {"perdidas_lan", "latencia_lan", "latencia_internet"})
        self.assertEqual(d.ver_minuto(GW, datos, cuando(860), True), [], "durante un corte no se juzga el minuto")

    def test_contadores(self):
        d = V.Detector([E1])
        self.assertEqual(d.ver_contadores({"rx_crc_errors": 0, "rx_errors": 0}, cuando(0)), [])
        self.assertEqual(d.ver_contadores({"rx_crc_errors": 0, "rx_errors": 0}, cuando(30)), [])
        incs = d.ver_contadores({"rx_crc_errors": 7, "rx_errors": 7}, cuando(60))
        self.assertEqual(len(incs), 1)
        self.assertIn("rx_crc_errors +7", incs[0]["detalle"])

    def test_dns_principal_caido(self):
        d = V.Detector([E1])
        rep = ["192.168.1.145", "212.230.135.2"]
        out = []
        for k in range(4):
            out += d.ver_dns({"192.168.1.145": None, "212.230.135.2": 15.0}, rep, cuando(k * 10), False)
        self.assertEqual(len(out), 1, "se avisa una sola vez")
        self.assertEqual(out[0]["gravedad"], "alta")
        self.assertIn("PRINCIPAL", out[0]["detalle"])
        out = d.ver_dns({"192.168.1.145": 20.0, "212.230.135.2": 15.0}, rep, cuando(50), False)
        self.assertEqual([i["tipo"] for i in out], ["dns_recuperado"])

    def test_dns_no_cuenta_durante_un_corte(self):
        d = V.Detector([E1])
        for k in range(10):
            self.assertEqual(d.ver_dns({"1.1.1.1": None}, [], cuando(k), True), [])

    def test_router_cambia_de_mac(self):
        d = V.Detector([E1])
        d.ver_identidad(GW, "1c:64:99:c5:87:8e", "192.168.1.138/24", cuando(0))
        incs = d.ver_identidad(GW, "aa:bb:cc:dd:ee:ff", "192.168.1.150/24", cuando(30))
        self.assertEqual({i["tipo"] for i in incs}, {"router_cambiado", "ip_cambiada"})


class TestFusion(unittest.TestCase):
    """Lo visto el 08/12 a las 16:06: el router calla ~33 s con un par de respuestas sueltas en medio, e internet
    vuelve un poco después que el router. Debe salir un solo corte del router, no tres más un corte de internet."""

    def test_respuestas_sueltas_no_parten_el_corte(self):
        s = Simulacion()
        s.correr(0, 5)
        s.correr(5, 13, caidos=(GW, E1, E2))
        s.correr(13, 13.4, caidos=(E1, E2))        # el router contesta 2 pings sueltos
        s.correr(13.4, 22, caidos=(GW, E1, E2))
        s.correr(22, 22.6, caidos=(E1, E2))
        s.correr(22.6, 38, caidos=(GW, E1, E2))
        s.correr(38, 40, caidos=(E1, E2))          # internet tarda 2 s más que el router en volver
        s.correr(40, 50)
        self.assertEqual([i["tipo"] for i in s.incs], ["corte_lan"], s.incs)
        c = s.incs[0]
        self.assertEqual(c["gravedad"], "alta")
        self.assertAlmostEqual(c["duracion_s"], 33.0, delta=1.0)
        self.assertIn("2 respuestas sueltas", c["detalle"])
        self.assertIn("internet también", c["detalle"])
        self.assertEqual(c["fin"], V.iso(cuando(38)))

    def test_dos_cortes_separados_siguen_siendo_dos(self):
        s = Simulacion()
        s.correr(0, 5)
        s.correr(5, 8, caidos=(GW, E1, E2))
        s.correr(8, 14)                            # 6 s bien: más que FUSION
        s.correr(14, 17, caidos=(GW, E1, E2))
        s.correr(17, 25)
        cortes = [i for i in s.incs if i["tipo"] == "corte_lan"]
        self.assertEqual(len(cortes), 2, s.incs)
        self.assertNotIn("sueltas", cortes[0]["detalle"])

    def test_internet_que_sigue_caido_tras_volver_el_router_cuenta_desde_entonces(self):
        s = Simulacion()
        s.correr(0, 5)
        s.correr(5, 10, caidos=(GW, E1, E2))
        s.correr(10, 20, caidos=(E1, E2))          # 10 s más sin internet con el router bien
        s.correr(20, 25)
        tipos = [i["tipo"] for i in s.incs]
        self.assertEqual(tipos, ["corte_lan", "corte_internet"], s.incs)
        self.assertAlmostEqual(s.incs[1]["duracion_s"], 10.0, delta=0.5)

    def test_caida_del_cable_justo_tras_volver_el_router(self):
        s = Simulacion()
        s.correr(0, 5)
        s.correr(5, 10, caidos=(GW, E1, E2))
        s.correr(10, 11)                           # el router vuelve; el corte queda cerrándose
        s.correr(11, 11.4, caidos=(GW, E1, E2), enlace=dict(ENLACE_OK, carrier=0, carrier_changes=3))
        s.correr(11.4, 12, enlace=dict(ENLACE_OK, carrier_changes=4))
        tipos = [i["tipo"] for i in s.incs]
        self.assertIn("corte_lan", tipos, s.incs)
        self.assertIn("enlace_caido", tipos)
        lan = s.incs[tipos.index("corte_lan")]
        self.assertAlmostEqual(lan["duracion_s"], 5.0, delta=0.5)
        self.assertNotIn("caída del cable", lan["detalle"])


class TestContadores(unittest.TestCase):
    """Si se recorta incidencias.jsonl a mano, «publicadas» no puede quedarse por encima del total (08/12: estaba
    en 33 con 19 líneas y el vigilante dejó de avisar)."""

    def test_recorte_a_mano_no_deja_de_publicar(self):
        import threading
        v = V.Vigilante.__new__(V.Vigilante)
        v.lock = threading.Lock()
        v.incidencias = [V.inc("corte_lan", "alta", cuando(k * 60), "x", fin=cuando(k * 60 + 5)) for k in range(5)]
        v.estado = {"publicadas": 33, "avisadas": 33, "ultima_publicacion": V.iso(cuando(130))}
        v._ajustar_contadores()
        self.assertEqual(v.estado["publicadas"], 3)   # las de 0, 60 y 120 s ya se publicaron; 180 y 240 no
        self.assertEqual(v.estado["avisadas"], 3)
        v.estado = {"publicadas": 2, "avisadas": 2}
        v._ajustar_contadores()
        self.assertEqual(v.estado["publicadas"], 2)   # si cuadra, no se toca


class TestDiagnostico(unittest.TestCase):
    def test_lo_resuelto_no_se_recomienda_otra_vez(self):
        lento = V.inc("enlace_lento", "alta", cuando(0), "100 Mb/s", clave="velocidad:100")
        dns = V.inc("dns_caido", "alta", cuando(1), "DNS .145", clave="dns:192.168.1.145")
        rec = V.inc("dns_recuperado", "baja", cuando(9), "ya no", quita="dns:192.168.1.145")
        corte = V.inc("corte_lan", "alta", cuando(5), "x (internet también caído).", fin=cuando(40), duracion_s=35)
        d = V.diagnostico([lento, dns, rec, corte], dict(ENLACE_OK))
        texto = "\n".join(d)
        self.assertNotIn("va a 100 Mb/s", texto)
        self.assertNotIn("DNS que reparte el router no responde", texto)
        self.assertIn("Ya resuelto", texto)
        self.assertIn(V.hora(cuando(5)), texto)        # hora del último corte
        d = V.diagnostico([lento, dns, corte], dict(ENLACE_OK, speed=100))
        texto = "\n".join(d)
        self.assertIn("va a 100 Mb/s", texto)
        self.assertIn("DNS que reparte el router no responde", texto)
        self.assertNotIn("Ya resuelto", texto)


class TestCondiciones(unittest.TestCase):
    """Lo permanente (cable a 100 Mb/s, DNS muerto) se avisa una vez, no en cada reinicio del portátil."""

    def vigilante(self, tmp, estado):
        import threading
        v = V.Vigilante.__new__(V.Vigilante)
        v.lock, v.estado, v.incidencias, v.f_inc = threading.Lock(), estado, [], Path(tmp) / "inc.jsonl"
        return v

    def test_no_repite_tras_reinicio_y_vuelve_a_avisar_si_reaparece(self):
        with tempfile.TemporaryDirectory() as tmp:
            estado = {}
            d = V.Detector([E1])
            v = self.vigilante(tmp, estado)
            v.registrar(d.ver_enlace(dict(ENLACE_OK, speed=100), cuando(0)))
            for k in range(3):
                v.registrar(d.ver_dns({"192.168.1.145": None}, ["192.168.1.145"], cuando(k), False))
            self.assertEqual(len(v.incidencias), 2)
            # reinicio: detector y vigilante nuevos, mismo estado
            d2, v2 = V.Detector([E1]), self.vigilante(tmp, estado)
            v2.registrar(d2.ver_enlace(dict(ENLACE_OK, speed=100), cuando(100)))
            for k in range(3):
                v2.registrar(d2.ver_dns({"192.168.1.145": None}, ["192.168.1.145"], cuando(100 + k), False))
            self.assertEqual(v2.incidencias, [])
            # el DNS se arregla (tras el reinicio no hay «recuperado»: se olvida en silencio) y luego vuelve a fallar
            v2.olvidar("dns:192.168.1.145")
            d3, v3 = V.Detector([E1]), self.vigilante(tmp, estado)
            for k in range(3):
                v3.registrar(d3.ver_dns({"192.168.1.145": None}, ["192.168.1.145"], cuando(200 + k), False))
            self.assertEqual([i["tipo"] for i in v3.incidencias], ["dns_caido"])


class TestPing(unittest.TestCase):
    def test_parseo(self):
        reloj = [100.0]
        p = V.Ping(GW, "eth0", reloj=lambda: reloj[0])
        reloj[0] = 103.0
        p.linea("[1796717958.087633] 64 bytes from 192.168.1.1: icmp_seq=1 ttl=64 time=0.859 ms\n")
        p.linea("[1796717958.293515] no answer yet for icmp_seq=2\n")
        reloj[0] = 104.5
        self.assertAlmostEqual(p.sin_respuesta(), 1.5)
        m = p.recoger()
        self.assertEqual((m["ok"], m["perdidos"], m["rtts"]), (1, 1, [0.859]))
        self.assertEqual(p.recoger()["ok"], 0)


def yaml_valido(texto):
    """Valida con Ruby (no hay PyYAML en el mini PC); si no hay Ruby, se salta la comprobación."""
    if not shutil.which("ruby"):
        return None
    r = subprocess.run(["ruby", "-ryaml", "-rjson", "-e",
                        "puts JSON.generate(YAML.safe_load(STDIN.read, permitted_classes: [Date]))"],
                       input=texto, capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


TAREAS = '''# cabecera
project: test
updated: 2026-12-01
tasks:
  - id: T-004
    title: "otra"
    status: hecho
    notes: "no tocar"
    updated: 2026-12-01
  - id: T-005
    title: "micro cortes de red"
    status: en_curso
    notes: "viejo
      en dos líneas"
    updated: 2026-12-01
    subtasks:
      - title: "Decidir: algo"
        status: hecho
    agent_notes: "x"
  - id: T-006
    title: "siguiente"
    status: pendiente
    updated: 2026-12-01
'''


class TestTablero(unittest.TestCase):
    def test_editar_tarea(self):
        notes = 'Línea 1 "con comillas" y \\barra\nLínea 2: dos puntos · ⚠\n- guion'
        nuevo, estado = V.editar_tarea(TAREAS, "T-005", {"notes": notes}, "2026-12-08")
        self.assertEqual(estado, "en_curso")
        self.assertIn("updated: 2026-12-08\ntasks:", nuevo)
        self.assertIn('notes: "no tocar"', nuevo)
        self.assertIn("en dos líneas", TAREAS)
        self.assertNotIn("en dos líneas", nuevo)
        datos = yaml_valido(nuevo)
        if datos is not None:
            t = {x["id"]: x for x in datos["tasks"]}
            self.assertEqual(t["T-005"]["notes"], notes)
            self.assertEqual(t["T-005"]["subtasks"][0]["status"], "hecho")
            self.assertEqual(t["T-005"]["agent_notes"], "x")
            self.assertEqual(t["T-004"]["updated"], "2026-12-01")
            self.assertEqual(t["T-006"]["title"], "siguiente")

    def test_editar_tarea_con_notes_en_bloque_y_lineas_en_blanco(self):
        viejo = '    notes: "viejo\n      en dos líneas"'
        self.assertIn(viejo, TAREAS)
        texto = TAREAS.replace(viejo, "    notes: |\n      párrafo uno\n\n      párrafo dos")
        nuevo, _ = V.editar_tarea(texto, "T-005", {"notes": "nuevo"}, "2026-12-08")
        self.assertNotIn("párrafo", nuevo)
        datos = yaml_valido(nuevo)
        if datos is not None:
            t = {x["id"]: x for x in datos["tasks"]}
            self.assertEqual(t["T-005"]["notes"], "nuevo")
            self.assertEqual(t["T-005"]["status"], "en_curso")

    def test_editar_tarea_sin_notes_y_tarea_ausente(self):
        nuevo, estado = V.editar_tarea(TAREAS, "T-006", {"notes": "hola"}, "2026-12-08")
        self.assertEqual(estado, "pendiente")
        self.assertIn('    status: pendiente\n    notes: "hola"', nuevo)
        if yaml_valido(nuevo) is not None:
            self.assertEqual(yaml_valido(nuevo)["tasks"][2]["notes"], "hola")
        self.assertEqual(V.editar_tarea(TAREAS, "T-099", {"notes": "x"}, "2026-12-08"), (None, None))

    def test_publicar_contra_remoto_de_prueba(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)

            def git(*a, cwd=None):
                return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout

            git("init", "-q", "--bare", "-b", "main", str(tmp / "remoto.git"))
            git("clone", "-q", str(tmp / "remoto.git"), str(tmp / "trabajo"))
            (tmp / "trabajo" / ".board").mkdir()
            (tmp / "trabajo" / ".board" / "tasks.yaml").write_text(TAREAS)
            for a in (("add", "."), ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "inicio"), ("push", "-q", "origin", "HEAD:main")):
                git(*a, cwd=tmp / "trabajo")
            git("clone", "-q", str(tmp / "remoto.git"), str(tmp / "vigilante"))
            git("config", "user.name", "vig", cwd=tmp / "vigilante")
            git("config", "user.email", "v@v", cwd=tmp / "vigilante")
            # mientras tanto alguien publica otro cambio en main: el vigilante debe partir de él, no pisarlo
            (tmp / "trabajo" / "OTRO.md").write_text("x")
            git("add", ".", cwd=tmp / "trabajo")
            git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "otro", cwd=tmp / "trabajo")
            git("push", "-q", "origin", "HEAD:main", cwd=tmp / "trabajo")

            tab = V.Tablero(tmp / "vigilante", "T-005")
            self.assertTrue(tab.publicar("Resumen nuevo", "prueba"))
            git("pull", "-q", cwd=tmp / "trabajo")
            texto = (tmp / "trabajo" / ".board" / "tasks.yaml").read_text()
            self.assertIn('notes: "Resumen nuevo"', texto)
            self.assertTrue((tmp / "trabajo" / "OTRO.md").exists())
            n = git("rev-list", "--count", "HEAD", cwd=tmp / "trabajo")
            self.assertTrue(tab.publicar("Resumen nuevo", "sin cambios"))   # nada que cambiar: no hay commit
            git("pull", "-q", cwd=tmp / "trabajo")
            self.assertEqual(git("rev-list", "--count", "HEAD", cwd=tmp / "trabajo"), n)


if __name__ == "__main__":
    unittest.main()
