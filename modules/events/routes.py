import json
import logging
import os
import hmac
from flask import Blueprint, Response, request, jsonify
from core.auth import login_required, site_access_required, get_current_user
from core.database import db
from core.event_bus import event_bus
from core.exceptions import PermissionDeniedError
from modules.events.sse_manager import sse_manager, normalize_site_key

logger = logging.getLogger(__name__)

events_bp = Blueprint("events", __name__)

@events_bp.route("/stream", methods=["GET"])
@events_bp.route("/api/events/stream", methods=["GET"])
@login_required
def event_stream():
    """
    Canal reactivo Server-Sent Events (SSE) con aislamiento estricto por sitio.
    Los clientes conectados reciben notificaciones en tiempo real cuando ocurren
    eventos como FILE_DELETED, FILE_UPDATED, DELTA_SYNC_COMPLETED.
    """
    user = get_current_user()
    requested_site = request.args.get("site")

    try:
        session = sse_manager.register(user, requested_site=requested_site)
    except PermissionDeniedError as exc:
        return jsonify({
            "success": False,
            "error": str(exc)
        }), 403

    return Response(
        sse_manager.stream(session),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Access-Control-Allow-Origin": "*"
        }
    )

@events_bp.route("/webhook", methods=["GET", "POST"])
@events_bp.route("/api/events/webhook", methods=["GET", "POST"])
def graph_webhook():
    """
    Endpoint para Microsoft Graph Webhooks (Change Notifications).
    - GET: Validación institucional de suscripción (retorna validationToken plano con status 200).
    - POST: Recepción asíncrona de notificaciones push de cambios (retorna 202 Accepted inmediato).
    """
    # 1. Fase de validación (Handshake inicial de Microsoft Graph)
    if request.method == "GET" or request.args.get("validationToken"):
        validation_token = request.args.get("validationToken")
        if validation_token:
            logger.info("Graph Webhook: Validación de suscripción exitosa.")
            return Response(validation_token, status=200, mimetype="text/plain")
        return Response("Falta parámetro validationToken", status=400, mimetype="text/plain")

    # 2. Fase de recepción de notificaciones push
    payload = request.get_json(silent=True) or {}
    notifications = payload.get("value", [])

    expected = os.environ.get("SP_SYSTEM_WEBHOOK_CLIENT_STATE", "")
    if not expected:
        return jsonify({"error": "Webhook no configurado; sondeo delta activo"}), 503
    if not isinstance(notifications, list) or not notifications:
        return jsonify({"error": "Notificación inválida"}), 400
    if any(not isinstance(n, dict) or not isinstance(n.get("clientState"), str) or
           not hmac.compare_digest(n["clientState"], expected) for n in notifications):
        return jsonify({"error": "Notificación no autorizada"}), 403

    logger.info("Graph Webhook: Recibidas %d notificaciones push de Graph", len(notifications))

    for notif in notifications:
        sub_id = notif.get("subscriptionId", "")
        client_state = notif.get("clientState", "")
        resource = notif.get("resource", "")
        change_type = notif.get("changeType", "")
        tenant_id = notif.get("tenantId")
        resource_data = notif.get("resourceData", {})
        expiration = notif.get("subscriptionExpirationDateTime")

        # Publicar en el EventBus para procesamiento asíncrono
        event_bus.publish_webhook_received(
            subscription_id=sub_id,
            client_state="",  # Never persist or broadcast the shared webhook secret.
            resource=resource,
            change_type=change_type,
            tenant_id=tenant_id,
            resource_data=resource_data,
            expiration_datetime=expiration
        )

    # Respuesta obligatoria e inmediata a Microsoft Graph (202 Accepted)
    return jsonify({
        "status": "accepted",
        "received_count": len(notifications)
    }), 202

@events_bp.route("/log", methods=["GET"])
@events_bp.route("/api/events/log", methods=["GET"])
@login_required
@site_access_required
def get_event_log():
    """Retorna los registros de auditoría de eventos de un sitio con paginación."""
    user = get_current_user()
    site_key = request.args.get("site") or user["assigned_site_key"]
    limit = min(100, max(10, request.args.get("limit", 50, type=int)))

    with db.session_scope() as conn:
        rows = conn.execute("""
            SELECT id, site_key, event_type, item_id, file_name, bytes_affected, details, timestamp
            FROM event_log
            WHERE site_key = ?
            ORDER BY id DESC
            LIMIT ?
        """, (site_key, limit)).fetchall()

    return jsonify({
        "success": True,
        "site_key": site_key,
        "count": len(rows),
        "events": [dict(r) for r in rows]
    })
