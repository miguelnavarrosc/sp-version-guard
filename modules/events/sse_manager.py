import json
import logging
import queue
import threading
import uuid
from datetime import datetime, timezone
from typing import Optional, Generator, Any

from core.event_bus import event_bus
from core.exceptions import PermissionDeniedError

logger = logging.getLogger(__name__)


def normalize_site_key(site_key: Optional[str]) -> str:
    """Normaliza URLs de sitio para comparaciones consistentes (sin slash final, minúsculas)."""
    if not site_key:
        return ""
    return site_key.strip().rstrip("/").lower()


class ClientSession:
    """Representa la sesión activa de un cliente conectado a SSE."""

    def __init__(
        self,
        client_id: str,
        user_id: int,
        email: str,
        role: str,
        assigned_site_key: str,
        requested_site_key: Optional[str] = None,
        max_queue_size: int = 250,
    ):
        self.client_id = client_id
        self.user_id = user_id
        self.email = email
        self.role = role
        self.assigned_site_key = assigned_site_key
        self.requested_site_key = requested_site_key
        self.queue: queue.Queue = queue.Queue(maxsize=max_queue_size)
        self.connected_at = datetime.now(timezone.utc)
        self.is_active = True

    def matches_site(self, event_site_key: str) -> bool:
        """Aplica la regla estricta de aislamiento de sitio para este cliente."""
        from core.auth import is_same_site
        norm_event_site = normalize_site_key(event_site_key)
        norm_assigned = normalize_site_key(self.assigned_site_key)

        # Regla estricta: Solo su sitio asignado para usuarios y operadores
        if self.role != "superadmin":
            return is_same_site(event_site_key, self.assigned_site_key)

        # Regla para Superadministradores:
        # Si solicitaron un sitio en particular, filtrar por él; si no, reciben eventos de cualquier sitio
        if self.requested_site_key and self.requested_site_key != "*":
            return is_same_site(event_site_key, self.requested_site_key)

        return True


