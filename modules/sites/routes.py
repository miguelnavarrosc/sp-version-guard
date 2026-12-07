import os
import math
import logging
import urllib.parse
from flask import Blueprint, request, jsonify, render_template, redirect, url_for, abort
from core.auth import login_required, get_current_user, site_access_required
from core.database import db
from modules.sites.registry import site_registry
from modules.scanner.storage_calculator import storage_calculator
from config.settings import DELTA_SYNC_INTERVAL_SECONDS

logger = logging.getLogger(__name__)

site_bp = Blueprint("sites", __name__)


def _require_site(identifier):
    site = site_registry.get(identifier) or site_registry.get_by_slug(identifier)
    if not site:
        abort(404, description="Sitio no registrado")
    return site


def build_management_url(library_url: str | None, file_url: str | None, fallback: str = "") -> str:
    """
    Construye la URL moderna integrada de SharePoint (Forms/AllItems.aspx?id=...&parent=...) para abrir
    el documento directamente dentro del portal de SharePoint con visor interactivo y acceso al
    'Historial de versiones', evitando que el navegador abra el PDF/archivo binario en una pestaña aislada.
    """
    if not file_url:
        return fallback
    if "Doc.aspx" in file_url or "_layouts" in file_url or "RecycleBin.aspx" in file_url:
        return file_url
    if not library_url:
        return file_url

    try:
        library_parsed = urllib.parse.urlsplit(library_url)
        file_parsed = urllib.parse.urlsplit(file_url)
        library_path = urllib.parse.unquote(library_parsed.path).rstrip("/")
        if "/Forms/" in library_path:
            library_path = library_path.split("/Forms/", 1)[0]
        file_path = urllib.parse.unquote(file_parsed.path)
        parent_path = file_path.rsplit("/", 1)[0] if "/" in file_path else library_path
        forms_path = urllib.parse.quote(f"{library_path}/Forms/AllItems.aspx", safe="/%")
        query = urllib.parse.urlencode(
            {"id": file_path, "parent": parent_path},
            quote_via=urllib.parse.quote,
        )
        return urllib.parse.urlunsplit(
            (library_parsed.scheme, library_parsed.netloc, forms_path, query, "")
        )
    except Exception:
        return file_url


def build_folder_url(library_url: str | None, file_url: str | None, fallback: str = "") -> str:
    """
    Construye la URL para abrir la carpeta contenedora directamente dentro de la biblioteca de SharePoint.
    """
    if not file_url:
        return fallback
    if "RecycleBin.aspx" in file_url:
        return file_url
    if not library_url:
        return file_url.rsplit("/", 1)[0] if "/" in file_url else fallback

    try:
        library_parsed = urllib.parse.urlsplit(library_url)
        file_parsed = urllib.parse.urlsplit(file_url)
        library_path = urllib.parse.unquote(library_parsed.path).rstrip("/")
        if "/Forms/" in library_path:
            library_path = library_path.split("/Forms/", 1)[0]
        file_path = urllib.parse.unquote(file_parsed.path)
        parent_path = file_path.rsplit("/", 1)[0] if "/" in file_path else library_path
        forms_path = urllib.parse.quote(f"{library_path}/Forms/AllItems.aspx", safe="/%")
        query = urllib.parse.urlencode(
            {"id": parent_path},
            quote_via=urllib.parse.quote,
        )
        return urllib.parse.urlunsplit(
            (library_parsed.scheme, library_parsed.netloc, forms_path, query, "")
        )
    except Exception:
        return file_url.rsplit("/", 1)[0] if "/" in file_url else fallback


@site_bp.route("/", methods=["GET"])
@login_required
def dashboard_view():
    """Vista principal del Dashboard del sitio asignado."""
    user = get_current_user()
    if not user:
        return redirect(url_for("auth.login_view"))

    site_key = user["assigned_site_key"]
    site_def = _require_site(site_key)

    return render_template(
        "dashboard.html",
        current_user=user,
        site=site_def.to_dict()
    )


