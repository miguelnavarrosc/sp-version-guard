import datetime
import logging
from flask import Blueprint, jsonify, request
from core.auth import get_current_user, login_required, site_access_required
from core.database import db
from modules.pruning.service import pruning_service
from modules.sites.registry import site_registry

logger = logging.getLogger(__name__)

pruning_bp = Blueprint("pruning", __name__)


@pruning_bp.route("/mode", methods=["GET"])
@login_required
def get_pruning_mode():
    """Consulta el modo actual del adaptador de poda (Mock o Real)."""
    return jsonify({
        "success": True,
        "mode": pruning_service.adapter.get_mode_name(),
        "mutation_enabled": pruning_service.adapter.is_mutation_enabled()
    })


@pruning_bp.route("/simulate", methods=["POST"])
@login_required
@site_access_required
def simulate_pruning():
    """Endpoint para ejecutar la simulación de poda de versiones históricas.
    
    Aislamiento y Seguridad:
    - No elimina ninguna versión real en Microsoft SharePoint ni en SQLite.
    - Opera estrictamente sobre el site_key provisto y autorizado.
    """
    user = get_current_user()
    if not user:
        return jsonify({"success": False, "error": "No autenticado"}), 401

    payload = request.get_json(silent=True) or {}
    requested_site = payload.get("site_key") or request.args.get("site") or user["assigned_site_key"]

    site_def = site_registry.get(requested_site) or site_registry.get_by_slug(requested_site)
    if not site_def:
        return jsonify({"success": False, "error": f"Sitio '{requested_site}' no reconocido"}), 404

    effective_site_key = site_def.site_key

    # Obtener el límite de versiones a conservar (keep_last_n)
    raw_limit = payload.get("keep_last_n") or request.args.get("keep_last_n") or 10
    try:
        keep_last_n = max(1, min(100, int(raw_limit)))
    except (ValueError, TypeError):
        keep_last_n = 10

    # Concurrencia
    raw_workers = payload.get("max_workers") or 4
    try:
        max_workers = max(1, min(8, int(raw_workers)))
    except (ValueError, TypeError):
        max_workers = 4

    logger.info(
        "Usuario %s solicitó simulación de poda en %s (keep_last_n: %d)",
        user["email"], site_def.name, keep_last_n
    )

    is_async = payload.get("async") in [True, 1, "true", "1"] or request.args.get("async") in ["1", "true"]
    if is_async:
        job_id = pruning_service.start_pruning_job(
            site_key=effective_site_key,
            keep_last_n=keep_last_n,
            is_simulation=True,
            max_workers=max_workers,
            trigger_type="manual",
            triggered_by=user["email"]
        )
        return jsonify({
            "success": True,
            "mode": "simulation",
            "job_id": job_id,
            "status": "running"
        })

    summary = pruning_service.run_pruning(
        site_key=effective_site_key,
        keep_last_n=keep_last_n,
        is_simulation=True,
        max_workers=max_workers,
        trigger_type="manual",
        triggered_by=user["email"]
    )

    return jsonify({
        "success": True,
        "mode": "simulation",
        "data": summary.to_dict()
    })