class SSEManager:
    """Gestor centralizado de conexiones Server-Sent Events (SSE) con aislamiento estricto."""

    def __init__(self):
        self._clients: dict[str, ClientSession] = {}
        self._lock = threading.RLock()
        # Suscribir automáticamente el gestor a todos los eventos del EventBus
        event_bus.subscribe("*", self.dispatch)
        logger.info("SSEManager inicializado y suscrito a EventBus")

    def register(self, user: dict[str, Any], requested_site: Optional[str] = None) -> ClientSession:
        """Registra un nuevo cliente SSE validando permisos RBAC y aislamiento de sitio."""
        from core.auth import is_same_site
        user_id = user.get("id", 0)
        email = user.get("email", "")
        role = user.get("role", "operator")
        assigned_site = user.get("assigned_site_key", "")

        # Aislamiento Estricto por Sitio
        if role != "superadmin":
            if requested_site:
                if not is_same_site(requested_site, assigned_site):
                    logger.warning(
                        "Violación de aislamiento SSE: Usuario %s intentó escuchar sitio no asignado %s",
                        email,
                        requested_site,
                    )
                    raise PermissionDeniedError(
                        "Acceso denegado: No tiene permisos para escuchar eventos de otro sitio."
                    )
            effective_site = assigned_site
        else:
            effective_site = requested_site

        client_id = f"sse_{uuid.uuid4().hex[:16]}"
        session = ClientSession(
            client_id=client_id,
            user_id=user_id,
            email=email,
            role=role,
            assigned_site_key=assigned_site,
            requested_site_key=effective_site,
        )

        with self._lock:
            self._clients[client_id] = session
            active_count = len(self._clients)

        logger.info(
            "Cliente SSE registrado: %s (Usuario: %s, Rol: %s, Sitio: %s, Total activos: %d)",
            client_id,
            email,
            role,
            effective_site,
            active_count,
        )
        return session

    def unregister(self, client_id: str):
        """Desregistra un cliente cuando se cierra la conexión HTTP."""
        with self._lock:
            client = self._clients.pop(client_id, None)
            active_count = len(self._clients)

        if client:
            client.is_active = False
            logger.info("Cliente SSE desconectado: %s (Restantes activos: %d)", client_id, active_count)

    def dispatch(self, event: dict[str, Any]):
        """Despacha un evento a todos los clientes autorizados según su aislamiento de sitio."""
        event_site_key = event.get("site_key") or event.get("data", {}).get("site_key", "")
        event_type = event.get("type", "EVENT")

        with self._lock:
            active_clients = list(self._clients.values())

        delivered_count = 0
        for client in active_clients:
            if not client.is_active:
                continue

            # Verificación de aislamiento estricto
            if not client.matches_site(event_site_key):
                continue

            try:
                client.queue.put_nowait(event)
                delivered_count += 1
            except queue.Full:
                logger.warning(
                    "Cola llena para cliente SSE %s (%s). Descartando evento %s para evitar bloqueo.",
                    client.client_id,
                    client.email,
                    event_type,
                )

        if delivered_count > 0:
            logger.debug(
                "Evento %s (%s) despachado a %d clientes SSE autorizados",
                event_type,
                event_site_key,
                delivered_count,
            )

    def stream(self, client: ClientSession) -> Generator[str, None, None]:
        """Generador HTTP SSE que emite mensajes estructurados y pings keep-alive."""
        try:
            # 1. Enviar evento de conexión exitosa y estado inicial
            initial_payload = {
                "client_id": client.client_id,
                "status": "connected",
                "assigned_site_key": client.assigned_site_key,
                "requested_site_key": client.requested_site_key,
                "user_role": client.role,
                "connected_at": client.connected_at.isoformat(),
            }
            yield f"event: connected\ndata: {json.dumps(initial_payload, ensure_ascii=False)}\n\n"

            # 2. Bucle de streaming en tiempo real
            while client.is_active:
                try:
                    event = client.queue.get(timeout=15.0)
                    if not self._still_authorized(client):
                        break
                    event_type = event.get("type", "message")
                    event_id = event.get("id", str(uuid.uuid4()))
                    data_json = json.dumps(event, ensure_ascii=False)
                    yield f"id: {event_id}\nevent: {event_type}\ndata: {data_json}\n\n"
                except queue.Empty:
                    if not self._still_authorized(client):
                        break
                    # Enviar ping keep-alive para evitar desconexión de proxies / navegadores
                    yield ": ping\n\n"

        except GeneratorExit:
            # Desconexión normal del navegador (cerró ventana, recargó o canceló conexión)
            logger.debug("GeneratorExit recibido para cliente %s", client.client_id)
        except Exception as exc:
            logger.exception("Error en stream SSE para cliente %s: %s", client.client_id, exc)
        finally:
            self.unregister(client.client_id)

    @staticmethod
    def _still_authorized(client):
        from core.database import db
        from core.auth import is_same_site
        with db.session_scope() as conn:
            row = conn.execute("SELECT is_active,role,assigned_site_key FROM users WHERE id=?", (client.user_id,)).fetchone()
        return bool(row and row["is_active"] and row["role"] == client.role and
                    is_same_site(row["assigned_site_key"], client.assigned_site_key))

    def get_active_clients(self) -> list[dict[str, Any]]:
        """Retorna telemetría de clientes activos para fines administrativos y auditoría."""
        with self._lock:
            return [
                {
                    "client_id": c.client_id,
                    "user_id": c.user_id,
                    "email": c.email,
                    "role": c.role,
                    "assigned_site_key": c.assigned_site_key,
                    "requested_site_key": c.requested_site_key,
                    "connected_at": c.connected_at.isoformat(),
                    "queue_size": c.queue.qsize(),
                }
                for c in self._clients.values()
            ]


sse_manager = SSEManager()