@site_bp.route("/api/site/data", methods=["GET"])
@login_required
@site_access_required
def get_site_data():
    """Endpoint API para obtener métricas, catálogo de documentos paginado y filtros."""
    user = get_current_user()
    if not user:
        return jsonify({"success": False, "error": "No autenticado"}), 401

    requested_site = request.args.get("site") or user["assigned_site_key"]
    site_def = _require_site(requested_site)
    effective_site_key = site_def.site_key

    # Parámetros de consulta
    query = (request.args.get("q") or "").strip().lower()
    sort = request.args.get("sort", "size_desc")
    
    try:
        page = max(1, int(request.args.get("page", 1)))
        page_size = max(1, min(100, int(request.args.get("page_size", 6))))
    except ValueError:
        page = 1
        page_size = 6

    offset = (page - 1) * page_size

    category = (request.args.get("category") or "all").strip().lower()

    if request.args.get("refresh") == "1":
        try:
            primary_drive = getattr(site_def, "primary_drive_id", None)
            if primary_drive:
                from modules.scanner.graph_client import graph_client
                drive_info = graph_client.get(f"/drives/{primary_drive}")
                if isinstance(drive_info, dict) and "quota" in drive_info:
                    live_del = int(drive_info["quota"].get("deleted", 0))
                    with db.session_scope() as conn:
                        conn.execute("UPDATE libraries SET deleted_bytes = ? WHERE drive_id = ?",
                                     (live_del, primary_drive))
                        if live_del == 0:
                            conn.execute("DELETE FROM files WHERE site_key=? AND category='recycle_bin' AND substr(drive_id,1,11)='__recycle__'", (effective_site_key,))
            from modules.scanner.delta_sync import delta_worker
            delta_worker.request_sync(effective_site_key)
        except Exception as ref_err:
            logger.warning("Fallo al actualizar cuota desde Graph en request: %s", ref_err)

    with db.session_scope() as conn:
        sync_rows = [dict(r) for r in conn.execute("SELECT * FROM sync_state WHERE site_key=?", (effective_site_key,))]
        lib_recycle = conn.execute("SELECT COALESCE(SUM(deleted_bytes),0) FROM libraries WHERE site_key=?", (effective_site_key,)).fetchone()[0]
        file_recycle = conn.execute("SELECT COALESCE(SUM(active_bytes),0) FROM files WHERE site_key=? AND category='recycle_bin' AND substr(drive_id,1,11)='__recycle__'", (effective_site_key,)).fetchone()[0]
        recycle_bytes = max(lib_recycle, file_recycle)
        # 1. Información del sitio
        site_row = conn.execute("""
            SELECT site_key, name, url, storage_quota_bytes, storage_observed_at, status
            FROM sites
            WHERE site_key = ?
        """, (effective_site_key,)).fetchone()

        quota_bytes = int(site_row["storage_quota_bytes"] or 0) if site_row else 0
        observed_at = site_row["storage_observed_at"] if site_row else None

        # 2. Métricas globales del sitio y conteos por categoría
        agg = conn.execute("""
            SELECT 
                COUNT(*) as total_files,
                SUM(CASE WHEN status = 'active' AND category != 'recycle_bin' THEN 1 ELSE 0 END) as active_files,
                COALESCE(SUM(CASE WHEN status = 'active' AND category != 'recycle_bin' THEN active_bytes ELSE 0 END), 0) as total_active_bytes,
                COALESCE(SUM(CASE WHEN status = 'active' AND category != 'recycle_bin' THEN version_bytes ELSE 0 END), 0) as total_version_bytes,
                COALESCE(SUM(CASE WHEN status = 'active' AND category != 'recycle_bin' THEN version_count ELSE 0 END), 0) as total_version_count
            FROM files
            WHERE site_key = ?
        """, (effective_site_key,)).fetchone()

        total_files = agg["active_files"] or 0
        active_bytes = agg["total_active_bytes"] or 0
        version_bytes = agg["total_version_bytes"] or 0
        version_count = agg["total_version_count"] or 0
        classified_bytes = active_bytes + version_bytes + recycle_bytes
        residual_bytes = max(0, quota_bytes - classified_bytes)
        quota_used_pct = round((active_bytes / quota_bytes * 100), 2) if quota_bytes > 0 else 0.0
        coverage_pct = round((classified_bytes / quota_bytes * 100), 2) if quota_bytes > 0 else 0.0

        # Conteos de categorías (como en SysAlm)
        cat_counts = conn.execute("""
            SELECT
                COUNT(CASE WHEN status = 'active' AND category != 'recycle_bin' AND drive_id != '__recycle__' THEN 1 END) as count_all,
                COUNT(CASE WHEN category = 'visible' AND status = 'active' AND category != 'recycle_bin' THEN 1 END) as count_visible,
                COUNT(CASE WHEN version_count > 0 AND status = 'active' AND category != 'recycle_bin' THEN 1 END) as count_versions,
                COUNT(CASE WHEN category = 'system_hidden' AND status = 'active' AND category != 'recycle_bin' THEN 1 END) as count_hidden,
                COUNT(CASE WHEN category = 'preservation_hold' AND status = 'active' AND category != 'recycle_bin' THEN 1 END) as count_preservation,
                COUNT(CASE WHEN category = 'recycle_bin' AND substr(drive_id,1,11) = '__recycle__' THEN 1 END) as count_recycle
            FROM files
            WHERE site_key = ?
        """, (effective_site_key,)).fetchone()

        # 3. Consulta paginada y filtrada de documentos
        where_clauses = ["site_key = ?"]
        params = [effective_site_key]

        if category == "visible":
            where_clauses.append("category = 'visible' AND status = 'active' AND category != 'recycle_bin'")
        elif category == "versions":
            where_clauses.append("version_count > 0 AND status = 'active' AND category != 'recycle_bin'")
        elif category == "system_hidden":
            where_clauses.append("category = 'system_hidden' AND status = 'active' AND category != 'recycle_bin'")
        elif category == "preservation_hold":
            where_clauses.append("category = 'preservation_hold' AND status = 'active' AND category != 'recycle_bin'")
        elif category == "recycle_bin":
            where_clauses.append("category = 'recycle_bin' AND substr(drive_id,1,11) = '__recycle__'")
        else: # 'all'
            where_clauses.append("status = 'active' AND category != 'recycle_bin' AND drive_id != '__recycle__'")

        if query:
            where_clauses.append("(LOWER(name) LIKE ? OR LOWER(library) LIKE ? OR LOWER(parent_path) LIKE ?)")
            like_term = f"%{query}%"
            params.extend([like_term, like_term, like_term])

        where_sql = " AND ".join(where_clauses)

        # Conteo de elementos filtrados
        count_cur = conn.execute(f"SELECT COUNT(*) FROM files WHERE {where_sql}", params)
        filtered_count = count_cur.fetchone()[0]
        page = min(page, max(1, math.ceil(filtered_count / page_size)))
        offset = (page - 1) * page_size

        # Ordenamiento por impacto total (Activo + Historial de Versiones)
        order_by = {
            "size_desc": "(COALESCE(active_bytes, 0) + COALESCE(version_bytes, 0)) DESC, active_bytes DESC, name ASC",
            "size_asc": "(COALESCE(active_bytes, 0) + COALESCE(version_bytes, 0)) ASC, active_bytes ASC, name ASC",
            "versions_desc": "COALESCE(version_bytes, 0) DESC, COALESCE(version_count, 0) DESC, active_bytes DESC",
            "date_desc": "last_modified DESC, name ASC",
            "name_asc": "name ASC"
        }.get(sort, "(COALESCE(active_bytes, 0) + COALESCE(version_bytes, 0)) DESC, active_bytes DESC, name ASC")

        query_sql = f"""
            SELECT drive_id, item_id, site_key, library, category, name,
                   active_bytes, version_status, version_count, version_bytes,
                   last_modified, parent_path, web_url, recycle_stage
            FROM files
            WHERE {where_sql}
            ORDER BY {order_by}
            LIMIT ? OFFSET ?
        """
        item_params = params + [page_size, offset]
        rows = conn.execute(query_sql, item_params).fetchall()

        # Mapeo de URLs de bibliotecas del sitio
        lib_url_map = {}
        for lb in conn.execute("SELECT name, drive_id, web_url FROM libraries WHERE site_key = ?", (effective_site_key,)).fetchall():
            if lb["name"] and lb["web_url"]:
                lib_url_map[lb["name"]] = lb["web_url"]
            if lb["drive_id"] and lb["web_url"]:
                lib_url_map[lb["drive_id"]] = lb["web_url"]

        default_lib_url = f"{site_def.url.rstrip('/')}/Documentos%20compartidos"

        items = []
        for r in rows:
            filename = r["name"] or ""
            _, ext = os.path.splitext(filename)
            extension = ext.lower() if ext else ""

            web_url = r["web_url"] or ""
            lib_name = r["library"] or "Documentos"
            lib_url = lib_url_map.get(r["drive_id"]) or lib_url_map.get(lib_name) or default_lib_url

            management_url = build_management_url(lib_url, web_url, fallback=web_url)
            folder_url = build_folder_url(lib_url, web_url, fallback=lib_url)

            items.append({
                "drive_id": r["drive_id"],
                "item_id": r["item_id"],
                "name": filename,
                "extension": extension,
                "library": lib_name,
                "library_url": lib_url,
                "category": r["category"],
                "recycle_stage": r["recycle_stage"],
                "active_bytes": r["active_bytes"] or 0,
                "version_status": r["version_status"] or "complete",
                "version_count": r["version_count"] or 0,
                "version_bytes": r["version_bytes"] or 0,
                "total_bytes": (r["active_bytes"] or 0) + (r["version_bytes"] or 0),
                "last_modified": r["last_modified"],
                "parent_path": r["parent_path"] or f"/{lib_name}",
                "web_url": web_url,
                "management_url": management_url,
                "folder_url": folder_url
            })

        # 4. Obtener bibliotecas del sitio
        lib_rows = conn.execute("""
            SELECT l.drive_id, l.name, l.category, l.status, l.web_url,
                   COUNT(CASE WHEN f.status = 'active' AND f.category != 'recycle_bin' THEN f.item_id END) as item_count,
                   COALESCE(SUM(CASE WHEN f.status = 'active' AND f.category != 'recycle_bin' THEN f.active_bytes ELSE 0 END), 0) as active_bytes,
                   COALESCE(SUM(CASE WHEN f.status = 'active' AND f.category != 'recycle_bin' THEN f.version_bytes ELSE 0 END), 0) as version_bytes
            FROM libraries l
            LEFT JOIN files f ON l.drive_id = f.drive_id AND l.site_key = f.site_key
            WHERE l.site_key = ?
            GROUP BY l.drive_id
            ORDER BY active_bytes DESC
        """, (effective_site_key,)).fetchall()

        libraries = []
        for lr in lib_rows:
            l_act = lr["active_bytes"] or 0
            l_ver = lr["version_bytes"] or 0
            libraries.append({
                "drive_id": lr["drive_id"],
                "name": lr["name"],
                "category": lr["category"],
                "status": lr["status"],
                "web_url": lr["web_url"],
                "item_count": lr["item_count"] or 0,
                "active_bytes": l_act,
                "version_bytes": l_ver,
                "total_bytes": l_act + l_ver
            })

    total_pages = max(1, math.ceil(filtered_count / page_size)) if filtered_count > 0 else 1
    start_record = offset + 1 if filtered_count > 0 else 0
    end_record = min(offset + page_size, filtered_count)

    return jsonify({
        "success": True,
        "data": {
            "site": {
                "site_key": site_def.site_key,
                "name": site_def.name,
                "url": site_def.url,
                "storage_observed_at": observed_at
            },
            "sync": {"resources": sync_rows, "interval_seconds": DELTA_SYNC_INTERVAL_SECONDS},
            "metrics": {
                "storage_used_bytes": quota_bytes,
                "quota_bytes": quota_bytes,
                "active_bytes": active_bytes,
                "version_bytes": version_bytes,
                "version_count": version_count,
                "residual_unidentified_bytes": residual_bytes,
                "possible_overlap_bytes": max(0, classified_bytes - quota_bytes),
                "recycle_bin_bytes": recycle_bytes,
                "item_count": total_files,
                "total_files": total_files,
                "coverage_pct": coverage_pct
            },
            "category_counts": {
                "all": cat_counts["count_all"] or 0,
                "visible": cat_counts["count_visible"] or 0,
                "versions": cat_counts["count_versions"] or 0,
                "system_hidden": cat_counts["count_hidden"] or 0,
                "preservation_hold": cat_counts["count_preservation"] or 0,
                "recycle_bin": cat_counts["count_recycle"] or 0
            },
            "current_category": category,
            "libraries": libraries,
            "items": items,
            "pagination": {
                "page": page,
                "page_size": page_size,
                "total": filtered_count,
                "pages": total_pages,
                "start": start_record,
                "end": end_record
            }
        }
    })


