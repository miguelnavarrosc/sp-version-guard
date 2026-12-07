import datetime
import logging
from flask import Blueprint, request, jsonify, redirect, session, render_template, render_template_string
from werkzeug.security import generate_password_hash
from modules.auth.services import auth_service
from core.auth import login_required, get_current_user, is_same_site
from core.database import db
from core.exceptions import AuthenticationError
from modules.sites.registry import site_registry

logger = logging.getLogger(__name__)

auth_bp = Blueprint("auth", __name__)

LOGIN_HTML_FALLBACK = """
<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <title>SP_System - Iniciar Sesión</title>
    <style>
        body { background: #0f172a; color: #f8fafc; font-family: sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }
        .card { background: #1e293b; padding: 2rem; border-radius: 8px; width: 340px; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.5); }
        h2 { margin-top: 0; color: #38bdf8; }
        input { width: 100%; padding: 10px; margin: 8px 0 16px; border-radius: 4px; border: 1px solid #334155; background: #0f172a; color: white; box-sizing: border-box; }
        button { width: 100%; padding: 10px; background: #0284c7; color: white; border: none; border-radius: 4px; font-weight: bold; cursor: pointer; }
        button:hover { background: #0369a1; }
        .error { color: #f87171; font-size: 0.875rem; margin-bottom: 12px; }
    </style>
</head>
<body>
    <div class="card">
        <h2>SP_System Login</h2>
        <p style="font-size:0.85rem; color:#94a3b8;">Sistema de Monitoreo y Delta Sync SharePoint PUCP</p>
        {% if error %}<div class="error">{{ error }}</div>{% endif %}
        <form method="POST" action="/login">
            <label>Correo Electrónico:</label>
            <input type="email" name="email" autocomplete="username" required />
            <label>Contraseña:</label>
            <input type="password" name="password" autocomplete="current-password" required />
            <button type="submit">Ingresar</button>
        </form>
    </div>
</body>
</html>
"""

def _has_any_user() -> bool:
    with db.session_scope() as conn:
        row = conn.execute("SELECT COUNT(*) FROM users").fetchone()
        return bool(row and row[0] > 0)


