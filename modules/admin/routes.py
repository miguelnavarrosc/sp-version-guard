"""Módulo de Administración Global (solo superadmin): usuarios, sitios, programación y logs."""
import datetime
import json
import logging
import re
from functools import wraps
from urllib.parse import urlsplit
from flask import Blueprint, jsonify, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from config.settings import GRAPH_CONFIG_FILE
from core.auth import get_current_user, login_required
from core.crypto import decrypt_value, encrypt_value
from core.database import db
from modules.pruning.scheduler import pruning_scheduler
from modules.scanner.graph_client import graph_client
from modules.sites.registry import site_registry

logger = logging.getLogger(__name__)

admin_bp = Blueprint("admin", __name__)


def superadmin_required(view_func):
    """Restringe acceso exclusivamente al rol 'superadmin'."""
    @wraps(view_func)
    @login_required
    def wrapped(*args, **kwargs):
        user = get_current_user()
        if not user or user.get("role") != "superadmin":
            if request.path.startswith("/api/") or request.is_json:
                return jsonify({"success": False, "error": "Acceso restringido a Superadministrador."}), 403
            return redirect(url_for("dashboard_redirect"))
        return view_func(*args, **kwargs)
    return wrapped


@admin_bp.route("/admin", methods=["GET"])
@superadmin_required
def admin_panel_view():
    """Vista HTML del Panel de Administración Global."""
    return render_template("admin.html")


# ==========================================================================
# 1. Gestión de Usuarios
# ==========================================================================

@admin_bp.route("/api/admin/users", methods=["GET"])
@superadmin_required
def list_users():
    with db.session_scope() as conn:
        rows = conn.execute("""
            SELECT id, email, full_name, role, assigned_site_key, is_active, created_at
            FROM users
            ORDER BY id ASC
        """).fetchall()
    return jsonify({"success": True, "users": [dict(r) for r in rows]})


@admin_bp.route("/api/admin/users", methods=["POST"])
@superadmin_required
def create_user():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    full_name = (data.get("full_name") or "").strip()
    role = (data.get("role") or "operator").strip().lower()
    assigned_site_key = (data.get("assigned_site_key") or "").strip()

    if not email or not password or not full_name:
        return jsonify({"success": False, "error": "Correo, nombre y contraseña son obligatorios."}), 400
    if role not in ("operator", "admin", "superadmin"):
        return jsonify({"success": False, "error": "Rol inválido. Use operator, admin o superadmin."}), 400

    site_def = site_registry.get(assigned_site_key) or site_registry.get_by_slug(assigned_site_key)
    if site_def:
        assigned_site_key = site_def.site_key
    elif role != "superadmin":
        return jsonify({"success": False, "error": "El sitio asignado no está registrado."}), 400
    else:
        default_site = site_registry.get_default_site()
        assigned_site_key = default_site.site_key if default_site else ""

    now_str = datetime.datetime.now().isoformat(timespec="seconds")
    pw_hash = generate_password_hash(password)

    try:
        with db.session_scope() as conn:
            conn.execute("""
                INSERT INTO users (email, password_hash, full_name, role, assigned_site_key, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, 1, ?)
            """, (email, pw_hash, full_name, role, assigned_site_key, now_str))
        return jsonify({"success": True, "message": f"Usuario {email} creado correctamente."})
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            return jsonify({"success": False, "error": "Ya existe un usuario con ese correo."}), 409
        logger.exception("Error creando usuario: %s", exc)
        return jsonify({"success": False, "error": str(exc)}), 500


@admin_bp.route("/api/admin/users/<int:user_id>", methods=["PUT"])
@superadmin_required
def update_user(user_id: int):
    current = get_current_user()
    data = request.get_json(silent=True) or {}

    with db.session_scope() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            return jsonify({"success": False, "error": "Usuario no encontrado."}), 404

        role = (data.get("role") or row["role"]).strip().lower()
        if role not in ("operator", "admin", "superadmin"):
            return jsonify({"success": False, "error": "Rol inválido."}), 400

        full_name = (data.get("full_name") or row["full_name"]).strip()
        is_active = int(data["is_active"]) if "is_active" in data else int(row["is_active"])

        if current["id"] == user_id and (is_active == 0 or role != "superadmin"):
            return jsonify({"success": False, "error": "No puedes desactivarte ni quitarte el rol superadmin a ti mismo."}), 400

        assigned_site_key = (data.get("assigned_site_key") or row["assigned_site_key"]).strip()
        site_def = site_registry.get(assigned_site_key) or site_registry.get_by_slug(assigned_site_key)
        if site_def:
            assigned_site_key = site_def.site_key

        new_password = data.get("password") or ""
        if new_password.strip():
            pw_hash = generate_password_hash(new_password.strip())
            conn.execute("""
                UPDATE users
                SET full_name = ?, role = ?, assigned_site_key = ?, is_active = ?, password_hash = ?
                WHERE id = ?
            """, (full_name, role, assigned_site_key, is_active, pw_hash, user_id))
        else:
            conn.execute("""
                UPDATE users
                SET full_name = ?, role = ?, assigned_site_key = ?, is_active = ?
                WHERE id = ?
            """, (full_name, role, assigned_site_key, is_active, user_id))

    return jsonify({"success": True, "message": "Usuario actualizado correctamente."})