@site_bp.route("/export", methods=["GET"])
@site_bp.route("/api/site/export", methods=["GET"])
@login_required
@site_access_required
def export_site_data():
    """Exporta los datos filtrados del sitio a formato CSV."""
    import io
    import csv
    import datetime
    from flask import Response

    user = get_current_user()
    requested_site = request.args.get("site") or user["assigned_site_key"]
    site_def = _require_site(requested_site)
    effective_site_key = site_def.site_key

    view = request.args.get("view", "items").strip().lower()
    category = (request.args.get("category") or "all").strip().lower()
    query = (request.args.get("q") or "").strip().lower()

    output = io.StringIO()
    writer = csv.writer(output)

    with db.session_scope() as conn:
        if view == "libraries":
            writer.writerow(["Portal", "Biblioteca", "Categoría", "Estado", "Elementos", "Activo (bytes)", "Versiones (bytes)", "Total (bytes)", "URL"])
            lib_rows = conn.execute("""
                SELECT l.drive_id, l.name, l.category, l.status, l.web_url,
                       COUNT(CASE WHEN f.status = 'active' AND f.category != 'recycle_bin' THEN f.item_id END) as item_count,
                       COALESCE(SUM(CASE WHEN f.status = 'active' AND f.category != 'recycle_bin' THEN f.active_bytes ELSE 0 END), 0) as active_bytes,
                       COALESCE(SUM(CASE WHEN f.status = 'active' AND f.category != 'recycle_bin' THEN f.version_bytes ELSE 0 END), 0) as version_bytes
                FROM libraries l
                LEFT JOIN files f ON l.drive_id = f.drive_id AND l.site_key = f.site_key
                WHERE l.site_key = ?
                GROUP BY l.drive_id
                ORDER BY active_bytes DESC
            """, (effective_site_key,)).fetchall()

            for lr in lib_rows:
                act = lr["active_bytes"] or 0
                ver = lr["version_bytes"] or 0
                writer.writerow([site_def.name, lr["name"], lr["category"], lr["status"], lr["item_count"], act, ver, act + ver, lr["web_url"]])
        else:
            writer.writerow(["Portal", "Biblioteca", "Categoría", "Elemento", "Extensión", "Activo (bytes)", "Versiones", "Historial (bytes)", "Total (bytes)", "Ruta SharePoint", "URL SharePoint"])
            where_clauses = ["site_key = ?"]
            params = [effective_site_key]

            if category == "visible":
                where_clauses.append("category = 'visible' AND status = 'active' AND category != 'recycle_bin'")
            elif category == "versions":
                where_clauses.append("version_count > 0 AND status = 'active' AND category != 'recycle_bin'")
            elif category == "system_hidden":
                where_clauses.append("category = 'system_hidden' AND status = 'active' AND category != 'recycle_bin'")
            elif category == "preservation_hold":
                where_clauses.append("category = 'preservation_hold' AND status = 'active' AND category != 'recycle_bin'")
            elif category == "recycle_bin":
                where_clauses.append("category = 'recycle_bin' AND substr(drive_id,1,11) = '__recycle__'")
            else:
                where_clauses.append("status = 'active' AND category != 'recycle_bin' AND drive_id != '__recycle__'")

            if query:
                where_clauses.append("(LOWER(name) LIKE ? OR LOWER(library) LIKE ? OR LOWER(parent_path) LIKE ?)")
                like_term = f"%{query}%"
                params.extend([like_term, like_term, like_term])

            where_sql = " AND ".join(where_clauses)
            rows = conn.execute(f"""
                SELECT library, category, name, active_bytes, version_count, version_bytes, parent_path, web_url
                FROM files
                WHERE {where_sql}
                ORDER BY (COALESCE(active_bytes, 0) + COALESCE(version_bytes, 0)) DESC, active_bytes DESC, name ASC
            """, params).fetchall()

            for r in rows:
                _, ext = os.path.splitext(r["name"] or "")
                act = r["active_bytes"] or 0
                ver = r["version_bytes"] or 0
                writer.writerow([site_def.name, r["library"], r["category"], r["name"], ext.lower(), act, r["version_count"], ver, act + ver, r["parent_path"], r["web_url"]])

    content = output.getvalue()
    filename = f"SP_System_{site_def.name.replace(' ', '_')}_{view}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    response = Response(content, mimetype="text/csv", headers={
        "Content-Disposition": f"attachment; filename={filename}",
        "Content-Type": "text/csv; charset=utf-8"
    })
    return response


