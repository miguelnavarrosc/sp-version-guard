import os
import json
import time
import unittest
from flask import Flask

from core.database import db
from core.event_bus import event_bus, EventType
from core.exceptions import PermissionDeniedError
from modules.events.sse_manager import sse_manager, normalize_site_key
from modules.events.routes import events_bp


class TestEventDrivenArchitecture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site_calidad = "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI"
        cls.site_other = "https://calidadpucp.sharepoint.com/sites/OtroSitio-Test"

        # Configurar app Flask para pruebas de rutas
        cls.app = Flask(__name__)
        cls.app.secret_key = "test-secret-key-eda"
        cls.app.register_blueprint(events_bp)
        cls.client = cls.app.test_client()
        os.environ["SP_SYSTEM_WEBHOOK_CLIENT_STATE"] = "pucp-eda-secret-state"

    def test_01_event_bus_and_persistence(self):
        """Verifica publicación de eventos tipados y persistencia en SQLite event_log."""
        drive_id = "b!SzklupGXyEWURzeKfvsubWM4Ts4bVRBNlpt5ErGDlWDDPqH3FNn7QY4ZSiSEyVVp"
        item_id = "test_item_delete_001"
        file_name = "documento_antiguo.pdf"

        # Publicar evento de borrado
        envelope = event_bus.publish_file_deleted(
            site_key=self.site_calidad,
            drive_id=drive_id,
            item_id=item_id,
            file_name=file_name,
            library="Documentos",
            bytes_freed=52428800,  # 50 MB
            reason="deleted"
        )

        self.assertEqual(envelope["type"], EventType.FILE_DELETED)
        self.assertEqual(envelope["site_key"], self.site_calidad)
        self.assertEqual(envelope["data"]["bytes_freed"], 52428800)

        # Esperar procesamiento asíncrono
        time.sleep(0.5)

        # Verificar que se registró en la base de datos SQLite
        with db.get_connection() as conn:
            row = conn.execute("""
                SELECT * FROM event_log
                WHERE site_key = ? AND item_id = ?
                ORDER BY id DESC LIMIT 1
            """, (self.site_calidad, item_id)).fetchone()

            self.assertIsNotNone(row)
            self.assertEqual(row["event_type"], EventType.FILE_DELETED)
            self.assertEqual(row["file_name"], file_name)
            self.assertEqual(row["bytes_affected"], 52428800)

    def test_02_sse_strict_site_isolation(self):
        """Valida que un operador de Calidad - TI JAMÁS reciba eventos de OtroSitio."""
        operator_user = {
            "id": 2,
            "email": "operador@calidadpucp.pe",
            "role": "operator",
            "assigned_site_key": self.site_calidad
        }

        # 1. Registro exitoso en su propio sitio
        session = sse_manager.register(operator_user)
        self.assertEqual(session.assigned_site_key, self.site_calidad)

        # 2. Intento de suscripción a un sitio ajeno debe lanzar PermissionDeniedError
        with self.assertRaises(PermissionDeniedError):
            sse_manager.register(operator_user, requested_site=self.site_other)

        # 3. Limpiar cola de la sesión
        while not session.queue.empty():
            session.queue.get_nowait()

        # 4. Publicar evento para OTRO sitio
        event_bus.publish_file_deleted(
            site_key=self.site_other,
            drive_id="b!otherDrive",
            item_id="item_foreign_01",
            file_name="secreto_otro_sitio.docx",
            library="Documentos",
            bytes_freed=1048576
        )
        time.sleep(0.3)

        # El operador NO debe haber recibido el evento ajeno en su cola
        self.assertTrue(session.queue.empty(), "El operador recibió un evento de un sitio ajeno (Violación de aislamiento)")

        # 5. Publicar evento para SU sitio
        event_bus.publish_file_deleted(
            site_key=self.site_calidad,
            drive_id="b!calidadDrive",
            item_id="item_calidad_01",
            file_name="archivo_calidad.docx",
            library="Documentos",
            bytes_freed=2097152
        )
        time.sleep(0.3)

        # El operador DEBE haber recibido el evento en su cola
        self.assertFalse(session.queue.empty(), "El operador no recibió el evento correspondiente a su sitio")
        received_event = session.queue.get_nowait()
        self.assertEqual(received_event["type"], EventType.FILE_DELETED)
        self.assertEqual(received_event["data"]["item_id"], "item_calidad_01")

        # Limpieza
        sse_manager.unregister(session.client_id)

    def test_03_graph_webhook_validation_handshake(self):
        """Valida que /api/events/webhook responda HTTP 200 con validationToken exacto."""
        token_sample = "X7aB9_test_validation_token_12345"
        resp = self.client.get(f"/api/events/webhook?validationToken={token_sample}")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data.decode("utf-8"), token_sample)
        self.assertEqual(resp.mimetype, "text/plain")

    def test_04_graph_webhook_notification_immediate_202(self):
        """Valida que /api/events/webhook procese payload push y retorne 202 Accepted de inmediato."""
        payload = {
            "value": [
                {
                    "subscriptionId": "sub-uuid-1234",
                    "clientState": "pucp-eda-secret-state",
                    "changeType": "updated",
                    "resource": "drives('b!SzklupGXyEWURzeKfvsubWM4Ts4bVRBNlpt5ErGDlWDDPqH3FNn7QY4ZSiSEyVVp')/root",
                    "tenantId": "4590753b-7c3e-4120-b4af-d4ddc656b811",
                    "resourceData": {
                        "@odata.type": "#Microsoft.Graph.DriveItem",
                        "id": "01ABCDITEM777"
                    },
                    "subscriptionExpirationDateTime": "2026-09-04T12:00:00Z"
                }
            ]
        }

        resp = self.client.post(
            "/api/events/webhook",
            data=json.dumps(payload),
            content_type="application/json"
        )
        self.assertEqual(resp.status_code, 202)
        json_resp = resp.get_json()
        self.assertEqual(json_resp["status"], "accepted")
        self.assertEqual(json_resp["received_count"], 1)

    def test_05_sse_stream_authentication_and_unauthorized_site(self):
        """Valida protección de autenticación y bloqueo HTTP 403 al solicitar sitio no autorizado."""
        # 1. Sin autenticar -> 401
        resp = self.client.get("/api/events/stream")
        self.assertEqual(resp.status_code, 401)

        # 2. Con sesión de operador intentando consultar sitio ajeno -> 403
        with self.client.session_transaction() as sess:
            sess["user_id"] = 1  # Usuario admin en la base de datos de prueba

        # El usuario 1 es admin en la BD (mnavarroi@calidadpucp.pe), probemos con operador
        # Creamos un usuario operador en la base de datos para probar aislamiento estricto
        from werkzeug.security import generate_password_hash
        with db.get_connection() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO users (id, email, password_hash, full_name, role, assigned_site_key, is_active, created_at)
                VALUES (999, 'test_op@calidadpucp.pe', ?, 'Test Op', 'operator', ?, 1, '2026-09-02T00:00:00')
            """, (generate_password_hash("operator123"), self.site_calidad))
            conn.commit()

        with self.client.session_transaction() as sess:
            sess["user_id"] = 999

        # Operador solicita sitio no asignado -> Debe recibir 403 Forbidden
        resp = self.client.get(f"/api/events/stream?site={self.site_other}")
        self.assertEqual(resp.status_code, 403)
        self.assertIn("Acceso denegado", resp.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
