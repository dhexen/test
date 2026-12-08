"""Tests del vigilante: python3 -I -m unittest red/test_vigilante.py (o python3 red/test_vigilante.py)."""
import importlib.util, json, os, subprocess, tempfile, unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("vig", os.path.join(AQUI, "vigilante-red.py"))
V = importlib.util.module_from_spec(spec)
spec.loader.exec_module(V)

YAML = '''project: test
updated: 2026-12-01
tasks:
  - id: T-004
    title: "otra"
    status: hecho
    notes: "no tocar"
    updated: 2026-12-01
  - id: T-005
    title: "micro cortes"
    status: en_curso
    notes: "viejo
      multilínea"
    updated: 2026-12-01
    subtasks:
      - title: "x"
        status: hecho
        notes: "de subtarea"
  - id: T-006
    title: "sin notes"
    status: pendiente
    updated: 2026-12-01
'''


def _w(p, t):
    with open(p, "w") as f:
        f.write(t)


def yaml_ok(path):
    r = subprocess.run(["ruby", "-ryaml", "-rjson", "-e", "puts JSON.dump(YAML.safe_load(File.read(ARGV[0]), permitted_classes: [Date]))", path], capture_output=True, text=True)
    return json.loads(r.stdout) if r.returncode == 0 else None


class TestYaml(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, "t.yaml")
        _w(self.p, YAML)

    def test_reemplaza_notes_y_respeta_el_resto(self):
        V.actualizar_tarea(self.p, "T-005", 'línea 1\n- "cita"', "2026-12-09")
        y = yaml_ok(self.p)
        if y is None:
            self.skipTest("sin ruby para validar YAML")
        t = {x["id"]: x for x in y["tasks"]}
        self.assertEqual(t["T-005"]["notes"], 'línea 1\n- "cita"')
        self.assertEqual(t["T-005"]["updated"], "2026-12-09")
        self.assertEqual(y["updated"], "2026-12-09")
        self.assertEqual(t["T-004"]["notes"], "no tocar")
        self.assertEqual(t["T-004"]["updated"], "2026-12-01")
        self.assertEqual(t["T-005"]["subtasks"][0]["notes"], "de subtarea")
        self.assertNotIn("notes", t["T-006"])

    def test_inserta_notes_si_no_existe(self):
        V.actualizar_tarea(self.p, "T-006", "hola", "2026-12-09")
        y = yaml_ok(self.p)
        if y is None:
            self.skipTest("sin ruby")
        t = {x["id"]: x for x in y["tasks"]}
        self.assertEqual(t["T-006"]["notes"], "hola")
        self.assertEqual(t["T-006"]["updated"], "2026-12-09")

    def test_tarea_inexistente(self):
        with self.assertRaises(ValueError):
            V.actualizar_tarea(self.p, "T-999", "x", "2026-12-09")