# ==========================================================================
# 2. Gestión de Sitios SharePoint
# ==========================================================================

@admin_bp.route("/api/admin/sites", methods=["GET"])
@superadmin_required
def list_admin_sites():
    sites_data = []
    with db.session_scope() as conn:
        db_rows = {
            r["site_key"].lower().rstrip("/"): dict(r)
            for r in conn.execute("SELECT * FROM sites").fetchall()
        }
        sched_rows = {
            r["site_key"].lower().rstrip("/"): dict(r)
            for r in conn.execute("SELECT * FROM pruning_schedules").fetchall()
        }

    for s in site_registry.list_sites(include_inactive=True):
        d = s.to_dict()
        key = d["site_key"].lower().rstrip("/")
        db_row = db_rows.get(key, {})
        d["status"] = db_row.get("status", d.get("status", "active"))
        used_bytes = db_row.get("storage_quota_bytes") or d.get("storage_quota_bytes") or 0
        d["storage_used_gb"] = round(int(used_bytes) / (1024 ** 3), 2)
        d["schedule"] = sched_rows.get(key, {
            "site_key": d["site_key"],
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
        })
        sites_data.append(d)

    return jsonify({"success": True, "sites": sites_data})


@admin_bp.route("/api/admin/sites", methods=["POST"])
@superadmin_required
def create_admin_site():
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    url = (data.get("url") or "").strip().rstrip("/")
    site_id = (data.get("site_id") or "").strip()
    primary_drive_id = (data.get("primary_drive_id") or "").strip()
    slug = (data.get("slug") or "").strip().lower()
    try:
        quota_gb = float(data.get("storage_quota_gb") or 25.0)
    except (TypeError, ValueError):
        quota_gb = 25.0

    if not name or not url:
        return jsonify({"success": False, "error": "Nombre y URL del sitio SharePoint son obligatorios."}), 400

    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return jsonify({"success": False, "error": "La URL del sitio no es válida."}), 400

    if not slug:
        leaf = parsed.path.rstrip("/").split("/")[-1] or name
        slug = re.sub(r"[^a-z0-9-]+", "-", leaf.lower()).strip("-")

    resolved_note = ""
    if not site_id:
        try:
            site_path = parsed.path.rstrip("/")
            info = graph_client.get(f"https://graph.microsoft.com/v1.0/sites/{parsed.netloc}:{site_path}")
            site_id = info.get("id", "")
            if site_id and not primary_drive_id:
                drives = graph_client.get(f"https://graph.microsoft.com/v1.0/sites/{site_id}/drives")
                for drv in drives.get("value", []):
                    if drv.get("driveType") == "documentLibrary":
                        primary_drive_id = drv.get("id", "")
                        break
            resolved_note = " (IDs resueltos automáticamente desde Microsoft Graph)"
        except Exception as exc:
            logger.warning("No se pudo resolver site_id automático para %s: %s", url, exc)
            resolved_note = " (guardado sin ID automático de Graph; verifique permisos o ingréselo manualmente)"

    quota_bytes = int(quota_gb * (1024 ** 3))
    with db.session_scope() as conn:
        conn.execute("""
            INSERT INTO sites (site_key, name, url, site_id, storage_quota_bytes, slug, primary_drive_id, storage_quota_gb, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active')
            ON CONFLICT(site_key) DO UPDATE SET
                name = excluded.name,
                url = excluded.url,
                site_id = CASE WHEN excluded.site_id != '' THEN excluded.site_id ELSE sites.site_id END,
                slug = excluded.slug,
                primary_drive_id = CASE WHEN excluded.primary_drive_id != '' THEN excluded.primary_drive_id ELSE sites.primary_drive_id END,
                storage_quota_gb = excluded.storage_quota_gb,
                status = 'active'
        """, (url, name, url, site_id, quota_bytes, slug, primary_drive_id, quota_gb))

    site_registry.reload_from_db()
    return jsonify({"success": True, "message": f"Sitio '{name}' registrado correctamente.{resolved_note}"})


