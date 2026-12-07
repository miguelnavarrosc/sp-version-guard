import json
import logging
import queue
import threading
import uuid
from datetime import datetime, timezone
from typing import Callable, Any, Optional

logger = logging.getLogger(__name__)


class EventType:
    """Tipos de eventos soportados en la arquitectura Event-Driven (EDA) de SP_System."""
    FILE_DELETED = "FILE_DELETED"
    FILE_CREATED = "FILE_CREATED"
    FILE_UPDATED = "FILE_UPDATED"
    STORAGE_RECALCULATED = "STORAGE_RECALCULATED"
    GRAPH_WEBHOOK_RECEIVED = "GRAPH_WEBHOOK_RECEIVED"
    DELTA_SYNC_STARTED = "DELTA_SYNC_STARTED"
    DELTA_SYNC_COMPLETED = "DELTA_SYNC_COMPLETED"


class EventBus:
    """Bus de eventos desacoplado para la arquitectura Event-Driven (EDA).
    
    Permite publicar eventos asíncronos en memoria, persistir el log de auditoría
    en la tabla SQLite event_log y despachar notificaciones a los suscriptores
    (incluyendo el gestor SSE con aislamiento por sitio).
    """

    def __init__(self):
        self._subscribers: dict[str, list[Callable[[dict], None]]] = {}
        self._queue: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._worker_thread = threading.Thread(
            target=self._process_queue, daemon=True, name="EventBusWorker"
        )
        self._worker_thread.start()

    def subscribe(self, event_type: str, handler: Callable[[dict], None]):
        """Suscribe un handler a un tipo de evento específico o a '*' para todos los eventos."""
        with self._lock:
            if event_type not in self._subscribers:
                self._subscribers[event_type] = []
            if handler not in self._subscribers[event_type]:
                self._subscribers[event_type].append(handler)
            logger.info("Suscrito handler a evento '%s'", event_type)

    def unsubscribe(self, event_type: str, handler: Callable[[dict], None]):
        """Desuscribe un handler de un tipo de evento."""
        with self._lock:
            if event_type in self._subscribers and handler in self._subscribers[event_type]:
                self._subscribers[event_type].remove(handler)
                logger.info("Desuscrito handler de evento '%s'", event_type)

    def wait_idle(self):
        """Espera a que todos los eventos en la cola sean procesados."""
        self._queue.join()

    def publish(self, event_type: str, data: dict[str, Any], site_key: str = "") -> dict[str, Any]:
        """Publica un evento para ser procesado de forma asíncrona.
        
        Empaqueta el payload en un sobre estándar con UUID, timestamp UTC y site_key.
        """
        canonical_site = site_key or (data.get("site_key", "") if isinstance(data, dict) else "")
        envelope = {
            "id": str(uuid.uuid4()),
            "type": event_type,
            "event_type": event_type,  # Compatibilidad
            "site_key": canonical_site,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": data,
        }
        self._queue.put(envelope)
        return envelope

    # --- Métodos de Conveniencia y Contratos para el Backend Engineer ---

    def publish_file_deleted(
        self,
        site_key: str,
        drive_id: str,
        item_id: str,
        file_name: str,
        library: str,
        bytes_freed: int,
        reason: str = "deleted",
        parent_path: str = "",
    ) -> dict[str, Any]:
        """Publica evento cuando el Delta Worker detecta @removed: {reason: 'deleted'}."""
        data = {
            "site_key": site_key,
            "drive_id": drive_id,
            "item_id": item_id,
            "file_name": file_name,
            "library": library,
            "bytes_freed": bytes_freed,
            "reason": reason,
            "parent_path": parent_path,
        }
        return self.publish(EventType.FILE_DELETED, data, site_key=site_key)

    def publish_file_created(
        self,
        site_key: str,
        drive_id: str,
        item_id: str,
        file_name: str,
        library: str,
        active_bytes: int,
        parent_path: str = "",
        web_url: str = "",
        last_modified: str = "",
    ) -> dict[str, Any]:
        """Publica evento cuando se detecta un nuevo archivo en el delta de SharePoint."""
        data = {
            "site_key": site_key,
            "drive_id": drive_id,
            "item_id": item_id,
            "file_name": file_name,
            "library": library,
            "active_bytes": active_bytes,
            "parent_path": parent_path,
            "web_url": web_url,
            "last_modified": last_modified or datetime.now(timezone.utc).isoformat(),
        }
        return self.publish(EventType.FILE_CREATED, data, site_key=site_key)

    def publish_file_updated(
        self,
        site_key: str,
        drive_id: str,
        item_id: str,
        file_name: str,
        library: str,
        active_bytes: int,
        bytes_delta: int = 0,
        version_count: int = 1,
        version_bytes: int = 0,
        last_modified: str = "",
        parent_path: str = "",
        web_url: str = "",
    ) -> dict[str, Any]:
        """Publica evento cuando un archivo es modificado o suma nuevas versiones."""
        data = {
            "site_key": site_key,
            "drive_id": drive_id,
            "item_id": item_id,
            "file_name": file_name,
            "library": library,
            "active_bytes": active_bytes,
            "bytes_delta": bytes_delta,
            "version_count": version_count,
            "version_bytes": version_bytes,
            "last_modified": last_modified or datetime.now(timezone.utc).isoformat(),
            "parent_path": parent_path,
            "web_url": web_url,
        }
        return self.publish(EventType.FILE_UPDATED, data, site_key=site_key)

    def publish_storage_recalculated(
        self,
        site_key: str,
        total_active_bytes: int,
        total_version_bytes: int,
        total_used_bytes: int,
        storage_quota_bytes: int,
        quota_used_percentage: float,
        files_count: int,
        delta_bytes: int = 0,
    ) -> dict[str, Any]:
        """Publica métricas recalculadas de almacenamiento del sitio."""
        data = {
            "site_key": site_key,
            "total_active_bytes": total_active_bytes,
            "total_version_bytes": total_version_bytes,
            "total_used_bytes": total_used_bytes,
            "storage_quota_bytes": storage_quota_bytes,
            "quota_used_percentage": round(quota_used_percentage, 2),
            "files_count": files_count,
            "delta_bytes": delta_bytes,
        }
        return self.publish(EventType.STORAGE_RECALCULATED, data, site_key=site_key)

    def publish_webhook_received(
        self,
        subscription_id: str,
        client_state: str,
        resource: str,
        change_type: str,
        tenant_id: Optional[str] = None,
        resource_data: Optional[dict] = None,
        expiration_datetime: Optional[str] = None,
    ) -> dict[str, Any]:
        """Publica evento interno al recibir una notificación push de Microsoft Graph Webhook."""
        data = {
            "subscription_id": subscription_id,
            "client_state": client_state,
            "resource": resource,
            "change_type": change_type,
            "tenant_id": tenant_id,
            "resource_data": resource_data or {},
            "expiration_datetime": expiration_datetime,
        }
        return self.publish(EventType.GRAPH_WEBHOOK_RECEIVED, data)

    # --- Procesamiento en segundo plano ---

    def _persist_event_log(self, envelope: dict):
        """Registra los eventos de dominio en la tabla event_log de SQLite para auditoría."""
        domain_events = {
            EventType.FILE_DELETED,
            EventType.FILE_CREATED,
            EventType.FILE_UPDATED,
            EventType.STORAGE_RECALCULATED,
        }
        event_type = envelope.get("type")
        if event_type not in domain_events:
            return

        site_key = envelope.get("site_key")
        if not site_key:
            return

        data = envelope.get("data", {})
        item_id = data.get("item_id")
        file_name = data.get("file_name")
        bytes_affected = (
            data.get("active_bytes_removed")
            or data.get("bytes_affected")
            or data.get("bytes_freed")
            or data.get("active_bytes")
            or data.get("bytes_delta")
            or 0
        )
        details = json.dumps(data, ensure_ascii=False)
        timestamp = envelope.get("timestamp") or datetime.now(timezone.utc).isoformat()

        try:
            from core.database import db
            with db.session_scope() as conn:
                conn.execute("""
                    INSERT INTO event_log (site_key, event_type, item_id, file_name, bytes_affected, details, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (site_key, event_type, item_id, file_name, bytes_affected, details, timestamp))
                conn.commit()
        except Exception as exc:
            logger.warning("No se pudo persistir evento en event_log: %s", exc)

    def _process_queue(self):
        """Bucle consumidor en hilo daemon independiente."""
        while True:
            try:
                event = self._queue.get()
                event_type = event["type"]

                # 1. Auditoría automática en base de datos
                self._persist_event_log(event)

                # 2. Despacho a suscriptores
                with self._lock:
                    handlers = list(self._subscribers.get(event_type, []))
                    all_handlers = list(self._subscribers.get("*", []))

                succeeded = True
                for handler in handlers:
                    try:
                        handler(event)
                    except Exception as e:
                        succeeded = False
                        logger.exception("Error en handler de evento %s: %s", event_type, e)

                if succeeded:
                    for handler in all_handlers:
                        try:
                            handler(event)
                        except Exception:
                            logger.exception("Error notificando evento %s", event_type)

                self._queue.task_done()
            except Exception as exc:
                logger.exception("Error procesando cola de eventos: %s", exc)

    def wait_for_idle(self, timeout: float = 5.0) -> bool:
        """Espera a que todos los eventos encolados se hayan procesado (útil para tests)."""
        import time
        start = time.time()
        while self._queue.unfinished_tasks:
            if time.time() - start > timeout:
                return False
            time.sleep(0.05)
        return True


event_bus = EventBus()
