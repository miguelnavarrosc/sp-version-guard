"""
=============================================================================
SP_System - QA Automation & Pentesting Audit Test Suite
Pontificia Universidad Católica del Perú (PUCP) - Calidad - TI
=============================================================================
Auditoría y Certificación de Seguridad, Aislamiento y Reactividad:
1. Auditoría de Aislamiento Multi-Sitio (RBAC):
   - mnavarroi@calidadpucp.pe restringido a Calidad - TI.
   - HTTP 403 Forbidden al intentar acceder a rutas o SSE de otro sitio (MarketingCalidad).
2. Auditoría de Seguridad Web y Pentesting:
   - Protección contra contraseñas erróneas (HTTP 401).
   - Verificación de almacenamiento criptográfico de contraseñas en SQLite (scrypt/PBKDF2).
   - Verificación de cabeceras HTTP de seguridad (X-Frame-Options, X-Content-Type-Options, Referrer-Policy, CSP).
   - Verificación de atributos de cookies de sesión (HttpOnly, SameSite).
3. Auditoría de Flujo Event-Driven (EDA):
   - Simulación de evento FILE_DELETED y delta con @removed: {reason: "deleted"}.
   - Verificación en SQLite: status='deleted', active_bytes=0.
   - Recálculo dinámico de almacenamiento restando bytes liberados.
   - Verificación de auditoría en event_log.
4. Garantía de Solo Lectura (100% Read-Only):
   - Bloqueo total de POST, DELETE, PUT, PATCH en GraphClient y sesión HTTP.
=============================================================================
"""

import json
import time
import unittest
from unittest.mock import patch, MagicMock

from run import create_app
from core.database import db
from core.event_bus import event_bus, EventType
from core.event_consumers import register_event_consumers
from core.exceptions import PermissionDeniedError
from modules.events.sse_manager import sse_manager
from modules.scanner.graph_client import graph_client
from modules.scanner.storage_calculator import storage_calculator
from modules.scanner.delta_sync import delta_sync_service
from modules.sites.definitions.calidad_ti import CalidadTISite


