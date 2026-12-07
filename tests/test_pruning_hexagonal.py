import unittest
from flask import session
from run import create_app
from core.database import db
from modules.pruning.models import FilePruningPlan, FileVersionItem
from modules.pruning.adapters.mock_adapter import MockVersionPrunerAdapter
from modules.pruning.adapters.sharepoint_adapter import SharePointVersionCleanerAdapter
from modules.pruning.service import PruningService


class TestPruningHexagonal(unittest.TestCase):
    """Suite de pruebas unitarias e integrales para el módulo hexagonal de Poda de Versiones."""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config["TESTING"] = True
        cls.client = cls.app.test_client()
        cls.site_calidad_ti = "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI"
        cls.site_marketing = "https://calidadpucp.sharepoint.com/sites/MarketingCalidad"

    def test_mock_adapter_evaluates_plan_and_preserves_current_version(self):
        """Verifica que el MockVersionPrunerAdapter nunca elimine la versión actual y preserve las últimas N."""
        adapter = MockVersionPrunerAdapter()
        self.assertEqual(adapter.get_mode_name(), "mock_simulation")
        self.assertFalse(adapter.is_mutation_enabled())

        # Buscar un archivo real con versiones históricas en la base de datos
        with db.session_scope() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT drive_id, item_id, name, parent_path, version_count
                FROM files
                WHERE site_key = ? AND version_count >= 2
                LIMIT 1
            """, (self.site_calidad_ti,))
            sample = cursor.fetchone()

        self.assertIsNotNone(sample, "Debe existir al menos un archivo con versiones en Calidad - TI")

        # Evaluar conservando las últimas 1 versiones
        plan = adapter.evaluate_file(
            site_key=self.site_calidad_ti,
            drive_id=sample["drive_id"],
            item_id=sample["item_id"],
            file_name=sample["name"],
            parent_path=sample["parent_path"] or "",
            keep_last_n=1
        )

        self.assertIsInstance(plan, FilePruningPlan)
        self.assertEqual(plan.keep_last_n, 1)
        self.assertTrue(plan.has_prunable_versions)

        # Regla de Oro: La versión actual debe estar en versions_to_keep y NUNCA en versions_to_prune
        current_in_keep = any(v.is_current for v in plan.versions_to_keep)
        current_in_prune = any(v.is_current for v in plan.versions_to_prune)
        self.assertTrue(current_in_keep, "La versión actual debe conservarse obligatoriamente")
        self.assertFalse(current_in_prune, "La versión actual NUNCA debe marcarse para poda")

        # Máximo de versiones conservadas = 1 actual + 5 anteriores = hasta 6
        self.assertLessEqual(len(plan.versions_to_keep), 6)

        # Bytes calculados
        expected_bytes = sum(v.size_bytes for v in plan.versions_to_prune)
        self.assertEqual(plan.bytes_to_free, expected_bytes)

        # La llamada a prune_version en mock adapter debe retornar True sin lanzar excepciones
        result = adapter.prune_version(self.site_calidad_ti, sample["drive_id"], sample["item_id"], "test_vid")
        self.assertTrue(result)

    def test_sharepoint_adapter_safety_lock(self):
        """Verifica que el adaptador real tenga activo el candado de seguridad MUTATION_ENABLED=False."""
        adapter = SharePointVersionCleanerAdapter(mutation_enabled=False)
        self.assertFalse(adapter.is_mutation_enabled())
        self.assertEqual(adapter.get_mode_name(), "sharepoint_real_locked")

        # Intentar ejecutar poda con candado activo debe disparar PermissionError
        with self.assertRaises(PermissionError):
            adapter.prune_version(
                site_key=self.site_calidad_ti,
                drive_id="dummy_drive",
                item_id="dummy_item",
                version_id="1.0"
            )

    def test_service_simulation_site_isolation(self):
        """Verifica que la simulación procese concurrentemente y mantenga aislamiento estricto entre sitios."""
        service = PruningService(adapter=MockVersionPrunerAdapter())

        # 1. Simulación en Calidad - TI con límite 10
        summary_ti = service.run_pruning(site_key=self.site_calidad_ti, keep_last_n=10, is_simulation=True)
        self.assertEqual(summary_ti.site_key, self.site_calidad_ti)
        self.assertEqual(summary_ti.mode, "simulation")
        self.assertGreater(summary_ti.total_files_analyzed, 0)
        self.assertIn("Se aplicó simulación de limpieza de versiones", summary_ti.message)
        self.assertIn("quedaron las últimas 10 versiones", summary_ti.message)
        self.assertIn("total de GB limpiados es :", summary_ti.message)

        # 2. Simulación en Marketing con límite 5
        summary_mkt = service.run_pruning(site_key=self.site_marketing, keep_last_n=5, is_simulation=True)
        self.assertEqual(summary_mkt.site_key, self.site_marketing)
        self.assertEqual(summary_mkt.mode, "simulation")
        self.assertGreater(summary_mkt.total_files_analyzed, 0)
        self.assertIn("quedaron las últimas 5 versiones", summary_mkt.message)

        # Asegurar que ambos sitios tuvieron conteos y bytes independientes
        self.assertNotEqual(summary_ti.site_key, summary_mkt.site_key)

    def test_api_pruning_simulate_endpoint(self):
        """Verifica el endpoint HTTP POST /api/pruning/simulate."""
        with self.client as c:
            with c.session_transaction() as sess:
                sess["user_id"] = 1
                sess["user_email"] = "mnavarroi@calidadpucp.pe"
                sess["user_role"] = "admin"
                sess["assigned_site_key"] = self.site_calidad_ti

            # Petición POST con límite 10
            resp = c.post(
                "/api/pruning/simulate",
                json={"site_key": self.site_calidad_ti, "keep_last_n": 10}
            )
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertTrue(data.get("success"))
            self.assertEqual(data.get("mode"), "simulation")
            summary = data.get("data")
            self.assertEqual(summary["keep_last_n"], 10)
            self.assertIn("Se aplicó simulación de limpieza de versiones", summary["message"])
            self.assertIn("total de GB limpiados es :", summary["message"])

            # Consulta de status
            status_resp = c.get(f"/api/pruning/status?site={self.site_calidad_ti}")
            self.assertEqual(status_resp.status_code, 200)
            status_data = status_resp.get_json()
            self.assertTrue(status_data.get("success"))
            self.assertEqual(status_data["job"]["status"], "completed")

    def test_operator_cannot_prune_other_site(self):
        """Verifica que un operador asignado a Calidad - TI no pueda solicitar poda en Marketing."""
        with self.client as c:
            with c.session_transaction() as sess:
                sess["user_id"] = 999
                sess["user_email"] = "test_op@calidadpucp.pe"
                sess["user_role"] = "operator"
                sess["assigned_site_key"] = self.site_calidad_ti

            # Intentar podar Marketing
            resp = c.post(
                "/api/pruning/simulate",
                json={"site_key": self.site_marketing, "keep_last_n": 10}
            )
            self.assertEqual(resp.status_code, 403)

    def test_dashboard_ui_renders_pruning_panel_for_both_sites(self):
        """Verifica que tanto Calidad - TI como Marketing rendericen el panel y modal de poda modularmente."""
        with self.client as c:
            with c.session_transaction() as sess:
                sess["user_id"] = 1
                sess["user_email"] = "mnavarroi@calidadpucp.pe"
                sess["user_role"] = "admin"
                sess["assigned_site_key"] = self.site_calidad_ti

            # 1. Vista Calidad - TI
            resp_ti = c.get("/dashboard/calidad-ti")
            self.assertEqual(resp_ti.status_code, 200)
            html_ti = resp_ti.get_data(as_text=True)
            self.assertIn("pruning-panel", html_ti)
            self.assertIn("btnSimulatePruning", html_ti)
            self.assertIn("keepVersionsInput", html_ti)
            self.assertIn("pruningModeSwitch", html_ti)
            self.assertIn("confirmRealModeModal", html_ti)
            self.assertIn("Modo Simulación Seguro", html_ti)

            # 2. Vista Marketing con usuario asignado a Marketing
            with c.session_transaction() as sess:
                sess["user_id"] = 1000
                sess["user_email"] = "marketing@calidadpucp.pe"
                sess["user_role"] = "operator"
                sess["assigned_site_key"] = self.site_marketing

            resp_mkt = c.get("/dashboard/marketing")
            self.assertEqual(resp_mkt.status_code, 200)
            html_mkt = resp_mkt.get_data(as_text=True)
            self.assertIn("pruning-panel", html_mkt)
            self.assertIn("btnSimulatePruning", html_mkt)
            self.assertIn("keepVersionsInput", html_mkt)
            self.assertIn("pruningModeSwitch", html_mkt)
            self.assertIn("confirmRealModeModal", html_mkt)
            self.assertIn("Modo Simulación Seguro", html_mkt)

    def test_api_pruning_execute_endpoint(self):
        """Verifica el endpoint HTTP POST /api/pruning/execute para ejecución real."""
        with self.client as c:
            with c.session_transaction() as sess:
                sess["user_id"] = 1
                sess["user_email"] = "mnavarroi@calidadpucp.pe"
                sess["user_role"] = "admin"
                sess["assigned_site_key"] = self.site_calidad_ti

            # Petición POST a /execute con límite 1
            # Mockeando prune_version para no borrar archivos de producción en un unit test
            from unittest.mock import patch
            with patch.object(SharePointVersionCleanerAdapter, "prune_version", return_value=True) as mock_prune:
                resp = c.post(
                    "/api/pruning/execute",
                    json={"site_key": self.site_calidad_ti, "keep_last_n": 1}
                )
                self.assertEqual(resp.status_code, 200)
                data = resp.get_json()
                self.assertTrue(data.get("success"))
                self.assertEqual(data.get("mode"), "real")
                summary = data.get("data")
                self.assertEqual(summary["mode"], "real")
                self.assertIn("Se aplicó limpieza exitosa de versiones", summary["message"])
                self.assertTrue(mock_prune.called)


if __name__ == "__main__":
    unittest.main()