@admin_bp.route("/api/admin/sites/status", methods=["PUT"])
@superadmin_required
def toggle_admin_site_status():
    data = request.get_json(silent=True) or {}
    site_key = (data.get("site_key") or "").strip().rstrip("/")
    status = (data.get("status") or "active").strip().lower()
    if status not in ("active", "inactive"):
        return jsonify({"success": False, "error": "Estado inválido."}), 400

    with db.session_scope() as conn:
        cur = conn.execute("UPDATE sites SET status = ? WHERE LOWER(RTRIM(site_key, '/')) = LOWER(?)", (status, site_key))
        if cur.rowcount == 0:
            return jsonify({"success": False, "error": "Sitio no encontrado."}), 404

    site_registry.reload_from_db()
    return jsonify({"success": True, "message": f"Estado del sitio actualizado a '{status}'."})


@admin_bp.route("/api/admin/sites", methods=["DELETE"])
@superadmin_required
def delete_admin_site():
    data = request.get_json(silent=True) or {}
    site_key = (data.get("site_key") or "").strip().rstrip("/")
    if not site_key:
        return jsonify({"success": False, "error": "site_key es obligatorio."}), 400

    with db.session_scope() as conn:
        row = conn.execute(
            "SELECT site_key, name FROM sites WHERE LOWER(RTRIM(site_key, '/')) = LOWER(?)",
            (site_key,),
        ).fetchone()
        if not row:
            return jsonify({"success": False, "error": "Sitio no encontrado."}), 404

        canonical_key = row["site_key"]
        site_name = row["name"]
        conn.execute(
            """
            DELETE FROM file_versions
            WHERE drive_id IN (
                SELECT drive_id FROM libraries WHERE LOWER(RTRIM(site_key, '/')) = LOWER(?)
            )
            """,
            (site_key,),
        )
        for table in ("files", "libraries", "drive_nodes", "sync_state", "sync_requests", "pruning_schedules", "sites"):
            conn.execute(f"DELETE FROM {table} WHERE LOWER(RTRIM(site_key, '/')) = LOWER(?)", (site_key,))

    site_registry.remove(canonical_key)
    site_registry.remove(site_key)
    return jsonify({"success": True, "message": f"Sitio '{site_name}' eliminado correctamente del sistema."})


# ==========================================================================
# 3. Programación Automática de Limpieza (Scheduler) y Ejecución de Prueba
# ==========================================================================

@admin_bp.route("/api/admin/schedules", methods=["PUT"])
@superadmin_required
def save_pruning_schedule():
    user = get_current_user()
    data = request.get_json(silent=True) or {}
    site_key = (data.get("site_key") or "").strip().rstrip("/")
    site_def = site_registry.get(site_key) or site_registry.get_by_slug(site_key)
    if not site_def:
        return jsonify({"success": False, "error": "Sitio no registrado."}), 404

    effective_key = site_def.site_key
    enabled = 1 if data.get("enabled") in (True, 1, "1", "true") else 0
    mode = "real" if data.get("mode") == "real" else "simulation"

    try:
        keep_last_n = max(1, min(100, int(data.get("keep_last_n") or 10)))
    except (TypeError, ValueError):
        keep_last_n = 10

    try:
        min_keep = max(1, min(50, int(data.get("min_keep_versions") or 3)))
    except (TypeError, ValueError):
        min_keep = 3

    allow_edit = 1 if data.get("allow_site_admin_edit", True) in (True, 1, "1", "true") else 0

    raw_days = data.get("days_of_week", "4")
    if isinstance(raw_days, list):
        days_clean = ",".join(str(d).strip() for d in raw_days if str(d).strip() in {"0", "1", "2", "3", "4", "5", "6"})
    else:
        days_clean = ",".join(d.strip() for d in str(raw_days).split(",") if d.strip() in {"0", "1", "2", "3", "4", "5", "6"})
    if not days_clean:
        days_clean = "4"

    run_time = (data.get("run_time") or "22:00").strip()
    if not re.match(r"^\d{2}:\d{2}$", run_time):
        return jsonify({"success": False, "error": "Hora inválida. Use formato HH:MM (ej. 22:00)."}), 400

    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    with db.session_scope() as conn:
        conn.execute("""
            INSERT INTO pruning_schedules
            (site_key, enabled, mode, keep_last_n, days_of_week, run_time, allow_site_admin_edit, min_keep_versions, updated_at, updated_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(site_key) DO UPDATE SET
                enabled = excluded.enabled,
                mode = excluded.mode,
                keep_last_n = excluded.keep_last_n,
                days_of_week = excluded.days_of_week,
                run_time = excluded.run_time,
                allow_site_admin_edit = excluded.allow_site_admin_edit,
                min_keep_versions = excluded.min_keep_versions,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
        """, (effective_key, enabled, mode, keep_last_n, days_clean, run_time, allow_edit, min_keep, now_iso, user["email"]))

    pruning_scheduler.wake_up()
    return jsonify({"success": True, "message": f"Programación guardada para {site_def.name}."})