@auth_bp.route("/setup", methods=["GET", "POST"])
def initial_setup():
    """Pantalla única de primer arranque para registrar al Superadministrador inicial."""
    if _has_any_user():
        if request.method == "GET":
            return redirect("/login")
        if request.is_json:
            return jsonify({"success": False, "error": "La configuración inicial ya fue completada."}), 403
        return redirect("/login")

    if request.method == "GET":
        return render_template("setup.html")

    data = request.get_json(silent=True) or request.form
    full_name = (data.get("full_name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    confirm = data.get("confirm_password") or ""

    def _err(msg: str, code: int = 400):
        if request.is_json:
            return jsonify({"success": False, "error": msg}), code
        return render_template("setup.html", error=msg, email=email, full_name=full_name), code

    if not full_name or not email or not password:
        return _err("Todos los campos son obligatorios.")
    if "@" not in email or "." not in email.split("@")[-1]:
        return _err("Ingrese un correo electrónico válido.")
    if len(password) < 8:
        return _err("La contraseña debe tener al menos 8 caracteres.")
    if password != confirm:
        return _err("Las contraseñas no coinciden.")

    now_str = datetime.datetime.now().isoformat(timespec="seconds")
    pw_hash = generate_password_hash(password)

    with db.session_scope() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT COUNT(*) FROM users").fetchone()
        if row and row[0] > 0:
            return _err("La configuración inicial ya fue completada.", 403)

        cur = conn.execute("""
            INSERT INTO users (email, password_hash, full_name, role, assigned_site_key, is_active, created_at)
            VALUES (?, ?, ?, 'superadmin', '', 1, ?)
        """, (email, pw_hash, full_name, now_str))
        new_user_id = cur.lastrowid

    session.clear()
    session["user_id"] = new_user_id
    session["user_email"] = email
    session["user_role"] = "superadmin"
    session["assigned_site_key"] = ""
    logger.info("Primer arranque completado: Superadministrador %s creado vía /setup.", email)

    if request.is_json:
        return jsonify({"success": True, "redirect": "/admin", "message": "Superadministrador creado correctamente."})
    return redirect("/admin")


@auth_bp.route("/login", methods=["GET", "POST"], endpoint="login_view")
@auth_bp.route("/auth/login", methods=["GET", "POST"])
def login():
    """Ruta para autenticación de usuarios (soporta JSON API y Formularios Web)."""
    from flask import render_template
    def _render_login(err=None):
        try:
            return render_template("login.html", error=err)
        except Exception:
            return render_template_string(LOGIN_HTML_FALLBACK, error=err)

    if request.method == "GET":
        if not _has_any_user():
            return redirect("/setup")
        current = get_current_user()
        if current:
            if current.get("role") == "superadmin":
                return redirect("/admin")
            site = site_registry.get(current.get("assigned_site_key")) or site_registry.get_by_slug(current.get("assigned_site_key"))
            site_slug = getattr(site, "slug", "") if site else ""
            destination = f"/dashboard/{site_slug}" if site_slug else "/"
            return redirect(destination)
        if request.headers.get("Accept") == "application/json":
            return jsonify({"authenticated": False, "login_url": "/login"})
        return _render_login()

    # Procesar POST (JSON o form-data)
    data = request.get_json(silent=True) or request.form
    email = data.get("email", "").strip()
    password = data.get("password", "")

    try:
        user = auth_service.login(email, password)
        assigned_site = site_registry.get(user.get("assigned_site_key")) or site_registry.get_by_slug(user.get("assigned_site_key"))
        site_slug = getattr(assigned_site, "slug", "") if assigned_site else ""
        if user.get("role") == "superadmin":
            default_target = "/admin"
        else:
            default_target = f"/dashboard/{site_slug}" if site_slug else "/"

        raw_next = request.args.get("next") or (data.get("next") if isinstance(data, dict) else None)
        if raw_next:
            from urllib.parse import urlsplit
            target = urlsplit(raw_next)
            if target.scheme or target.netloc or not raw_next.startswith("/") or raw_next.startswith("//") or "\\" in raw_next:
                next_url = "/"
            elif raw_next == "/":
                next_url = default_target
            else:
                if raw_next.startswith("/dashboard/"):
                    parts = raw_next.split("/")
                    req_slug = parts[2].split("?")[0] if len(parts) > 2 else ""
                    if req_slug and not is_same_site(req_slug, user.get("assigned_site_key", "")) and user.get("role") != "superadmin":
                        next_url = default_target
                    else:
                        next_url = raw_next
                else:
                    next_url = raw_next
        else:
            next_url = default_target

        if request.is_json:
            return jsonify({
                "success": True,
                "message": "Autenticación exitosa",
                "user": user,
                "redirect": next_url
            })
        return redirect(next_url)

    except AuthenticationError as exc:
        logger.warning("Fallo de autenticación para %s: %s", email, exc)
        if request.is_json:
            return jsonify({"success": False, "error": str(exc)}), 401
        return _render_login(err=str(exc)), 401
    except Exception as e:
        logger.exception("Error inesperado en login: %s", e)
        if request.is_json:
            return jsonify({"success": False, "error": "Error interno de autenticación"}), 500
        return _render_login(err="Error interno de autenticación"), 500

@auth_bp.route("/logout", methods=["GET", "POST"])
@auth_bp.route("/auth/logout", methods=["GET", "POST"])
def logout():
    """Cierra la sesión del usuario actual."""
    auth_service.logout()
    if request.is_json:
        return jsonify({
            "success": True,
            "message": "Sesión cerrada correctamente",
            "redirect": "/login"
        })
    return redirect("/login")

@auth_bp.route("/me", methods=["GET"])
@auth_bp.route("/auth/me", methods=["GET"])
@login_required
def me():
    """Retorna la información del usuario en sesión."""
    user = get_current_user()
    return jsonify({
        "success": True,
        "user": user
    })
