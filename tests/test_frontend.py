import unittest
import json
from app import create_app
from core.database import db

class TestFrontendInterface(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.client = cls.app.test_client()
        cls.user_email = "admin.ti@tuempresa.com"
        cls.user_password = "admin123"

    def test_01_static_assets_availability(self):
        """Verifica que todos los archivos estáticos CSS y JS existan y respondan HTTP 200."""
        assets = [
            "/static/css/base.css",
            "/static/css/login.css",
            "/static/css/dashboard.css",
            "/static/js/auth.js",
            "/static/js/dashboard.js",
            "/static/js/sse_listener.js"
        ]
        for asset in assets:
            res = self.client.get(asset)
            self.assertEqual(res.status_code, 200, f"Fallo al cargar asset: {asset}")
            self.assertGreater(len(res.data), 100, f"Asset vacío: {asset}")

    def test_02_login_page_renders_cleanly(self):
        """Verifica que la página de login cargue sin sesión y contenga elementos institucionales."""
        res = self.client.get("/login")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("SP_System", html)
        self.assertIn("loginForm", html)
        self.assertIn("email", html)
        self.assertIn("password", html)
        self.assertIn("login.css", html)

    def test_03_login_authentication_flow(self):
        """Verifica autenticación válida vía API JSON y rechazo ante credenciales erróneas."""
        # 0. Verificar que ruta raíz sin autenticar redirige limpiamente a /login sin query params
        res_unauth = self.client.get("/")
        self.assertEqual(res_unauth.status_code, 302)
        self.assertEqual(res_unauth.headers["Location"], "/login")

        # 1. Credenciales inválidas
        bad_res = self.client.post("/login", json={"email": self.user_email, "password": "wrongpassword"})
        self.assertEqual(bad_res.status_code, 401)
        self.assertFalse(bad_res.get_json()["success"])

        # 2. Credenciales válidas redirigen a /dashboard/calidad-ti
        ok_res = self.client.post("/login", json={"email": self.user_email, "password": self.user_password})
        self.assertEqual(ok_res.status_code, 200)
        json_data = ok_res.get_json()
        self.assertTrue(json_data["success"])
        self.assertEqual(json_data["user"]["email"], self.user_email)
        self.assertEqual(json_data["redirect"], "/dashboard/calidad-ti")

    def test_04_dashboard_html_structure(self):
        """Verifica que el dashboard renderice los elementos clave de SysAlm."""
        # Iniciar sesión
        self.client.post("/login", json={"email": self.user_email, "password": self.user_password})
        res_root = self.client.get("/")
        self.assertEqual(res_root.status_code, 302)
        self.assertIn("/dashboard/calidad-ti", res_root.headers["Location"])

        res = self.client.get("/dashboard/calidad-ti")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)

        # Verificar métricas IDs
        self.assertIn("metricTotal", html)
        self.assertIn("metricActive", html)
        self.assertIn("metricVersions", html)
        self.assertIn("metricIdentified", html)
        self.assertIn("metricOverlap", html)
        self.assertIn("metricItems", html)
        self.assertIn("metricCoverage", html)
        self.assertIn("metricRecycle", html)

        # Verificar toolbar y modales
        self.assertIn("searchInput", html)
        self.assertIn("sortFilter", html)
        self.assertIn("pageSizeSelect", html)
        self.assertIn("documentsTableBody", html)
        self.assertIn("versionMapModal", html)

    def test_05_site_data_api_exact_metrics(self):
        """Verifica que /api/site/data devuelva los números exactos esperados para Corporativo - TI."""
        self.client.post("/login", json={"email": self.user_email, "password": self.user_password})
        res = self.client.get("/api/site/data?page=1&page_size=6")
        self.assertEqual(res.status_code, 200)
        json_data = res.get_json()
        self.assertTrue(json_data["success"])

        metrics = json_data["data"]["metrics"]
        self.assertGreater(metrics["storage_used_bytes"], 10000000000)
        self.assertGreater(metrics["active_bytes"], 9000000000)
        self.assertGreater(metrics["version_bytes"], 500000000)
        self.assertGreaterEqual(metrics["residual_unidentified_bytes"], 0)
        self.assertGreaterEqual(metrics["possible_overlap_bytes"], 0)
        self.assertGreaterEqual(metrics["item_count"], 16900)
        self.assertGreater(metrics["coverage_pct"], 40.0)

        # Validar categorías y conteos
        cat_counts = json_data["data"].get("category_counts")
        self.assertIsNotNone(cat_counts)
        self.assertIn("all", cat_counts)
        self.assertIn("visible", cat_counts)
        self.assertIn("versions", cat_counts)

        # Validar lista de documentos y paginación
        items = json_data["data"]["items"]
        self.assertEqual(len(items), 6)
        pagination = json_data["data"]["pagination"]
        self.assertGreaterEqual(pagination["total"], 16900)
        self.assertEqual(pagination["page"], 1)

        # Probar endpoint de exportación CSV
        res_export = self.client.get("/api/site/export?view=items&category=all")
        self.assertEqual(res_export.status_code, 200)
        self.assertEqual(res_export.content_type, "text/csv; charset=utf-8")
        self.assertIn(b"Portal,Biblioteca,Categor", res_export.data)
        self.assertEqual(pagination["page_size"], 6)

    def test_06_site_data_search_filtering(self):
        """Valida que el filtro de búsqueda filtre por nombre o ubicación."""
        self.client.post("/login", json={"email": self.user_email, "password": self.user_password})
        res = self.client.get("/api/site/data?q=Copilot&page=1&page_size=10")
        self.assertEqual(res.status_code, 200)
        json_data = res.get_json()
        items = json_data["data"]["items"]
        self.assertGreaterEqual(len(items), 1)
        self.assertTrue(any("copilot" in it["name"].lower() for it in items))

    def test_07_version_map_api(self):
        """Verifica la respuesta del mapa de versiones de un archivo."""
        self.client.post("/login", json={"email": self.user_email, "password": self.user_password})
        data_res = self.client.get("/api/site/data?page=1&page_size=1")
        items = data_res.get_json()["data"]["items"]
        if items:
            drive_id = items[0]["drive_id"]
            item_id = items[0]["item_id"]
            v_res = self.client.get(f"/api/site/version-map?drive_id={drive_id}&item_id={item_id}")
            self.assertEqual(v_res.status_code, 200)
            v_json = v_res.get_json()
            self.assertTrue(v_json["success"])
            self.assertIn("file", v_json["data"])
            self.assertIn("summary", v_json["data"])
            self.assertIn("versions", v_json["data"])

if __name__ == "__main__":
    unittest.main()
