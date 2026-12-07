import time
import unittest
from run import create_app
from modules.pruning.adapters.mock_adapter import MockVersionPrunerAdapter
from modules.pruning.service import PruningService


class TestPruningAsyncLive(unittest.TestCase):
    """Pruebas para la arquitectura asíncrona y reporte de progreso en vivo."""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config["TESTING"] = True
        cls.client = cls.app.test_client()
        cls.site_calidad_ti = "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI"

    def test_async_job_initialization_and_live_polling(self):
        """Verifica que start_pruning_job inicialice métricas y permita polling de progreso."""
        service = PruningService(adapter=MockVersionPrunerAdapter())

        job_id = service.start_pruning_job(
            site_key=self.site_calidad_ti,
            keep_last_n=1,
            is_simulation=True,
            max_workers=2
        )

        self.assertTrue(job_id.startswith("job_prune_"))

        # El job debe registrarse de inmediato en self._jobs
        job = service.get_job_status(job_id)
        self.assertIsNotNone(job)
        self.assertIn(job["status"], ["running", "completed"])
        self.assertGreater(job["total_files"], 0)

        # Esperar brevemente a que el hilo finalice
        max_wait = 5.0
        start = time.time()
        while time.time() - start < max_wait:
            job = service.get_job_status(job_id)
            if job["status"] == "completed":
                break
            time.sleep(0.05)

        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["percentage"], 100.0)
        self.assertEqual(job["processed_files"], job["total_files"])
        self.assertGreaterEqual(job["total_versions_pruned"], 0)
        self.assertIn("Se aplicó simulación de limpieza", job["message"])

    def test_api_async_simulate_and_status_endpoints(self):
        """Verifica los endpoints HTTP con async=True y polling en /status."""
        with self.client as c:
            with c.session_transaction() as sess:
                sess["user_id"] = 1
                sess["user_email"] = "mnavarroi@calidadpucp.pe"
                sess["user_role"] = "admin"
                sess["assigned_site_key"] = self.site_calidad_ti

            # 1. Petición asíncrona a /simulate
            resp = c.post(
                "/api/pruning/simulate",
                json={
                    "site_key": self.site_calidad_ti,
                    "keep_last_n": 1,
                    "async": True
                }
            )
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertTrue(data.get("success"))
            self.assertEqual(data.get("status"), "running")
            self.assertIn("job_id", data)

            job_id = data["job_id"]

            # 2. Consultar status vía GET /api/pruning/status
            time.sleep(0.3)
            status_resp = c.get(f"/api/pruning/status?job_id={job_id}&site={self.site_calidad_ti}")
            self.assertEqual(status_resp.status_code, 200)
            status_data = status_resp.get_json()
            self.assertTrue(status_data.get("success"))
            job_info = status_data["job"]
            self.assertEqual(job_info["job_id"], job_id)
            self.assertIn("processed_files", job_info)
            self.assertIn("total_files", job_info)
            self.assertIn("total_versions_pruned", job_info)
            self.assertIn("total_gb_freed", job_info)


if __name__ == "__main__":
    unittest.main()
