import logging
import os
import sys
from pathlib import Path
from flask import Flask, render_template, redirect, url_for, jsonify, abort

# Configuración básica de logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger("SP_System")

# Asegurar path
BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from config.settings import SECRET_KEY, PORT, HOST, DEBUG
from core.database import db
from core.auth import get_current_user, login_required, site_access_required
from core.event_consumers import register_event_consumers
from modules.sites.registry import site_registry
from modules.auth.routes import auth_bp
from modules.sites.routes import sites_bp
from modules.events.routes import events_bp
from modules.scanner.delta_sync import delta_worker
from modules.pruning.routes import pruning_bp
from modules.pruning.scheduler import pruning_scheduler
from modules.admin.routes import admin_bp

def create_app() -> Flask:
    """Fábrica principal de la aplicación Flask para SP_System."""
    app = Flask(
        __name__,
        template_folder=str(BASE_DIR / "templates"),
        static_folder=str(BASE_DIR / "static")
    )

    app.secret_key = SECRET_KEY
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["JSON_AS_ASCII"] = False
    app.config["TEMPLATES_AUTO_RELOAD"] = True

    # 1. Inicializar base de datos y sincronizar catálogo de sitios
    db.init_db()
    site_registry.sync_to_db()

    # 2. Registrar consumidores desacoplados del EventBus
    register_event_consumers()

    # 3. Context processor para inyectar usuario y sitio en plantillas
    @app.context_processor
    def inject_global_context():
        user = get_current_user()
        default_site = site_registry.get_default_site()
        all_sites = [s.to_dict() for s in site_registry.list_sites()] if (user and user.get("role") == "superadmin") else []
        return {
            "current_user": user,
            "default_site": default_site.to_dict() if default_site else None,
            "all_sites": all_sites
        }

    # 4. Registrar Blueprints modulares
    app.register_blueprint(auth_bp)                          # /login, /logout, /me, /auth/...
    app.register_blueprint(sites_bp, url_prefix="/sites")   # /sites/...
    app.register_blueprint(sites_bp, url_prefix="/api/sites", name="api_sites") # /api/sites/...
    app.register_blueprint(events_bp, url_prefix="/events") # /events/stream, /events/log
    app.register_blueprint(events_bp, url_prefix="/api/events", name="api_events") # /api/events/stream, /api/events/webhook
    app.register_blueprint(pruning_bp, url_prefix="/api/pruning") # /api/pruning/simulate, /api/pruning/status, etc.
    app.register_blueprint(admin_bp)                         # /admin, /api/admin/...

    # Endpoints directos para el Frontend Dashboard (/api/site/...)
    from modules.sites.routes import get_site_data, get_version_map, get_site_metrics_detail, export_site_data
    app.add_url_rule("/api/site/data", "root_api_site_data", get_site_data, methods=["GET"])
    app.add_url_rule("/api/site/version-map", "root_api_site_version_map", get_version_map, methods=["GET"])
    app.add_url_rule("/api/site/metrics", "root_api_site_metrics", get_site_metrics_detail, methods=["GET"])
    app.add_url_rule("/api/site/export", "root_api_site_export", export_site_data, methods=["GET"])

    # 5. Rutas de Dashboard y Navegación Modular por Sitio
    @app.route("/dashboard/<identifier>", methods=["GET"])
    @login_required
    @site_access_required
    def site_dashboard_view(identifier: str):
        """Vista del Dashboard para un sitio específico (ej: /dashboard/calidad-ti, /dashboard/marketing)."""
        site = site_registry.get_by_slug(identifier) or site_registry.get(identifier)
        if not site:
            abort(404, description=f"Sitio '{identifier}' no registrado")
        return render_template("dashboard.html", site=site.to_dict())

    @app.route("/dashboard", methods=["GET"])
    @login_required
    def dashboard_redirect():
        """Redirige /dashboard al dashboard canónico del sitio asignado."""
        user = get_current_user()
        if user.get("role") == "superadmin":
            site_key = user["assigned_site_key"]
            site = (site_registry.get(site_key) or site_registry.get_by_slug(site_key)) if site_key else site_registry.get_default_site()
            if not site:
                return redirect("/admin")
            return redirect(f"/dashboard/{site.slug}")
        site_key = user["assigned_site_key"]
        site = site_registry.get(site_key) or site_registry.get_by_slug(site_key)
        if not site:
            abort(404, description="Sitio asignado no registrado")
        return redirect(f"/dashboard/{site.slug}")

    @app.route("/", methods=["GET"])
    @login_required
    def dashboard():
        """Ruta raíz: redirige al dashboard del sitio asignado del usuario."""
        user = get_current_user()
        if user.get("role") == "superadmin":
            return redirect("/admin")
        site_key = user["assigned_site_key"]
        site = site_registry.get(site_key) or site_registry.get_by_slug(site_key)
        if not site:
            abort(404, description="Sitio asignado no registrado")
        return redirect(f"/dashboard/{site.slug}")

    # 6. Endpoint de verificación de salud
    @app.route("/health", methods=["GET"])
    def health():
        return jsonify({
            "status": "healthy",
            "service": "SP_System",
            "mode": "read_only",
            "active_sites": [s.site_key for s in site_registry.list_sites()]
        })

    # 7. Cabeceras HTTP de Seguridad (Auditoría & Pentesting)
    @app.after_request
    def set_security_headers(response):
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; "
            "connect-src 'self'"
        )
        return response

    return app

app = create_app()

def find_available_port(host: str, preferred_port: int) -> int:
    import socket
    for p in [preferred_port, 5001, 5002, 5050, 8080]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, p))
                return p
            except OSError:
                continue
    return preferred_port

if __name__ == "__main__":
    import webbrowser
    actual_port = find_available_port(HOST, PORT)
    if actual_port != PORT:
        logger.warning("Puerto %s ocupado por otro proceso (SysAlm). Asignando puerto alternativo: %s", PORT, actual_port)

    local_display_host = "127.0.0.1" if HOST in ("0.0.0.0", "") else HOST
    server_url = f"http://{local_display_host}:{actual_port}"

    logger.info("=" * 60)
    logger.info("INICIANDO SP_SYSTEM - PUCP CALIDAD - TI")
    logger.info("Acceso Web Local: %s | Modo Debug: %s", server_url, DEBUG)
    if HOST == "0.0.0.0":
        try:
            from scripts.get_local_ip import get_local_ip
            logger.info("Acceso desde otro equipo: http://%s:%s", get_local_ip(), actual_port)
        except Exception:
            pass
    logger.info("Garantía: Modo 100% Sólo Lectura (GET) sobre Microsoft Graph")
    logger.info("=" * 60)

    # Iniciar DeltaSyncWorker y PruningSchedulerWorker en segundo plano si no es el proceso padre del reloader
    if not DEBUG or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        try:
            delta_worker.start()
            logger.info("DeltaSyncWorker arrancado en segundo plano con éxito.")
        except RuntimeError:
            pass  # El hilo ya pudo haber sido iniciado
        try:
            pruning_scheduler.start()
            logger.info("PruningSchedulerWorker arrancado en segundo plano con éxito.")
        except RuntimeError:
            pass

    # Abrir navegador automáticamente tras iniciar
    try:
        webbrowser.open(server_url)
    except Exception:
        pass

    app.run(host=HOST, port=actual_port, debug=DEBUG)
