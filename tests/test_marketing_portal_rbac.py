import unittest
from run import create_app
from modules.sites.definitions.marketing import MarketingSite
from modules.sites.definitions.calidad_ti import CalidadTISite


class TestMarketingPortalRBAC(unittest.TestCase):
    """Pruebas de certificación del portal de Marketing y aislamiento estricto RBAC."""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config["TESTING"] = True
        cls.client = cls.app.test_client()
        cls.mkt_site = MarketingSite()
        cls.calidad_site = CalidadTISite()

    def test_01_marketing_user_login(self):
        """Verifica que marketing@calidadpucp.pe inicie sesión con éxito."""
        res = self.client.post("/login", json={
            "email": "marketing@calidadpucp.pe",
            "password": "marketing123"
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["user"]["assigned_site_key"], self.mkt_site.site_key)
        self.assertEqual(data["redirect"], "/dashboard/marketing")

    def test_02_marketing_dashboard_view(self):
        """Verifica que el dashboard renderice el sitio de Marketing Calidad."""
        self.client.post("/login", json={
            "email": "marketing@calidadpucp.pe",
            "password": "marketing123"
        })
        # La raíz redirige al dashboard de marketing
        res_root = self.client.get("/")
        self.assertEqual(res_root.status_code, 302)
        self.assertIn("/dashboard/marketing", res_root.headers["Location"])

        # Acceso directo a /dashboard/marketing
        res = self.client.get("/dashboard/marketing")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("Marketing Calidad", html)
        self.assertIn(self.mkt_site.url, html)

    def test_03_marketing_site_data_api(self):
        """Verifica que /api/site/data devuelva los metadatos del sitio de Marketing."""
        self.client.post("/login", json={
            "email": "marketing@calidadpucp.pe",
            "password": "marketing123"
        })
        res = self.client.get("/api/site/data")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()["data"]
        self.assertEqual(data["site"]["site_key"], self.mkt_site.site_key)
        self.assertEqual(data["site"]["name"], self.mkt_site.name)

    def test_04_marketing_cannot_access_calidad_ti(self):
        """Verifica que el operador de Marketing reciba HTTP 403 al solicitar datos o dashboard de Calidad TI."""
        self.client.post("/login", json={
            "email": "marketing@calidadpucp.pe",
            "password": "marketing123"
        })
        # API 403
        res = self.client.get(f"/api/site/data?site={self.calidad_site.site_key}")
        self.assertEqual(res.status_code, 403)
        # Dashboard Web 403
        res_web = self.client.get("/dashboard/calidad-ti")
        self.assertEqual(res_web.status_code, 403)

    def test_05_calidad_cannot_access_marketing(self):
        """Verifica que el operador de Calidad reciba HTTP 403 al solicitar datos o dashboard de Marketing."""
        self.client.post("/login", json={
            "email": "mnavarroi@calidadpucp.pe",
            "password": "admin123"
        })
        # API 403
        res = self.client.get(f"/api/site/data?site={self.mkt_site.site_key}")
        self.assertEqual(res.status_code, 403)
        # Dashboard Web 403
        res_web = self.client.get("/dashboard/marketing")
        self.assertEqual(res_web.status_code, 403)

    def test_06_marketing_sse_stream_isolation(self):
        """Verifica que un operador de Marketing sea rechazado con 403 al escuchar SSE de otro sitio."""
        self.client.post("/login", json={
            "email": "marketing@calidadpucp.pe",
            "password": "marketing123"
        })
        res = self.client.get(f"/api/events/stream?site={self.calidad_site.site_key}")
        self.assertEqual(res.status_code, 403)


if __name__ == "__main__":
    unittest.main()
