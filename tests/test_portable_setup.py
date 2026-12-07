"""Prueba aislada de arranque limpio multi-empresa con /setup único y cifrado de credenciales."""
import os
import tempfile
import unittest
from pathlib import Path

if "core.database" in __import__("sys").modules:
    raise RuntimeError("Ejecute esta suite de forma aislada antes de importar core.database")

_temp_dir = tempfile.TemporaryDirectory(prefix="sp-portable-tests-")
os.environ["SP_SYSTEM_DATABASE_PATH"] = str(Path(_temp_dir.name) / "portable.sqlite3")
os.environ["SEED_DEMO_DEFAULTS"] = "false"
os.environ["INITIAL_ADMIN_EMAIL"] = ""
os.environ["INITIAL_ADMIN_PASSWORD"] = ""

from modules.sites.registry import site_registry
from run import create_app


class TestPortableMultiCompanySetup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config["TESTING"] = True
        cls.client = cls.app.test_client()

    def test_01_first_run_setup_and_permanent_lock(self):
        # No debe haber sitios precargados por defecto
        self.assertEqual(len(site_registry.list_sites(include_inactive=True)), 0)

        with self.client as c:
            # Sin usuarios: GET /login redirige a /setup
            r_login = c.get("/login")
            self.assertEqual(r_login.status_code, 302)
            self.assertIn("/setup", r_login.location)

            # GET /setup muestra la pantalla de configuración inicial
            r_setup = c.get("/setup")
            self.assertEqual(r_setup.status_code, 200)
            self.assertIn("Configuración inicial del Superadministrador", r_setup.get_data(as_text=True))

            # Contraseñas distintas debe fallar (400)
            r_bad = c.post("/setup", json={
                "full_name": "Admin Empresa",
                "email": "ceo@otraempresa.com",
                "password": "Password123#",
                "confirm_password": "OtraPassword"
            })
            self.assertEqual(r_bad.status_code, 400)

            # Creación válida del primer superadmin
            r_ok = c.post("/setup", json={
                "full_name": "Admin Empresa",
                "email": "ceo@otraempresa.com",
                "password": "Password123#",
                "confirm_password": "Password123#"
            })
            self.assertEqual(r_ok.status_code, 200)
            self.assertTrue(r_ok.get_json()["success"])
            self.assertEqual(r_ok.get_json()["redirect"], "/admin")

            # Ya autenticado en /admin
            self.assertEqual(c.get("/admin").status_code, 200)

            # /setup queda bloqueado para siempre
            r_get_locked = c.get("/setup")
            self.assertEqual(r_get_locked.status_code, 302)
            self.assertIn("/login", r_get_locked.location)

            r_post_locked = c.post("/setup", json={
                "full_name": "Hacker",
                "email": "hacker@evil.com",
                "password": "Password123#",
                "confirm_password": "Password123#"
            })
            self.assertEqual(r_post_locked.status_code, 403)

    def test_02_credentials_api_masks_secret_and_encrypts_at_rest(self):
        import config.settings as settings
        import modules.admin.routes as admin_routes

        temp_creds = Path(_temp_dir.name) / "graph_credentials.json"
        orig_file = admin_routes.GRAPH_CONFIG_FILE
        admin_routes.GRAPH_CONFIG_FILE = temp_creds
        settings.GRAPH_CONFIG_FILE = temp_creds

        try:
            with self.client as c:
                c.post("/login", json={"email": "ceo@otraempresa.com", "password": "Password123#"})

                r0 = c.get("/api/admin/credentials")
                self.assertEqual(r0.status_code, 200)
                self.assertFalse(r0.get_json()["configured"])

                r1 = c.put("/api/admin/credentials", json={
                    "tenant_id": "11111111-1111-1111-1111-111111111111",
                    "client_id": "22222222-2222-2222-2222-222222222222",
                    "client_secret": "SuperSecretValue9999"
                })
                self.assertEqual(r1.status_code, 200)
                self.assertTrue(r1.get_json()["success"])

                r2 = c.get("/api/admin/credentials")
                d2 = r2.get_json()
                self.assertTrue(d2["configured"])
                self.assertTrue(d2["encrypted"])
                self.assertEqual(d2["tenant_id"], "11111111-1111-1111-1111-111111111111")
                self.assertNotIn("SuperSecretValue9999", str(d2))

                raw_disk = temp_creds.read_text(encoding="utf-8")
                self.assertNotIn("SuperSecretValue9999", raw_disk)
                self.assertNotIn("11111111-1111-1111-1111-111111111111", raw_disk)
                self.assertIn("enc:", raw_disk)
        finally:
            admin_routes.GRAPH_CONFIG_FILE = orig_file
            settings.GRAPH_CONFIG_FILE = orig_file


if __name__ == "__main__":
    unittest.main()
