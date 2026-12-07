import json
import unittest
from run import create_app
from modules.sites.definitions.calidad_ti import CalidadTISite

class TestBackendModules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config["TESTING"] = True
        cls.client = cls.app.test_client()
        cls.site_key = CalidadTISite().site_key

    def test_01_health_check(self):
        """Verifica que el servicio responda /health."""
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "healthy")
        self.assertEqual(data["mode"], "read_only")

    def test_02_unauthenticated_redirect(self):
        """Verifica que rutas protegidas redirijan a /login."""
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login", resp.headers["Location"])

    def test_03_login_and_me(self):
        """Verifica inicio de sesión con mnavarroi@calidadpucp.pe y consulta a /me."""
        # Intento con password incorrecto
        resp_bad = self.client.post("/login", json={"email": "mnavarroi@calidadpucp.pe", "password": "wrong"}, content_type="application/json")
        self.assertEqual(resp_bad.status_code, 401)

        # Login correcto
        resp = self.client.post("/login", json={"email": "mnavarroi@calidadpucp.pe", "password": "admin123"}, content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["user"]["email"], "mnavarroi@calidadpucp.pe")

        # Consultar /me
        resp_me = self.client.get("/me")
        self.assertEqual(resp_me.status_code, 200)
        me_data = resp_me.get_json()
        self.assertEqual(me_data["user"]["email"], "mnavarroi@calidadpucp.pe")
        self.assertEqual(me_data["user"]["role"], "admin")

    def test_04_site_endpoints(self):
        """Verifica consulta de sitios y métricas de Calidad - TI."""
        # Login
        self.client.post("/login", json={"email": "mnavarroi@calidadpucp.pe", "password": "admin123"}, content_type="application/json")

        # Listar sitios
        resp = self.client.get("/sites/list")
        self.assertEqual(resp.status_code, 200)
        sites = resp.get_json()["sites"]
        self.assertGreaterEqual(len(sites), 1)

        # Detalle de sitio por slug 'calidad-ti'
        resp_calidad = self.client.get("/sites/calidad-ti")
        self.assertEqual(resp_calidad.status_code, 200)
        calidad_data = resp_calidad.get_json()
        self.assertEqual(calidad_data["site"]["name"], "Calidad - TI")
        self.assertGreaterEqual(calidad_data["storage"]["counts"]["total_files"], 16977)
        self.assertGreaterEqual(calidad_data["storage"]["counts"]["total_versions"], 15000)

        # Bibliotecas
        resp_libs = self.client.get("/sites/calidad-ti/libraries")
        self.assertEqual(resp_libs.status_code, 200)
        self.assertEqual(len(resp_libs.get_json()["libraries"]), 4)

        # Archivos paginados
        resp_files = self.client.get("/sites/calidad-ti/files?page=1&per_page=10")
        self.assertEqual(resp_files.status_code, 200)
        files_data = resp_files.get_json()
        self.assertGreaterEqual(files_data["pagination"]["total_items"], 16977)
        self.assertEqual(len(files_data["files"]), 10)

        # Versiones de un archivo con versiones
        first_file_id = files_data["files"][0]["item_id"]
        resp_versions = self.client.get(f"/sites/calidad-ti/files/{first_file_id}/versions")
        self.assertEqual(resp_versions.status_code, 200)

    def test_05_events_log(self):
        """Verifica consulta de event_log."""
        self.client.post("/login", json={"email": "mnavarroi@calidadpucp.pe", "password": "admin123"}, content_type="application/json")
        resp = self.client.get(f"/events/log?site={self.site_key}")
        self.assertEqual(resp.status_code, 200)
        log_data = resp.get_json()
        self.assertTrue(log_data["success"])
        self.assertGreater(len(log_data["events"]), 0)

if __name__ == "__main__":
    unittest.main()