class TestDetector(unittest.TestCase):
    def nuevo(self):
        d = tempfile.mkdtemp()
        inc = V.Incidencias(d)
        return V.Detector(inc), inc

    def tick(self, det, t, gw, e1, e2):
        for dest, r in (("puerta_enlace", gw), ("1.1.1.1", e1), ("8.8.8.8", e2)):
            det.muestra(dest, t, r)
        det.evaluar(t)

    def test_sin_fallos_no_hay_incidencias(self):
        det, inc = self.nuevo()
        for t in range(300):
            self.tick(det, t, .5, 9, 11)
        self.assertEqual(inc.todas, [])

    def test_perdida_local_se_abre_y_se_cierra(self):
        det, inc = self.nuevo()
        for t in range(10):
            self.tick(det, t, .5, 9, 11)
        for t in range(10, 14):
            self.tick(det, t, None, None, None)
        self.assertEqual([i["tipo"] for i in inc.todas], ["perdida_local"])  # y no «externa»: la causa es local
        for t in range(14, 25):
            self.tick(det, t, .5, 9, 11)
        self.assertIsNotNone(inc.todas[0]["fin"])
        self.assertEqual(inc.abiertas, {})

    def test_perdida_externa_con_router_sano(self):
        det, inc = self.nuevo()
        for t in range(10):
            self.tick(det, t, .5, 9, 11)
        for t in range(10, 16):
            self.tick(det, t, .5, None, None)
        self.assertEqual([i["tipo"] for i in inc.todas], ["perdida_externa"])
        for t in range(16, 24):
            self.tick(det, t, .5, 9, 11)
        self.assertEqual(inc.abiertas, {})

    def test_el_corte_largo_escala_a_alta_y_avisa(self):
        det, inc = self.nuevo()
        avisos = []
        inc.avisar = lambda *a: avisos.append(a)
        for t in range(10):
            self.tick(det, t, .5, 9, 11)
        for t in range(10, 13):
            self.tick(det, t, None, None, None)
        self.assertEqual(inc.todas[0]["severidad"], "media")
        self.assertEqual(avisos, [])
        for t in range(13, 25):
            self.tick(det, t, None, None, None)
        self.assertEqual(inc.todas[0]["severidad"], "alta")
        self.assertEqual(len(avisos), 1)

    def test_un_solo_paquete_perdido_no_es_incidencia(self):
        det, inc = self.nuevo()
        for t in range(50):
            self.tick(det, t, None if t == 20 else .5, 9, 11)
        self.assertEqual(inc.todas, [])

    def test_microcortes_sueltos_se_agrupan(self):
        det, inc = self.nuevo()
        for t in range(1000000, 1000300):
            self.tick(det, t, None if t % 60 == 30 else .5, 9, 11)  # 1 pérdida suelta cada minuto, nunca 2 seguidas
        self.assertEqual([i["tipo"] for i in inc.todas], ["microcortes"])

    def test_un_destino_caido(self):
        det, inc = self.nuevo()
        for t in range(40):
            self.tick(det, t, .5, 9 if t < 10 else None, 11)
        self.assertEqual([i["tipo"] for i in inc.todas], ["destino_inalcanzable"])

    def test_latencia_alta_sostenida(self):
        det, inc = self.nuevo()
        for t in range(200):
            self.tick(det, t, .5, 9, 11)
        for t in range(200, 205):
            self.tick(det, t, .5, 400, 11)
        self.assertEqual([i["tipo"] for i in inc.todas], ["latencia_alta"])

    def test_suspension_no_genera_falsos_cortes(self):
        det, inc = self.nuevo()
        for t in range(10):
            self.tick(det, t, .5, 9, 11)
        det.suspension(10, 3000)
        for t in (3001, 3002, 3003, 3004):  # pings atrasados/perdidos justo al despertar
            self.tick(det, t, None, None, None)
        self.assertEqual([i["tipo"] for i in inc.todas], ["equipo_suspendido"])


class TestPublicar(unittest.TestCase):
    def sh(self, *c, cwd=None):
        subprocess.run(c, cwd=cwd, check=True, capture_output=True)

    def test_commit_y_push_solo_de_tasks_yaml(self):
        d = tempfile.mkdtemp()
        bare, a, b = (os.path.join(d, x) for x in ("bare.git", "a", "b"))
        self.sh("git", "init", "-q", "--bare", "-b", "main", bare)
        self.sh("git", "clone", "-q", bare, a)
        for r in (a,):
            self.sh("git", "config", "user.email", "t@t", cwd=r)
            self.sh("git", "config", "user.name", "t", cwd=r)
        os.makedirs(os.path.join(a, ".board"))
        _w(os.path.join(a, ".board/tasks.yaml"), YAML)
        self.sh("git", "checkout", "-q", "-B", "main", cwd=a)
        self.sh("git", "add", ".", cwd=a)
        self.sh("git", "commit", "-q", "-m", "ini", cwd=a)
        self.sh("git", "push", "-q", "-u", "origin", "main", cwd=a)
        _w(os.path.join(a, "otro.txt"), "sin commitear")  # cambio ajeno: no debe entrar
        ok = V.publicar_tablero(a, "T-005", "Incidencias: 1", "Red: prueba", lambda m: None)
        self.assertTrue(ok)
        self.sh("git", "clone", "-q", bare, b)
        with open(os.path.join(b, ".board/tasks.yaml")) as f:
            txt = f.read()
        self.assertIn("Incidencias: 1", txt)
        self.assertFalse(os.path.exists(os.path.join(b, "otro.txt")))

    def test_no_toca_tasks_yaml_con_cambios_sin_guardar(self):
        d = tempfile.mkdtemp()
        self.sh("git", "init", "-q", "-b", "main", d)
        self.sh("git", "config", "user.email", "t@t", cwd=d)
        self.sh("git", "config", "user.name", "t", cwd=d)
        os.makedirs(os.path.join(d, ".board"))
        p = os.path.join(d, ".board/tasks.yaml")
        _w(p, YAML)
        self.sh("git", "add", ".", cwd=d)
        self.sh("git", "commit", "-q", "-m", "i", cwd=d)
        _w(p, YAML + "# edición manual\n")
        self.assertFalse(V.publicar_tablero(d, "T-005", "x", "m", lambda m: None))
        with open(p) as f:
            self.assertIn("edición manual", f.read())

    def test_no_publica_fuera_de_la_rama_principal(self):
        d = tempfile.mkdtemp()
        self.sh("git", "init", "-q", "-b", "feature", d)
        self.assertFalse(V.publicar_tablero(d, "T-005", "x", "m", lambda m: None))


if __name__ == "__main__":
    unittest.main()