@admin_bp.route("/api/admin/schedules/run-now", methods=["POST"])
@superadmin_required
def run_schedule_now():
    """Dispara inmediatamente la regla programada de un sitio para probar el worker."""
    user = get_current_user()
    data = request.get_json(silent=True) or {}
    site_key = (data.get("site_key") or "").strip()
    site_def = site_registry.get(site_key) or site_registry.get_by_slug(site_key)
    if not site_def:
        return jsonify({"success": False, "error": "Sitio no registrado."}), 404

    job_id = pruning_scheduler.run_schedule_now(site_def.site_key, triggered_by=user["email"])
    return jsonify({
        "success": True,
        "job_id": job_id,
        "message": f"Worker ejecutado en segundo plano para {site_def.name} (Job: {job_id})."
    })


# ==========================================================================
# 4. Configuración de Credenciales Microsoft Graph API (M365)
# ==========================================================================

def _mask_secret(secret: str) -> str:
    if not secret:
        return ""
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:4]}{'*' * (len(secret) - 8)}{secret[-4:]}"


@admin_bp.route("/api/admin/credentials", methods=["GET", "PUT"])
@superadmin_required
def admin_graph_credentials():
    """Consulta (enmascarada) o actualiza config/graph_credentials.json desde el Panel Admin."""
    if request.method == "GET":
        if not GRAPH_CONFIG_FILE.exists():
            return jsonify({
                "success": True,
                "configured": False,
                "tenant_id": "",
                "client_id": "",
                "client_secret_masked": "",
                "has_secret": False,
            })
        try:
            creds = json.loads(GRAPH_CONFIG_FILE.read_text(encoding="utf-8"))
            tenant_id = decrypt_value(creds.get("tenant_id") or "")
            client_id = decrypt_value(creds.get("client_id") or "")
            secret = decrypt_value(creds.get("client_secret") or "")
            return jsonify({
                "success": True,
                "configured": bool(tenant_id and client_id and secret),
                "tenant_id": tenant_id,
                "client_id": client_id,
                "client_secret_masked": _mask_secret(secret),
                "has_secret": bool(secret),
                "encrypted": str(creds.get("client_secret") or "").startswith("enc:"),
            })
        except Exception as exc:
            return jsonify({"success": False, "error": f"Error leyendo credenciales: {exc}"}), 500

    data = request.get_json(silent=True) or {}
    tenant_id = (data.get("tenant_id") or "").strip()
    client_id = (data.get("client_id") or "").strip()
    new_secret = (data.get("client_secret") or "").strip()

    if not tenant_id or not client_id:
        return jsonify({"success": False, "error": "Tenant ID y Client ID son obligatorios."}), 400

    existing_secret = ""
    if GRAPH_CONFIG_FILE.exists():
        try:
            raw_secret = json.loads(GRAPH_CONFIG_FILE.read_text(encoding="utf-8")).get("client_secret") or ""
            existing_secret = decrypt_value(raw_secret).strip()
        except Exception:
            existing_secret = ""

    effective_secret = new_secret or existing_secret
    if not effective_secret:
        return jsonify({"success": False, "error": "Client Secret es obligatorio en la configuración inicial."}), 400

    GRAPH_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "tenant_id": encrypt_value(tenant_id),
        "client_id": encrypt_value(client_id),
        "client_secret": encrypt_value(effective_secret),
    }
    GRAPH_CONFIG_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    graph_client.reload_credentials()

    return jsonify({
        "success": True,
        "message": "Credenciales de Microsoft Graph cifradas, guardadas y aplicadas en memoria.",
        "client_secret_masked": _mask_secret(effective_secret),
    })


@admin_bp.route("/api/admin/credentials/test", methods=["POST"])
@superadmin_required
def test_graph_credentials():
    """Prueba la conexión en vivo contra Microsoft Identity con las credenciales configuradas."""
    try:
        graph_client.reload_credentials()
        token = graph_client.get_token()
        if token:
            return jsonify({
                "success": True,
                "message": "Conexión exitosa con Microsoft Graph API (token OAuth adquirido correctamente)."
            })
        return jsonify({"success": False, "error": "No se obtuvo token de acceso."}), 500
    except Exception as exc:
        return jsonify({"success": False, "error": f"Fallo de conexión con Azure M365: {exc}"}), 400