@pruning_bp.route("/execute", methods=["POST"])
@login_required
@site_access_required
def execute_pruning():
    """Endpoint para ejecutar la poda REAL de versiones históricas en Microsoft SharePoint.
    
    Aislamiento y Seguridad:
    - Exige autenticación y permisos sobre el sitio.
    - Se conecta a Microsoft Graph mediante SharePointVersionCleanerAdapter.
    - Elimina versiones permanentemente en M365 y actualiza la base de datos local SQLite.
    """
    user = get_current_user()
    if not user:
        return jsonify({"success": False, "error": "No autenticado"}), 401

    payload = request.get_json(silent=True) or {}
    requested_site = payload.get("site_key") or request.args.get("site") or user["assigned_site_key"]

    site_def = site_registry.get(requested_site) or site_registry.get_by_slug(requested_site)
    if not site_def:
        return jsonify({"success": False, "error": f"Sitio '{requested_site}' no reconocido"}), 404

    effective_site_key = site_def.site_key

    raw_limit = payload.get("keep_last_n") or request.args.get("keep_last_n") or 10
    try:
        keep_last_n = max(1, min(100, int(raw_limit)))
    except (ValueError, TypeError):
        keep_last_n = 10

    raw_workers = payload.get("max_workers") or 4
    try:
        max_workers = max(1, min(8, int(raw_workers)))
    except (ValueError, TypeError):
        max_workers = 4

    logger.warning(
        "⚠️ [PODA REAL SOLICITADA] Usuario %s solicitó ELIMINACIÓN REAL en SharePoint para %s (keep_last_n: %d)",
        user["email"], site_def.name, keep_last_n
    )

    is_async = payload.get("async") in [True, 1, "true", "1"] or request.args.get("async") in ["1", "true"]
    if is_async:
        job_id = pruning_service.start_pruning_job(
            site_key=effective_site_key,
            keep_last_n=keep_last_n,
            is_simulation=False,
            max_workers=max_workers,
            trigger_type="manual",
            triggered_by=user["email"]
        )
        return jsonify({
            "success": True,
            "mode": "real",
            "job_id": job_id,
            "status": "running"
        })

    summary = pruning_service.run_pruning(
        site_key=effective_site_key,
        keep_last_n=keep_last_n,
        is_simulation=False,
        max_workers=max_workers,
        trigger_type="manual",
        triggered_by=user["email"]
    )

    return jsonify({
        "success": True,
        "mode": "real",
        "data": summary.to_dict()
    })


@pruning_bp.route("/status", methods=["GET"])
@login_required
@site_access_required
def get_pruning_status():
    """Consulta el estado del trabajo de poda más reciente."""
    user = get_current_user()
    job_id = request.args.get("job_id")
    site_key = request.args.get("site") or user["assigned_site_key"]

    site_def = site_registry.get(site_key) or site_registry.get_by_slug(site_key)
    effective_site_key = site_def.site_key if site_def else site_key

    if job_id:
        job = pruning_service.get_job_status(job_id)
    else:
        job = pruning_service.get_latest_job_for_site(effective_site_key)

    if not job:
        return jsonify({
            "success": True,
            "status": "idle",
            "message": "No hay ningún proceso de poda activo ni reciente."
        })

    return jsonify({
        "success": True,
        "job": job
    })