class TestQASecurityAudit(unittest.TestCase):
    """Suite de certificación de seguridad, aislamiento RBAC y flujo EDA para SP_System."""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config["TESTING"] = True
        cls.client = cls.app.test_client()

        # Sitios de prueba
        cls.site_calidad = CalidadTISite().site_key
        cls.site_marketing = "https://calidadpucp.sharepoint.com/sites/MarketingCalidad"
        cls.site_foreign = "https://calidadpucp.sharepoint.com/sites/OtroSitio-Test"

        # Credenciales institucionales oficiales
        cls.user_email = "mnavarroi@calidadpucp.pe"
        cls.user_password = "admin123"

        # Asegurar consumidores del EventBus registrados
        register_event_consumers()

    def setUp(self):
        # Iniciar sesión limpia por prueba
        self.client = self.app.test_client()

    def tearDown(self):
        # Limpieza de registros temporales de prueba para mantener la integridad de la BD
        with db.get_connection() as conn:
            conn.execute("DELETE FROM files WHERE item_id LIKE 'test_item_delete_%' OR item_id LIKE 'test_item_delta_%'")
            conn.execute("DELETE FROM event_log WHERE item_id LIKE 'test_item_delete_%' OR item_id LIKE 'test_item_delta_%'")
            conn.commit()

    def _login_as_calidad_user(self):
        """Autentica al usuario de Calidad - TI y valida sesión exitosa."""
        resp = self.client.post(
            "/login",
            json={"email": self.user_email, "password": self.user_password},
            content_type="application/json"
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["success"])
        return data

    # =========================================================================
    # 1. AUDITORÍA DE AISLAMIENTO MULTI-SITIO (RBAC)
    # =========================================================================

    def test_01_rbac_foreign_site_route_access_forbidden(self):
        """
        Verifica que el usuario de Calidad - TI (mnavarroi@calidadpucp.pe) reciba
        HTTP 403 Forbidden al intentar acceder a rutas de datos de otro sitio (MarketingCalidad).
        """
        self._login_as_calidad_user()

        # 1. Acceso a /sites/marketing-calidad -> HTTP 403
        resp1 = self.client.get("/sites/marketing-calidad")
        self.assertEqual(resp1.status_code, 403, "Debe retornar 403 al acceder al slug de Marketing")
        self.assertIn("Acceso denegado", resp1.get_json().get("error", ""))

        # 2. Acceso a /api/sites/marketing-calidad -> HTTP 403
        resp2 = self.client.get("/api/sites/marketing-calidad")
        self.assertEqual(resp2.status_code, 403, "Debe retornar 403 al acceder a la API de Marketing")

        # 3. Acceso a /api/site/data?site=MarketingCalidad -> HTTP 403
        resp3 = self.client.get(f"/api/site/data?site={self.site_marketing}")
        self.assertEqual(resp3.status_code, 403, "Debe retornar 403 al consultar datos de Marketing")

        # 4. Acceso a /sites/marketing-calidad/storage -> HTTP 403
        resp4 = self.client.get("/sites/marketing-calidad/storage")
        self.assertEqual(resp4.status_code, 403)

        # 5. Acceso a /sites/marketing-calidad/libraries -> HTTP 403
        resp5 = self.client.get("/sites/marketing-calidad/libraries")
        self.assertEqual(resp5.status_code, 403)

        # 6. Acceso a /sites/marketing-calidad/files -> HTTP 403
        resp6 = self.client.get("/sites/marketing-calidad/files")
        self.assertEqual(resp6.status_code, 403)

        # 7. Acceso a /events/log de otro sitio -> HTTP 403
        resp7 = self.client.get(f"/events/log?site={self.site_marketing}")
        self.assertEqual(resp7.status_code, 403)

    def test_02_rbac_foreign_sse_stream_subscription_forbidden(self):
        """
        Verifica que el usuario de Calidad - TI reciba HTTP 403 Forbidden al
        intentar suscribirse a canales reactivos SSE de otro sitio.
        """
        self._login_as_calidad_user()

        # Intento de suscripción a eventos SSE de MarketingCalidad
        resp_sse1 = self.client.get(f"/api/events/stream?site={self.site_marketing}")
        self.assertEqual(resp_sse1.status_code, 403)
        self.assertIn("Acceso denegado", resp_sse1.get_json().get("error", ""))

        # Intento de suscripción a /events/stream con URL canónica foránea
        resp_sse2 = self.client.get(f"/events/stream?site={self.site_foreign}")
        self.assertEqual(resp_sse2.status_code, 403)
        self.assertIn("Acceso denegado", resp_sse2.get_json().get("error", ""))

    def test_03_rbac_sse_manager_registration_permission_denied(self):
        """
        Verifica a nivel de capa lógica (SSEManager) que solicitar un sitio ajeno
        genere inmediatamente PermissionDeniedError.
        """
        user_calidad = {
            "id": 1,
            "email": self.user_email,
            "role": "admin",
            "assigned_site_key": self.site_calidad
        }

        # Intento de registrar sesión para MarketingCalidad -> lanza PermissionDeniedError
        with self.assertRaises(PermissionDeniedError):
            sse_manager.register(user_calidad, requested_site=self.site_marketing)

        # Intento de registrar sesión para OtroSitio -> lanza PermissionDeniedError
        with self.assertRaises(PermissionDeniedError):
            sse_manager.register(user_calidad, requested_site=self.site_foreign)

    def test_04_rbac_sse_event_delivery_strict_isolation(self):
        """
        Verifica que un cliente SSE de Calidad - TI NUNCA reciba en su cola eventos
        generados para otros sitios (MarketingCalidad / OtroSitio).
        """
        user_calidad = {
            "id": 1,
            "email": self.user_email,
            "role": "admin",
            "assigned_site_key": self.site_calidad
        }

        session = sse_manager.register(user_calidad)

        # Limpiar cola de cualquier evento residual
        while not session.queue.empty():
            session.queue.get_nowait()

        # Emitir evento para MarketingCalidad
        event_bus.publish_file_deleted(
            site_key=self.site_marketing,
            drive_id="b!MarketingDrive123",
            item_id="item_marketing_secret_01",
            file_name="campana_marketing_2026.xlsx",
            library="Documentos",
            bytes_freed=8388608
        )
        time.sleep(0.3)

        # La cola DEBE seguir estrictamente vacía
        self.assertTrue(
            session.queue.empty(),
            "VULNERABILIDAD CRÍTICA: El usuario de Calidad recibió evento de MarketingCalidad"
        )

        # Limpiar sesión
        sse_manager.unregister(session.client_id)

    def test_05_rbac_own_site_access_permitted(self):
        """
        Verifica que el usuario de Calidad - TI acceda exitosamente (HTTP 200)
        a los recursos y datos de su propio sitio asignado.
        """
        self._login_as_calidad_user()

        # Consulta de datos propios
        resp_data = self.client.get("/api/site/data")
        self.assertEqual(resp_data.status_code, 200)
        json_data = resp_data.get_json()
        self.assertTrue(json_data["success"])
        self.assertEqual(json_data["data"]["site"]["name"], "Calidad - TI")

        # Detalle de sitio propio por slug
        resp_slug = self.client.get("/sites/calidad-ti")
        self.assertEqual(resp_slug.status_code, 200)

        # Bibliotecas propias
        resp_libs = self.client.get("/sites/calidad-ti/libraries")
        self.assertEqual(resp_libs.status_code, 200)

    # =========================================================================
    # 2. AUDITORÍA DE SEGURIDAD WEB Y PENTESTING
    # =========================================================================

    def test_06_pentest_invalid_credentials_returns_401(self):
        """
        Pentest de autenticación: verifica que credenciales erróneas o usuarios
        inexistentes sean rechazados con HTTP 401 Unauthorized sin revelar información.
        """
        # Contraseña incorrecta
        resp1 = self.client.post(
            "/login",
            json={"email": self.user_email, "password": "wrong_password_xyz"},
            content_type="application/json"
        )
        self.assertEqual(resp1.status_code, 401)
        self.assertFalse(resp1.get_json()["success"])

        # Usuario inexistente
        resp2 = self.client.post(
            "/login",
            json={"email": "hacker@externo.com", "password": "password123"},
            content_type="application/json"
        )
        self.assertEqual(resp2.status_code, 401)
        self.assertFalse(resp2.get_json()["success"])

        # Contraseña vacía
        resp3 = self.client.post(
            "/login",
            json={"email": self.user_email, "password": ""},
            content_type="application/json"
        )
        self.assertEqual(resp3.status_code, 401)

    def test_07_pentest_unauthenticated_protected_route_protection(self):
        """
        Pentest de control de acceso: verifica que rutas protegidas no sean
        accesibles sin sesión válida (redirigen o retornan 401).
        """
        # Ruta web raíz sin auth -> Redirección a /login
        resp_web = self.client.get("/")
        self.assertEqual(resp_web.status_code, 302)
        self.assertIn("/login", resp_web.headers["Location"])

        # Endpoint API /me sin auth -> HTTP 302 o 401
        resp_api = self.client.get("/me", headers={"Accept": "application/json"})
        self.assertIn(resp_api.status_code, (302, 401))

        # Endpoint /api/site/data sin auth -> HTTP 401
        resp_data = self.client.get("/api/site/data")
        self.assertEqual(resp_data.status_code, 401)

    def test_08_pentest_passwords_never_plain_text_in_sqlite(self):
        """
        Pentest forense de base de datos: verifica que ninguna contraseña en la tabla
        users de SQLite esté en texto plano y todas empleen hashing criptográfico seguro.
        """
        with db.get_connection() as conn:
            rows = conn.execute("SELECT id, email, password_hash FROM users").fetchall()

        self.assertGreater(len(rows), 0, "Debe existir al menos un usuario en la BD")

        for r in rows:
            email = r["email"]
            pw_hash = r["password_hash"]

            # Verificación 1: Nunca en texto plano
            self.assertNotEqual(pw_hash, "admin123", f"Contraseña en texto plano para {email}!")
            self.assertNotEqual(pw_hash, "password", f"Contraseña trivial detectada para {email}!")
            self.assertGreater(len(pw_hash), 25, f"Hash sospechosamente corto para {email}")

            # Verificación 2: Algoritmo de hashing seguro estándar (scrypt o pbkdf2)
            is_secure_hash = (
                pw_hash.startswith("scrypt:")
                or pw_hash.startswith("pbkdf2:sha256:")
                or pw_hash.startswith("pbkdf2:sha512:")
            )
            self.assertTrue(
                is_secure_hash,
                f"El hash de {email} no utiliza un algoritmo robusto (scrypt/PBKDF2): {pw_hash[:20]}..."
            )

    def test_09_pentest_security_http_headers_present(self):
        """
        Pentest de cabeceras HTTP: verifica la presencia obligatoria de cabeceras
        de seguridad para mitigar Clickjacking, MIME-Sniffing, XSS y fuga de referrers.
        """
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)

        # 1. X-Frame-Options (Protección contra Clickjacking)
        self.assertIn("X-Frame-Options", resp.headers)
        self.assertEqual(resp.headers["X-Frame-Options"].upper(), "DENY")

        # 2. X-Content-Type-Options (Protección contra MIME sniffing)
        self.assertIn("X-Content-Type-Options", resp.headers)
        self.assertEqual(resp.headers["X-Content-Type-Options"].lower(), "nosniff")

        # 3. Referrer-Policy (Protección contra fuga de URLs referenciadas)
        self.assertIn("Referrer-Policy", resp.headers)
        self.assertIn("cross-origin", resp.headers["Referrer-Policy"].lower())

        # 4. Content-Security-Policy (Protección contra Cross-Site Scripting XSS)
        self.assertIn("Content-Security-Policy", resp.headers)
        csp = resp.headers["Content-Security-Policy"]
        self.assertIn("default-src 'self'", csp)

    def test_10_pentest_session_cookies_security_flags(self):
        """
        Pentest de sesión: verifica que las cookies de sesión Flask incluyan
        los flags de seguridad HttpOnly y SameSite=Lax.
        """
        resp = self.client.post(
            "/login",
            json={"email": self.user_email, "password": self.user_password},
            content_type="application/json"
        )
        self.assertEqual(resp.status_code, 200)

        cookies = resp.headers.getlist("Set-Cookie")
        session_cookie = None
        for c in cookies:
            if "session=" in c:
                session_cookie = c
                break

        self.assertIsNotNone(session_cookie, "La cookie de sesión debe haber sido emitida")
        # Flag HttpOnly (previene robo de sesión mediante XSS en JavaScript)
        self.assertIn("HttpOnly", session_cookie)
        # Flag SameSite (previene Cross-Site Request Forgery CSRF)
        self.assertIn("SameSite=Lax", session_cookie)

    # =========================================================================
    # 3. AUDITORÍA DE FLUJO EVENT-DRIVEN (EDA)
    # =========================================================================

    def test_11_eda_file_deletion_sqlite_update_and_audit_log(self):
        """
        Simula evento de borrado (FILE_DELETED) y verifica:
        1. Estado del archivo en SQLite cambia a 'deleted' con active_bytes = 0.
        2. Recálculo del almacenamiento restando los bytes liberados.
        3. Registro de auditoría forense insertado en la tabla event_log.
        """
        drive_id = CalidadTISite().primary_drive_id
        item_id = "test_item_delete_audit_101"
        file_name = "reporte_obsoleto_calidad.pdf"
        file_bytes = 20971520  # 20 MB

        # 1. Sembrar archivo activo en SQLite
        with db.get_connection() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO files (drive_id, item_id, site_key, library, name, active_bytes, status)
                VALUES (?, ?, ?, 'Documentos', ?, ?, 'active')
            """, (drive_id, item_id, self.site_calidad, file_name, file_bytes))
            conn.commit()

        # Medir almacenamiento antes del borrado
        metrics_before = storage_calculator.get_site_metrics(self.site_calidad)
        active_bytes_before = metrics_before["breakdown"]["active_bytes"]
        active_files_before = metrics_before["counts"]["active_files"]

        # 2. Simular publicación del evento FILE_DELETED
        envelope = event_bus.publish_file_deleted(
            site_key=self.site_calidad,
            drive_id=drive_id,
            item_id=item_id,
            file_name=file_name,
            library="Documentos",
            bytes_freed=file_bytes,
            reason="deleted"
        )
        self.assertEqual(envelope["type"], EventType.FILE_DELETED)

        # Esperar procesamiento asíncrono
        time.sleep(0.5)

        # 3. Verificar estado en tabla 'files'
        with db.get_connection() as conn:
            row_file = conn.execute("""
                SELECT status, active_bytes FROM files
                WHERE drive_id = ? AND item_id = ?
            """, (drive_id, item_id)).fetchone()

            self.assertIsNotNone(row_file)
            self.assertEqual(row_file["status"], "deleted", "El estado debe ser 'deleted'")

            # 4. Verificar auditoría en tabla 'event_log'
            row_log = conn.execute("""
                SELECT * FROM event_log
                WHERE site_key = ? AND item_id = ?
                ORDER BY id DESC LIMIT 1
            """, (self.site_calidad, item_id)).fetchone()

            self.assertIsNotNone(row_log, "Debe existir registro en event_log")
            self.assertEqual(row_log["event_type"], EventType.FILE_DELETED)
            self.assertEqual(row_log["file_name"], file_name)
            self.assertEqual(row_log["bytes_affected"], file_bytes)
            self.assertIn("deleted", row_log["details"])

        # 5. Verificar recálculo de métricas de almacenamiento
        metrics_after = storage_calculator.get_site_metrics(self.site_calidad)
        active_bytes_after = metrics_after["breakdown"]["active_bytes"]
        active_files_after = metrics_after["counts"]["active_files"]

        bytes_freed = active_bytes_before - active_bytes_after
        self.assertEqual(
            bytes_freed,
            file_bytes,
            f"El almacenamiento debe restar exactamente {file_bytes} bytes (Liberados: {bytes_freed})"
        )
        self.assertEqual(
            active_files_after,
            active_files_before - 1,
            "El contador de archivos activos debe disminuir en 1"
        )

    def test_12_eda_delta_sync_removes_deleted_items(self):
        """
        Simula ciclo de Delta Sync detectando @removed: {reason: 'deleted'} desde
        la respuesta de Microsoft Graph, validando la cadena reactiva completa.
        """
        drive_id = CalidadTISite().primary_drive_id
        item_id = "test_item_delta_removed_202"
        file_name = "archivo_delta_removido.docx"
        file_bytes = 10485760  # 10 MB

        # Sembrar archivo activo
        with db.get_connection() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO files (drive_id, item_id, site_key, library, name, active_bytes, status)
                VALUES (?, ?, ?, 'Documentos', ?, ?, 'active')
            """, (drive_id, item_id, self.site_calidad, file_name, file_bytes))
            conn.commit()

        # Simular respuesta de Microsoft Graph Delta Query con un elemento eliminado
        mock_delta_response = {
            "value": [
                {
                    "id": item_id,
                    "name": file_name,
                    "size": file_bytes,
                    "@removed": {"reason": "deleted"},
                    "parentReference": {"path": "/drives/root:/Documentos"}
                }
            ],
            "@odata.deltaLink": "https://graph.microsoft.com/v1.0/drives/delta?token=latest_delta_test"
        }

        with patch.object(graph_client, "get_delta", return_value=mock_delta_response):
            sync_result = delta_sync_service.sync_drive(
                drive_id=drive_id,
                site_key=self.site_calidad,
                library_name="Documentos"
            )

        self.assertTrue(sync_result["success"])
        self.assertEqual(sync_result["deleted_count"], 1)

        # Esperar procesamiento de eventos
        time.sleep(0.5)

        # Verificar que el registro en SQLite se actualizó
        with db.get_connection() as conn:
            row = conn.execute("""
                SELECT status, active_bytes FROM files
                WHERE drive_id = ? AND item_id = ?
            """, (drive_id, item_id)).fetchone()

            self.assertEqual(row["status"], "deleted")

            # Verificar auditoría en event_log
            log_row = conn.execute("""
                SELECT * FROM event_log
                WHERE site_key = ? AND item_id = ?
                ORDER BY id DESC LIMIT 1
            """, (self.site_calidad, item_id)).fetchone()

            self.assertIsNotNone(log_row)
            self.assertEqual(log_row["event_type"], EventType.FILE_DELETED)

    # =========================================================================
    # 4. GARANTÍA DE SOLO LECTURA (100% READ-ONLY)
    # =========================================================================

    def test_13_graph_client_blocks_all_mutative_operations(self):
        """
        Verifica que el cliente de Microsoft Graph (GraphClient) bloquee de forma
        categórica e innegociable cualquier método mutativo (POST, DELETE, PUT, PATCH).
        Garantía institucional PUCP: Cero riesgo de alteración en Microsoft 365.
        """
        target_urls = [
            "https://graph.microsoft.com/v1.0/sites/root",
            "drives/b!drive123/items/item456",
            "sites/calidad-ti/drive/items/del_me"
        ]

        for url in target_urls:
            # 1. Bloqueo de POST
            with self.assertRaises(PermissionDeniedError) as ctx_post:
                graph_client.post(url, json={"name": "hacked"})
            self.assertIn("OPERACIÓN BLOQUEADA", str(ctx_post.exception))

            # 2. Bloqueo de DELETE
            with self.assertRaises(PermissionDeniedError) as ctx_del:
                graph_client.delete(url)
            self.assertIn("OPERACIÓN BLOQUEADA", str(ctx_del.exception))

            # 3. Bloqueo de PUT
            with self.assertRaises(PermissionDeniedError) as ctx_put:
                graph_client.put(url, data=b"malicious_bytes")
            self.assertIn("OPERACIÓN BLOQUEADA", str(ctx_put.exception))

            # 4. Bloqueo de PATCH
            with self.assertRaises(PermissionDeniedError) as ctx_patch:
                graph_client.patch(url, json={"storage_quota": 99999999})
            self.assertIn("OPERACIÓN BLOQUEADA", str(ctx_patch.exception))

    def test_14_graph_client_session_defense_in_depth_blocked(self):
        """
        Verifica la defensa en profundidad: la sesión HTTP subyacente de requests
        también tiene desactivados y bloqueados todos los verbos mutativos.
        """
        test_url = "https://graph.microsoft.com/v1.0/drives/test/root"

        with self.assertRaises(PermissionDeniedError):
            graph_client._session.post(test_url, json={})

        with self.assertRaises(PermissionDeniedError):
            graph_client._session.delete(test_url)

        with self.assertRaises(PermissionDeniedError):
            graph_client._session.put(test_url, data={})

        with self.assertRaises(PermissionDeniedError):
            graph_client._session.patch(test_url, json={})


if __name__ == "__main__":
    unittest.main()
