from functools import wraps
from flask import session, redirect, url_for, request, jsonify, abort
from werkzeug.security import check_password_hash
from core.database import db
from core.exceptions import AuthenticationError, PermissionDeniedError

def verify_user_credentials(email: str, password: str) -> dict:
    """Verifica credenciales de usuario contra la tabla users en SQLite."""
    with db.session_scope() as conn:
        row = conn.execute("""
            SELECT id, email, password_hash, full_name, role, assigned_site_key, is_active
            FROM users
            WHERE LOWER(email) = LOWER(?)
        """, (email.strip(),)).fetchone()

        if not row:
            raise AuthenticationError("Credenciales inválidas o usuario no encontrado.")

        if not row["is_active"]:
            raise AuthenticationError("La cuenta de usuario está inactiva. Contacte al administrador.")

        if not check_password_hash(row["password_hash"], password):
            raise AuthenticationError("Credenciales inválidas o contraseña incorrecta.")

        return {
            "id": row["id"],
            "email": row["email"],
            "full_name": row["full_name"],
            "role": row["role"],
            "assigned_site_key": row["assigned_site_key"]
        }

def get_current_user() -> dict | None:
    """Obtiene el usuario autenticado desde la sesión actual."""
    user_id = session.get("user_id")
    if not user_id:
        return None

    with db.session_scope() as conn:
        row = conn.execute("""
            SELECT id, email, full_name, role, assigned_site_key, is_active
            FROM users
            WHERE id = ?
        """, (user_id,)).fetchone()

        if not row or not row["is_active"]:
            session.clear()
            return None

        return dict(row)

def login_required(view_func):
    """Decorador para proteger vistas que requieren autenticación."""
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        user = get_current_user()
        if not user:
            if request.path.startswith("/api/"):
                return jsonify({"success": False, "error": "No autenticado", "redirect": "/login"}), 401
            # Si el usuario intenta acceder a la raíz o login, redirigir limpiamente a /login sin parámetros
            if request.path in ["", "/", "/login"]:
                return redirect(url_for("auth.login_view"))
            # Usar únicamente la ruta relativa limpia (ej: /dashboard/marketing), NUNCA request.url con http://
            target = request.full_path.rstrip("?") if request.query_string else request.path
            return redirect(url_for("auth.login_view", next=target))
        return view_func(*args, **kwargs)
    return wrapped_view

def is_same_site(requested: str, assigned: str) -> bool:
    """Comprueba si el sitio solicitado coincide con el sitio asignado (por URL o slug)."""
    if not requested or not assigned:
        return False
    norm_req = requested.strip().rstrip("/").lower().replace("_", "-")
    norm_assigned = assigned.strip().rstrip("/").lower()
    if norm_req == norm_assigned:
        return True

    try:
        from modules.sites.registry import site_registry
        assigned_site_obj = site_registry.get(assigned) or site_registry.get_by_slug(assigned)
        req_site_obj = site_registry.get_by_slug(norm_req) or site_registry.get(norm_req)
        if assigned_site_obj and req_site_obj:
            return assigned_site_obj.site_key.strip().rstrip("/").lower() == req_site_obj.site_key.strip().rstrip("/").lower()
        if assigned_site_obj:
            if getattr(assigned_site_obj, "slug", "").lower() == norm_req:
                return True
            if assigned_site_obj.url.strip().rstrip("/").lower() == norm_req:
                return True
        if req_site_obj:
            if req_site_obj.site_key.strip().rstrip("/").lower() == norm_assigned:
                return True
            if req_site_obj.url.strip().rstrip("/").lower() == norm_assigned:
                return True
    except Exception:
        pass

    return False

def site_access_required(view_func):
    """Garantiza que el usuario solo pueda acceder y consultar datos de su sitio asignado."""
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        user = get_current_user()
        if not user:
            if request.path.startswith("/api/") or request.is_json or request.path.startswith("/sites/"):
                return jsonify({"success": False, "error": "No autenticado"}), 401
            return redirect(url_for("auth.login_view"))

        body = request.get_json(silent=True) if request.is_json else {}
        body = body if isinstance(body, dict) else {}
        requested_sites = [s for s in request.args.getlist("site") + request.args.getlist("site_key") +
                           [body.get("site"), body.get("site_key"), kwargs.get("identifier")] if s]
        requested_site = requested_sites[0] if requested_sites else None
        
        # Si no se especifica sitio en la petición, se inyecta su sitio asignado
        if not requested_site:
            return view_func(*args, **kwargs)

        assigned_site = user.get("assigned_site_key", "")

        # Aislamiento estricto por sitio: si el usuario no es superadmin y el sitio solicitado no es el asignado
        if user.get("role") != "superadmin" and any(
            not isinstance(s, str) or not is_same_site(s, assigned_site) for s in requested_sites
        ):
            if (
                request.path.startswith("/api/") 
                or request.is_json 
                or request.path.startswith("/sites/")
                or request.accept_mimetypes.best == "application/json"
            ):
                return jsonify({
                    "success": False,
                    "error": "Acceso denegado: No tiene permisos para visualizar este sitio."
                }), 403
            abort(403)

        return view_func(*args, **kwargs)
    return wrapped_view