@pruning_bp.route("/schedule", methods=["GET", "PUT"])
@login_required
@site_access_required
def site_pruning_schedule():
    """Consulta o ajusta (solo admin/superadmin dentro de límites) la programación automática de un sitio."""
    user = get_current_user()
    payload = request.get_json(silent=True) or {}
    requested_site = payload.get("site_key") or request.args.get("site") or user["assigned_site_key"]
    site_def = site_registry.get(requested_site) or site_registry.get_by_slug(requested_site)
    if not site_def:
        return jsonify({"success": False, "error": "Sitio no reconocido"}), 404

    effective_site_key = site_def.site_key

    if request.method == "GET":
        with db.session_scope() as conn:
            row = conn.execute("""
                SELECT site_key, enabled, mode, keep_last_n, days_of_week, run_time,
                       allow_site_admin_edit, min_keep_versions, last_run_at, last_status, last_message
                FROM pruning_schedules
                WHERE site_key = ?
            """, (effective_site_key,)).fetchone()

        schedule = dict(row) if row else {
            "site_key": effective_site_key,
            "enabled": 0,
            "mode": "simulation",
            "keep_last_n": 10,
            "days_of_week": "4",
            "run_time": "22:00",
            "allow_site_admin_edit": 1,
            "min_keep_versions": 3,
            "last_run_at": None,
            "last_status": None,
            "last_message": None,
        }
        return jsonify({"success": True, "schedule": schedule})

    # PUT: En modo híbrido (Opción 3), operator no puede editar programación; admin solo si allow_site_admin_edit=1 y respetando min_keep_versions
    role = user.get("role", "operator")
    if role not in ("admin", "superadmin"):
        return jsonify({"success": False, "error": "Solo administradores pueden modificar la programación."}), 403

    with db.session_scope() as conn:
        row = conn.execute("SELECT * FROM pruning_schedules WHERE site_key = ?", (effective_site_key,)).fetchone()
        if role == "admin" and row and not row["allow_site_admin_edit"]:
            return jsonify({"success": False, "error": "La edición desde el sitio está bloqueada por el Superadministrador."}), 403

        min_keep = int(row["min_keep_versions"]) if row and row["min_keep_versions"] else 3
        try:
            keep_last_n = int(payload.get("keep_last_n", row["keep_last_n"] if row else 10))
        except (TypeError, ValueError):
            keep_last_n = 10

        if role == "admin":
            keep_last_n = max(min_keep, min(100, keep_last_n))
        else:
            keep_last_n = max(1, min(100, keep_last_n))

        now_iso = datetime.datetime.now().isoformat(timespec="seconds")
        if row:
            conn.execute("""
                UPDATE pruning_schedules
                SET keep_last_n = ?, updated_at = ?, updated_by = ?
                WHERE site_key = ?
            """, (keep_last_n, now_iso, user["email"], effective_site_key))
        else:
            conn.execute("""
                INSERT INTO pruning_schedules (site_key, enabled, mode, keep_last_n, days_of_week, run_time, updated_at, updated_by)
                VALUES (?, 0, 'simulation', ?, '4', '22:00', ?, ?)
            """, (effective_site_key, keep_last_n, now_iso, user["email"]))

    return jsonify({"success": True, "keep_last_n": keep_last_n})


@pruning_bp.route("/logs", methods=["GET"])
@login_required
@site_access_required
def get_pruning_logs():
    """Lista el historial de ejecuciones de poda (manuales y automáticas) para el sitio."""
    user = get_current_user()
    requested_site = request.args.get("site") or request.args.get("site_key")
    limit = max(1, min(100, int(request.args.get("limit", 30) or 30)))

    with db.session_scope() as conn:
        if requested_site == "*" and user.get("role") == "superadmin":
            rows = conn.execute("""
                SELECT * FROM pruning_job_logs
                ORDER BY started_at DESC
                LIMIT ?
            """, (limit,)).fetchall()
        else:
            target = requested_site or user["assigned_site_key"]
            site_def = site_registry.get(target) or site_registry.get_by_slug(target)
            effective_site_key = site_def.site_key if site_def else target
            rows = conn.execute("""
                SELECT * FROM pruning_job_logs
                WHERE site_key = ?
                ORDER BY started_at DESC
                LIMIT ?
            """, (effective_site_key, limit)).fetchall()

    return jsonify({"success": True, "logs": [dict(r) for r in rows]})


@pruning_bp.route("/logs/<job_id>/items", methods=["GET"])
@login_required
def get_pruning_log_items(job_id: str):
    """Retorna el detalle de archivos y versiones depuradas/simuladas en un job específico."""
    user = get_current_user()
    limit = max(1, min(500, int(request.args.get("limit", 200) or 200)))

    with db.session_scope() as conn:
        job_row = conn.execute("SELECT site_key FROM pruning_job_logs WHERE job_id = ?", (job_id,)).fetchone()
        if not job_row:
            return jsonify({"success": False, "error": "Ejecución no encontrada"}), 404

        if user.get("role") != "superadmin":
            from core.auth import is_same_site
            if not is_same_site(job_row["site_key"], user.get("assigned_site_key", "")):
                return jsonify({"success": False, "error": "Acceso denegado"}), 403

        items = conn.execute("""
            SELECT file_name, parent_path, version_id, size_bytes, mode, action_status, logged_at
            FROM pruning_item_logs
            WHERE job_id = ?
            ORDER BY id DESC
            LIMIT ?
        """, (job_id, limit)).fetchall()

    return jsonify({"success": True, "items": [dict(r) for r in items]})