@site_bp.route("/api/site/version-map", methods=["GET"])
@login_required
def get_version_map():
    """Retorna las versiones históricas de un archivo específico."""
    drive_id = request.args.get("drive_id", "").strip()
    item_id = request.args.get("item_id", "").strip()

    if not drive_id or not item_id:
        return jsonify({"success": False, "error": "Parámetros drive_id e item_id son obligatorios."}), 400

    with db.session_scope() as conn:
        file_row = conn.execute("""
            SELECT name, library, parent_path, web_url, active_bytes, version_count, version_bytes, site_key
            FROM files
            WHERE drive_id = ? AND item_id = ?
        """, (drive_id, item_id)).fetchone()

        if not file_row:
            return jsonify({"success": False, "error": "Archivo no encontrado en catálogo."}), 404

        user = get_current_user()
        if user and user.get("role") != "superadmin":
            from core.auth import is_same_site
            if not is_same_site(file_row["site_key"], user.get("assigned_site_key", "")):
                return jsonify({"success": False, "error": "Acceso denegado: No tiene permisos para este archivo."}), 403

        # Sincronización en vivo con Microsoft Graph para detectar si se eliminaron versiones en SharePoint
        versions_changed = False
        try:
            from modules.scanner.graph_client import graph_client
            from core.event_bus import event_bus, EventType
            live_versions = graph_client.get_item_versions(drive_id, item_id)
            if isinstance(live_versions, list) and len(live_versions) > 0:
                old_v_count = file_row["version_count"] or 0
                old_v_bytes = file_row["version_bytes"] or 0
                new_v_count = max(0, len(live_versions) - 1)
                new_v_bytes = sum(int(v.get("size", 0)) for v in live_versions[1:])

                if new_v_count != old_v_count or new_v_bytes != old_v_bytes:
                    versions_changed = True
                    conn.execute("DELETE FROM file_versions WHERE drive_id=? AND item_id=?", (drive_id, item_id))
                    for index, v in enumerate(live_versions):
                        conn.execute("""INSERT INTO file_versions
                            (drive_id,item_id,version_id,version_order,size_bytes,last_modified,modified_by,
                             is_current,keep_recommended,delete_candidate) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                            (drive_id, item_id, v["id"], index, int(v.get("size", 0)),
                             v.get("lastModifiedDateTime"), (v.get("lastModifiedBy") or {}).get("user", {}).get("displayName", ""),
                             int(index == 0), int(index < 3), int(index >= 3)))

                    conn.execute("""UPDATE files SET version_count=?, version_bytes=?, version_status='complete', version_checked_at=datetime('now')
                                    WHERE drive_id=? AND item_id=?""",
                                 (new_v_count, new_v_bytes, drive_id, item_id))

                    # Notificar al EventBus para actualizar métricas de almacenamiento por SSE
                    event_bus.publish(EventType.STORAGE_RECALCULATED, {
                        "site_key": file_row["site_key"],
                        "item_id": item_id,
                        "old_versions": old_v_count,
                        "new_versions": new_v_count,
                        "bytes_freed": max(0, old_v_bytes - new_v_bytes)
                    }, site_key=file_row["site_key"])
        except Exception as exc:
            logger.debug("Consulta de versiones en vivo omitida (usando snapshot local): %s", exc)

        version_rows = conn.execute("""
            SELECT version_id, version_order, size_bytes, last_modified, modified_by,
                   is_current, keep_recommended, delete_candidate
            FROM file_versions
            WHERE drive_id = ? AND item_id = ?
            ORDER BY version_order ASC
        """, (drive_id, item_id)).fetchall()

        versions = []
        total_mapped = len(version_rows)
        kept_count = 0
        delete_candidates_count = 0
        recoverable_bytes = 0

        for vr in version_rows:
            is_del = bool(vr["delete_candidate"])
            if is_del:
                delete_candidates_count += 1
                recoverable_bytes += (vr["size_bytes"] or 0)
            else:
                kept_count += 1

            versions.append({
                "version_id": vr["version_id"],
                "version_order": vr["version_order"],
                "size_bytes": vr["size_bytes"] or 0,
                "last_modified": vr["last_modified"],
                "modified_by": vr["modified_by"],
                "is_current": bool(vr["is_current"]),
                "keep_recommended": bool(vr["keep_recommended"]),
                "delete_candidate": is_del
            })

        # Obtener biblioteca del archivo
        lib_url_map = {}
        for lb in conn.execute("SELECT name, drive_id, web_url FROM libraries WHERE site_key = ?", (file_row["site_key"],)).fetchall():
            if lb["name"] and lb["web_url"]:
                lib_url_map[lb["name"]] = lb["web_url"]
            if lb["drive_id"] and lb["web_url"]:
                lib_url_map[lb["drive_id"]] = lb["web_url"]

        site_def_for_file = site_registry.get(file_row["site_key"])
        default_lib_url = f"{site_def_for_file.url.rstrip('/')}/Documentos%20compartidos" if site_def_for_file else ""
        lib_url = lib_url_map.get(drive_id) or lib_url_map.get(file_row["library"]) or default_lib_url

        mg_url = build_management_url(lib_url, file_row["web_url"], fallback=file_row["web_url"])
        fd_url = build_folder_url(lib_url, file_row["web_url"], fallback=lib_url)

    return jsonify({
        "success": True,
        "data": {
            "file": {
                "name": file_row["name"],
                "library": file_row["library"],
                "parent_path": file_row["parent_path"],
                "management_url": mg_url,
                "folder_url": fd_url,
                "web_url": file_row["web_url"]
            },
            "summary": {
                "mapped": total_mapped,
                "kept": kept_count,
                "delete_candidates": delete_candidates_count,
                "delete_candidate_bytes": recoverable_bytes,
                "versions_changed": versions_changed
            },
            "versions": versions
        }
    })


@site_bp.route("/api/site/metrics", methods=["GET"])
@login_required
@site_access_required
def get_site_metrics_detail():
    """Retorna las métricas detalladas calculadas por StorageCalculator."""
    user = get_current_user()
    site_key = request.args.get("site") or user["assigned_site_key"]
    metrics = storage_calculator.get_site_metrics(_require_site(site_key).site_key)
    return jsonify({
        "success": True,
        "metrics": metrics
    })


# --- Rutas RESTful adicionales (/sites/, /sites/<identifier>/...) ---

def _resolve_site(identifier: str):
    site = site_registry.get_by_slug(identifier)
    if not site:
        site = site_registry.get(identifier)
    return site

@site_bp.route("/list", methods=["GET"])
@login_required
def list_sites():
    """Retorna la lista de sitios registrados."""
    user = get_current_user()
    all_sites = site_registry.list_sites()
    if user["role"] != "superadmin":
        sites_data = [s.to_dict() for s in all_sites if s.site_key == user["assigned_site_key"]]
    else:
        sites_data = [s.to_dict() for s in all_sites]
    return jsonify({"success": True, "count": len(sites_data), "sites": sites_data})

@site_bp.route("/<identifier>", methods=["GET"])
@login_required
@site_access_required
def get_site_details(identifier: str):
    """Retorna la información y métricas principales de un sitio."""
    site = _resolve_site(identifier)
    if not site:
        return jsonify({"success": False, "error": f"Sitio '{identifier}' no encontrado."}), 404
    metrics = storage_calculator.get_site_metrics(site.site_key)
    return jsonify({"success": True, "site": site.to_dict(), "storage": metrics})

@site_bp.route("/<identifier>/storage", methods=["GET"])
@login_required
@site_access_required
def get_site_storage(identifier: str):
    site = _resolve_site(identifier)
    if not site:
        return jsonify({"success": False, "error": "Sitio no encontrado."}), 404
    metrics = storage_calculator.get_site_metrics(site.site_key)
    return jsonify({"success": True, "metrics": metrics})

@site_bp.route("/<identifier>/libraries", methods=["GET"])
@login_required
@site_access_required
def get_site_libraries(identifier: str):
    site = _resolve_site(identifier)
    if not site:
        return jsonify({"success": False, "error": "Sitio no encontrado."}), 404
    with db.session_scope() as conn:
        rows = conn.execute("""
            SELECT drive_id, site_key, name, category, web_url, status
            FROM libraries
            WHERE site_key = ?
            ORDER BY name ASC
        """, (site.site_key,)).fetchall()
    return jsonify({"success": True, "libraries": [dict(r) for r in rows]})

@site_bp.route("/<identifier>/files", methods=["GET"])
@login_required
@site_access_required
def get_site_files(identifier: str):
    site = _resolve_site(identifier)
    if not site:
        return jsonify({"success": False, "error": "Sitio no encontrado."}), 404
    page = max(1, request.args.get("page", 1, type=int))
    per_page = min(100, max(1, request.args.get("per_page", 25, type=int)))
    offset = (page - 1) * per_page

    with db.session_scope() as conn:
        count_cur = conn.execute("SELECT COUNT(*) FROM files WHERE site_key = ? AND status = 'active' AND category != 'recycle_bin'", (site.site_key,))
        total_items = count_cur.fetchone()[0]
        rows = conn.execute("""
            SELECT drive_id, item_id, site_key, library, category, name,
                   active_bytes, version_status, version_count, version_bytes,
                   last_modified, parent_path, web_url, status
            FROM files
            WHERE site_key = ? AND status = 'active' AND category != 'recycle_bin'
            ORDER BY (COALESCE(active_bytes, 0) + COALESCE(version_bytes, 0)) DESC, active_bytes DESC, name ASC
            LIMIT ? OFFSET ?
        """, (site.site_key, per_page, offset)).fetchall()

    return jsonify({
        "success": True,
        "pagination": {"page": page, "per_page": per_page, "total_items": total_items},
        "files": [dict(r) for r in rows]
    })

@site_bp.route("/<identifier>/files/<item_id>/versions", methods=["GET"])
@login_required
@site_access_required
def get_site_file_versions(identifier: str, item_id: str):
    site = _resolve_site(identifier)
    if not site:
        return jsonify({"success": False, "error": "Sitio no encontrado."}), 404
    with db.session_scope() as conn:
        file_row = conn.execute("SELECT * FROM files WHERE site_key = ? AND item_id = ?", (site.site_key, item_id)).fetchone()
        if not file_row:
            return jsonify({"success": False, "error": "Archivo no encontrado."}), 404
        versions = conn.execute("SELECT * FROM file_versions WHERE drive_id = ? AND item_id = ? ORDER BY version_order DESC",
                                (file_row["drive_id"], item_id)).fetchall()
    return jsonify({"success": True, "file": dict(file_row), "versions": [dict(v) for v in versions]})

@site_bp.route("/<identifier>/sync", methods=["POST"])
@login_required
@site_access_required
def trigger_site_sync(identifier: str):
    from modules.scanner.delta_sync import delta_worker
    site = _resolve_site(identifier)
    if not site:
        return jsonify({"success": False, "error": "Sitio no encontrado."}), 404
    delta_worker.request_sync(site.site_key)
    return jsonify({"success": True, "status": "queued"}), 202

# Alias export
sites_bp = site_bp
