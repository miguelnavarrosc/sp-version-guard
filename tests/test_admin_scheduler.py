"""Pruebas aisladas para Panel Superadmin, Scheduler Automático y Logs de Poda."""
import datetime
import os
import tempfile
import time
import unittest
from pathlib import Path

if "core.database" in __import__("sys").modules:
    raise RuntimeError("Ejecute esta suite de forma aislada antes de importar core.database")

_temp_dir = tempfile.TemporaryDirectory(prefix="sp-admin-tests-")
os.environ["SP_SYSTEM_DATABASE_PATH"] = str(Path(_temp_dir.name) / "test_admin.sqlite3")
os.environ["SEED_DEMO_DEFAULTS"] = "true"

from core.database import db
from modules.pruning.scheduler import pruning_scheduler
from run import create_app


class TestAdminAndScheduler(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config["TESTING"] = True
        cls.client = cls.app.test_client()
        cls.site_ti = "https://tuempresa.sharepoint.com/sites/Corporativo-TI"

        # Sembrar un archivo con 3 versiones en la BD temporal para probar poda + item logs
        with db.session_scope() as conn:
            conn.execute("""
                INSERT INTO files (drive_id, item_id, site_key, library, category, name, active_bytes, version_status, version_count, version_bytes, parent_path, status)
                VALUES ('drv1', 'itm1', ?, 'Documentos', 'visible', 'Manual_Prueba.docx', 1024, 'complete', 2, 2048, '/Documentos', 'active')
            """, (cls.site_ti,))
            conn.execute("""
                INSERT INTO file_versions (drive_id, item_id, version_id, version_order, size_bytes, last_modified, modified_by, is_current)
                VALUES
                    ('drv1', 'itm1', '3.0', 0, 1024, '2026-12-01T10:00:00Z', 'user@tuempresa.com', 1),
                    ('drv1', 'itm1', '2.0', 1, 1024, '2026-11-20T10:00:00Z', 'user@tuempresa.com', 0),
                    ('drv1', 'itm1', '1.0', 2, 1024, '2026-11-10T10:00:00Z', 'user@tuempresa.com', 0)
            """)

    def test_01_superadmin_login_and_rbac(self):
        with self.client as c:
            # 1. Login superadmin con credenciales solicitadas
            res = c.post("/login", json={
                "email": "superadmin@tuempresa.com",
                "password": "Calidad2026#"
            })
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertTrue(data["success"])
            self.assertEqual(data["user"]["role"], "superadmin")
            self.assertEqual(data["redirect"], "/admin")

            # 2. Acceso a /admin y /api/admin/users
            admin_page = c.get("/admin")
            self.assertEqual(admin_page.status_code, 200)
            self.assertIn("Panel de Administración Global", admin_page.get_data(as_text=True))

            users_res = c.get("/api/admin/users")
            self.assertEqual(users_res.status_code, 200)
            emails = [u["email"] for u in users_res.get_json()["users"]]
            self.assertIn("superadmin@tuempresa.com", emails)

    def test_02_non_superadmin_blocked_from_admin(self):
        with self.client as c:
            res = c.post("/login", json={
                "email": "admin.ti@tuempresa.com",
                "password": "admin123"
            })
            self.assertEqual(res.status_code, 200)
            api_res = c.get("/api/admin/users")
            self.assertEqual(api_res.status_code, 403)

    def test_03_schedule_worker_simulation_and_item_logs(self):
        with self.client as c:
            c.post("/login", json={"email": "superadmin@tuempresa.com", "password": "Calidad2026#"})

            # Guardar regla para Viernes (4) a las 22:00 en modo Simulación conservando 1 versión
            put_res = c.put("/api/admin/schedules", json={
                "site_key": self.site_ti,
                "enabled": True,
                "mode": "simulation",
                "keep_last_n": 1,
                "days_of_week": ["4"],
                "run_time": "22:00",
                "min_keep_versions": 3,
                "allow_site_admin_edit": True
            })
            self.assertEqual(put_res.status_code, 200)
            self.assertTrue(put_res.get_json()["success"])

            # Simular reloj en Jueves 22:00 -> NO debe disparar
            thu = datetime.datetime(2026, 12, 3, 22, 0)  # weekday=3
            self.assertEqual(pruning_scheduler.check_and_run_due_schedules(thu), [])

            # Simular reloj en Viernes 22:00 -> SÍ debe disparar
            fri = datetime.datetime(2026, 12, 4, 22, 0)  # weekday=4
            jobs = pruning_scheduler.check_and_run_due_schedules(fri)
            self.assertEqual(len(jobs), 1)
            job_id = jobs[0]

            # Segunda llamada en el mismo minuto -> no debe duplicar
            self.assertEqual(pruning_scheduler.check_and_run_due_schedules(fri), [])

            # Esperar brevemente a que el hilo termine
            time.sleep(0.5)

            # Verificar logs de ejecución y detalle de registros
            logs_res = c.get(f"/api/pruning/logs?site={self.site_ti}")
            self.assertEqual(logs_res.status_code, 200)
            logs = logs_res.get_json()["logs"]
            self.assertTrue(any(l["job_id"] == job_id and l["trigger_type"] == "scheduled" and l["mode"] == "simulation" for l in logs))

            items_res = c.get(f"/api/pruning/logs/{job_id}/items")
            self.assertEqual(items_res.status_code, 200)
            items = items_res.get_json()["items"]
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["file_name"], "Manual_Prueba.docx")
            self.assertEqual(items[0]["version_id"], "1.0")
            self.assertEqual(items[0]["action_status"], "simulated")

    def test_04_hybrid_site_admin_edit_respects_floor(self):
        with self.client as c:
            c.post("/login", json={"email": "admin.ti@tuempresa.com", "password": "admin123"})
            # Admin del sitio intenta poner 1 versión, pero min_keep_versions=3 -> debe clamp a 3
            res = c.put("/api/pruning/schedule", json={"site_key": self.site_ti, "keep_last_n": 1})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.get_json()["keep_last_n"], 3)

    def test_05_delete_site_requires_superadmin_and_removes_site(self):
        broken_url = "https://tuempresa.sharepoint.com/sites/Marketing/SitePages/CollabHome.aspx"
        with db.session_scope() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO sites (site_key, name, url, site_id, storage_quota_bytes, slug, status)
                VALUES (?, ?, ?, '', 26843545600, 'collabhome-aspx', 'inactive')
                """,
                (broken_url, "Marketing Roto", broken_url),
            )
        from modules.sites.registry import site_registry
        site_registry.reload_from_db()
        self.assertIsNotNone(site_registry.get(broken_url))

        with self.client as c:
            # Non-superadmin cannot delete
            c.post("/login", json={"email": "admin.ti@tuempresa.com", "password": "admin123"})
            forbidden = c.delete("/api/admin/sites", json={"site_key": broken_url})
            self.assertEqual(forbidden.status_code, 403)

            # Superadmin deletes site cleanly
            c.post("/login", json={"email": "superadmin@tuempresa.com", "password": "Calidad2026#"})
            ok = c.delete("/api/admin/sites", json={"site_key": broken_url})
            self.assertEqual(ok.status_code, 200)
            self.assertTrue(ok.get_json()["success"])
            self.assertIsNone(site_registry.get(broken_url))


if __name__ == "__main__":
    unittest.main()
