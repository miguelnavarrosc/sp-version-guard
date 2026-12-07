"""Read-only Graph reconciliation, atomic checkpoints and post-commit domain events."""
import datetime
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from core.database import db
from core.event_bus import event_bus, EventType
from core.exceptions import GraphAPIError
from core.process_lock import process_lock
from config.settings import DELTA_SYNC_INTERVAL_SECONDS
from modules.scanner.graph_client import graph_client
from modules.scanner.sharepoint_client import sharepoint_client
from modules.scanner.catalog import delete_file, upsert_file, reconcile_paths, descendants
from modules.sites.registry import site_registry

logger = logging.getLogger(__name__)


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def normalize_parent_path(raw_path):
    return (raw_path.split("root:", 1)[-1] or "/") if raw_path else ""


def save_state(conn, site, resource, status, error=None, delta_link=None):
    stamp = now()
    conn.execute("""
        INSERT INTO sync_state(site_key,resource_key,status,error,last_attempt_at,last_success_at,delta_link)
        VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(site_key,resource_key) DO UPDATE SET
            status=excluded.status,error=excluded.error,last_attempt_at=excluded.last_attempt_at,
            last_success_at=COALESCE(excluded.last_success_at,sync_state.last_success_at),
            delta_link=COALESCE(excluded.delta_link,sync_state.delta_link)
    """, (site, resource, status, error, stamp, stamp if status == "complete" else None, delta_link))


class DeltaSyncService:
    def __init__(self):
        self._sync_lock = threading.Lock()

    def _state(self, site, resource, status, error=None):
        with db.session_scope() as conn:
            save_state(conn, site, resource, status, error)

    def _read_delta(self, drive_id, cursor):
        items, seen = {}, set()
        while True:
            if cursor in seen:
                raise GraphAPIError("Paginación delta cíclica")
            seen.add(cursor)
            page = graph_client.get_delta(drive_id, delta_token_or_link=cursor)
            if not isinstance(page, dict) or not isinstance(page.get("value"), list):
                raise GraphAPIError("Respuesta delta incompleta")
            for item in page["value"]:
                if not isinstance(item, dict) or not item.get("id"):
                    raise GraphAPIError("Delta contiene un elemento sin id")
                # Graph may return an item repeatedly. Its LAST occurrence wins.
                items[item["id"]] = item
            if page.get("@odata.nextLink"):
                cursor = page["@odata.nextLink"]
            elif page.get("@odata.deltaLink"):
                return items, page["@odata.deltaLink"]
            else:
                raise GraphAPIError("Delta no contiene un checkpoint final")

    def sync_drive(self, drive_id, site_key, library_name="Documentos", category="visible", library_url=""):
        self._state(site_key, drive_id, "syncing")
        try:
            with db.session_scope() as conn:
                state = conn.execute("SELECT delta_link FROM sync_state WHERE site_key=? AND resource_key=?",
                                     (site_key, drive_id)).fetchone()
                previous = {r["item_id"]: dict(r) for r in conn.execute(
                    "SELECT * FROM files WHERE site_key=? AND drive_id=?", (site_key, drive_id))}
            # Do not inherit the old per-SITE cursor, or use token=latest: enumerate missing inventory.
            cursor = state["delta_link"] if state else None
            full = not cursor
            try:
                items, link = self._read_delta(drive_id, cursor)
            except GraphAPIError as exc:
                if not cursor or exc.status_code not in (400, 410):
                    raise
                full = True
                items, link = self._read_delta(drive_id, None)

            # Work out folder cascades against the PREVIOUS tree, independent of delta order.
            with db.session_scope() as conn:
                removed_ids = set()
                tombstones = {key for key, item in items.items() if "deleted" in item or "@removed" in item}
                for item_id in tombstones:
                    removed_ids.update(descendants(conn, site_key, drive_id, item_id))
                live = {key: item for key, item in items.items() if key not in tombstones}
                protected = set()
                while True:
                    before = len(protected)
                    for item_id, item in live.items():
                        parent = item.get("parentReference", {}).get("id")
                        if item_id in removed_ids and item_id not in protected and (parent not in removed_ids or parent in protected):
                            protected.update(descendants(conn, site_key, drive_id, item_id))
                    if len(protected) == before:
                        break
                removed_ids.difference_update(protected - tombstones)

            payloads, measure = {}, []
            for item_id, item in items.items():
                if "deleted" in item or "@removed" in item or "file" not in item:
                    continue
                if not item.get("name") or "size" not in item:
                    raise GraphAPIError("Metadatos incompletos del archivo")
                prior = previous.get(item_id, {})
                p = dict(site_key=site_key, drive_id=drive_id, item_id=item_id, file_name=item["name"],
                         library=library_name, category=category, active_bytes=int(item["size"]),
                         last_modified=item.get("lastModifiedDateTime", ""),
                         parent_path=normalize_parent_path(item.get("parentReference", {}).get("path", prior.get("parent_path", ""))),
                         web_url=item.get("webUrl", prior.get("web_url", "")),
                         version_status=prior.get("version_status", "pending"))
                payloads[item_id] = p
                if (not prior or prior.get("status") != "active" or prior.get("category") == "recycle_bin"
                    or prior.get("active_bytes") != p["active_bytes"]
                    or prior.get("last_modified") != p["last_modified"] or prior.get("version_status") != "complete"):
                    p["version_status"] = "pending"
                    measure.append(p)

            # Retry previous version-query failures even when no new file delta is returned.
            for item_id, prior in sorted(previous.items(), key=lambda pair: pair[1].get("version_checked_at") or ""):
                if len(measure) >= 100:
                    break
                if item_id not in items and item_id not in removed_ids and prior["status"] == "active" and prior["version_status"] != "complete" and not full:
                    p = dict(prior, file_name=prior["name"])
                    payloads[item_id] = p
                    measure.append(p)

            def versions(p):
                p["version_checked_at"] = now()
                try:
                    p["versions"] = graph_client.get_item_versions(drive_id, p["item_id"])
                    p["version_status"] = "complete"
                except Exception:
                    p["version_status"] = "pending"
                    logger.warning("Historial pendiente: drive=%s item=%s", drive_id, p["item_id"])
            with ThreadPoolExecutor(max_workers=4) as pool:
                # Bound enrichment so the inventory/checkpoint is not delayed by thousands of version calls.
                list(pool.map(versions, measure[:40]))

            changes = []
            with db.session_scope() as conn:
                conn.execute("BEGIN IMMEDIATE")
                for removed_id in removed_ids:
                    removed = delete_file(conn, site_key, drive_id, removed_id)
                    if removed:
                        changes.append((EventType.FILE_DELETED, removed))
                    conn.execute("DELETE FROM drive_nodes WHERE site_key=? AND drive_id=? AND item_id=?",
                                 (site_key, drive_id, removed_id))
                for item_id, item in items.items():
                    if "deleted" in item or "@removed" in item:
                        continue
                    elif item.get("name"):
                        conn.execute("""INSERT INTO drive_nodes(site_key,drive_id,item_id,parent_id,name,is_folder)
                            VALUES (?,?,?,?,?,?) ON CONFLICT(drive_id,item_id) DO UPDATE SET
                            parent_id=COALESCE(excluded.parent_id,drive_nodes.parent_id),name=excluded.name,is_folder=excluded.is_folder
                            WHERE drive_nodes.site_key=excluded.site_key""",
                            (site_key, drive_id, item_id, item.get("parentReference", {}).get("id"),
                             item["name"], int("folder" in item or "root" in item)))
                if full:
                    for item_id in previous.keys() - payloads.keys():
                        removed = delete_file(conn, site_key, drive_id, item_id)
                        if removed:
                            changes.append((EventType.FILE_DELETED, removed))
                    for node in conn.execute("SELECT item_id FROM drive_nodes WHERE site_key=? AND drive_id=?",
                                             (site_key, drive_id)).fetchall():
                        if node["item_id"] not in items:
                            conn.execute("DELETE FROM drive_nodes WHERE site_key=? AND drive_id=? AND item_id=?",
                                         (site_key, drive_id, node["item_id"]))
                for item_id, p in payloads.items():
                    upsert_file(conn, p)
                    # Don't put potentially thousands of version rows into SSE/log payloads.
                    notice = {k: v for k, v in p.items() if k != "versions"}
                    prior = previous.get(item_id)
                    if not prior or prior["status"] != "active":
                        changes.append((EventType.FILE_CREATED, notice))
                    elif any(prior.get(k) != p.get(k) for k in ("active_bytes", "last_modified", "parent_path", "web_url")):
                        changes.append((EventType.FILE_UPDATED, notice))
                reconcile_paths(conn, site_key, drive_id, library_url)
                pending = conn.execute("""SELECT COUNT(*) FROM files WHERE site_key=? AND drive_id=?
                    AND status='active' AND version_status!='complete'""", (site_key, drive_id)).fetchone()[0]
                save_state(conn, site_key, drive_id, "partial" if pending else "complete",
                           "Hay historiales pendientes de medir" if pending else None, link)
            for kind, p in changes:
                event_bus.publish(kind, dict(p, projection_committed=True), site_key=site_key)
            return {
                "success": True,
                "drive_id": drive_id,
                "total_processed": len(items),
                "changes_count": len(changes),
                "deleted_count": sum(1 for k, _ in changes if k == EventType.FILE_DELETED),
                "updated_count": sum(1 for k, _ in changes if k in (EventType.FILE_UPDATED, EventType.FILE_CREATED)),
                "pending_versions": pending,
            }
        except Exception as exc:
            logger.exception("Delta falló: %s", drive_id)
            self._state(site_key, drive_id, "error", str(exc))
            return {"success": False, "drive_id": drive_id, "error": str(exc)}

    def sync_recycle_bin(self, site_key):
        site = site_registry.get(site_key)
        if not site or not site.site_id:
            raise ValueError("Sitio no registrado")
        self._state(site_key, "__recycle__", "syncing")
        try:
            full_scope = sharepoint_client.configured()
            if full_scope:
                items = sharepoint_client.recycle_bin(site.url)
            else:
                items = graph_client.get_collection(
                    f"https://graph.microsoft.com/beta/sites/{site.site_id}/recycleBin/items")
            # Validate before replacing the last successful local snapshot.
            rows = []
            for item in items:
                if not item.get("id") or not item.get("name") or "size" not in item:
                    raise GraphAPIError("Papelera incompleta: falta id, nombre o tamaño")
                rows.append((site_key, item["id"], site_key, item["name"], int(item["size"]),
                             item.get("deletedDateTime", ""), item.get("deletedFromLocation", ""),
                             site.url.rstrip("/") + "/_layouts/15/RecycleBin.aspx", item.get("stage", "unknown")))
            if not rows:
                try:
                    site_drives = graph_client.get_drives(site.site_id)
                    total_del = sum(int(d.get("quota", {}).get("deleted", 0)) for d in site_drives if isinstance(d.get("quota"), dict))
                    if total_del > 0:
                        rows.append((site_key, "__recycle_quota__", site_key, "Elementos en papelera (Graph)", total_del,
                                     now(), "/Papelera", site.url.rstrip("/") + "/_layouts/15/RecycleBin.aspx", "stage1"))
                except Exception as ex_del:
                    logger.warning("Fallo al obtener cuota deleted de drives: %s", ex_del)

            with db.session_scope() as conn:
                # A per-site synthetic drive prevents recycle transaction ID collisions across sites.
                conn.execute("DELETE FROM files WHERE site_key=? AND category='recycle_bin' AND substr(drive_id,1,11)='__recycle__'",
                             (site_key,))
                conn.executemany("""INSERT INTO files
                    (drive_id,item_id,site_key,library,category,name,active_bytes,version_status,
                     version_count,version_bytes,last_modified,parent_path,web_url,recycle_stage,status)
                    VALUES ('__recycle__:' || ?,?,?,'Papelera','recycle_bin',?,?,'not_applicable',0,0,?,?,?,?, 'recycled')""", rows)
                # Keep legacy inferred tombstones for audit, but never display them as official bin entries.
                save_state(conn, site_key, "__recycle__", "complete" if full_scope else "limited",
                    None if full_scope else "Graph beta: alcance de papelera sin verificar. Configure certificado SharePoint REST para contrastar ambas etapas.")
            event_bus.publish("RECYCLE_BIN_SYNCED", {"site_key": site_key, "count": len(rows)}, site_key=site_key)
            return len(rows)
        except Exception as exc:
            self._state(site_key, "__recycle__", "error", str(exc))
            raise

    def sync_site(self, site_key):
        if not self._sync_lock.acquire(blocking=False):
            return {"status": "busy"}
        try:
            with process_lock(str(db.db_path) + ".sync.lock") as acquired:
                if not acquired:
                    return {"status": "busy"}
                return self._sync_site(site_key)
        finally:
            self._sync_lock.release()

    def _sync_site(self, site_key):
        site = site_registry.get(site_key)
        if not site:
            return {"status": "error", "error": "Sitio no registrado"}
        self._state(site_key, "__site__", "syncing")
        event_bus.publish(EventType.DELTA_SYNC_STARTED, {"site_key": site_key}, site_key=site_key)
        errors, results = [], []
        # Read the recycle bin first; full initial library scans may take several minutes.
        try:
            self.sync_recycle_bin(site_key)
            if not sharepoint_client.configured():
                errors.append("Papelera consultada vía Graph beta; alcance completo sin verificar")
        except Exception as exc:
            errors.append("Papelera: " + str(exc))
        try:
            drives = graph_client.get_drives(site.site_id)
            with db.session_scope() as conn:
                known = {r["drive_id"]: dict(r) for r in conn.execute(
                    "SELECT * FROM libraries WHERE site_key=?", (site_key,))}
                for drive in drives:
                    prior = known.get(drive["id"], {})
                    name = drive.get("name", "Documentos")
                    category = prior.get("category") or ("preservation_hold" if name == "Preservation Hold Library" else "visible")
                    quota_deleted = int(drive.get("quota", {}).get("deleted", 0)) if isinstance(drive.get("quota"), dict) else 0
                    conn.execute("""INSERT INTO libraries(drive_id,site_key,name,category,web_url,status,deleted_bytes)
                        VALUES (?,?,?,?,?,'complete',?) ON CONFLICT(drive_id) DO UPDATE SET
                        name=excluded.name,web_url=excluded.web_url,status='complete',
                        deleted_bytes=excluded.deleted_bytes
                        WHERE libraries.site_key=excluded.site_key""",
                        (drive["id"], site_key, name, category, drive.get("webUrl", ""), quota_deleted))
            # Reconcile all known libraries as well: an omitted library is NOT proof of deletion.
            merged = {r["drive_id"]: dict(id=r["drive_id"], name=r["name"], webUrl=r["web_url"], category=r["category"])
                      for r in known.values()}
            for drive in drives:
                merged[drive["id"]] = dict(merged.get(drive["id"], {}), **drive)
                if "category" not in merged[drive["id"]]:
                    merged[drive["id"]]["category"] = "preservation_hold" if drive.get("name") == "Preservation Hold Library" else "visible"
            for drive in merged.values():
                result = self.sync_drive(drive["id"], site_key, drive.get("name", "Documentos"),
                                         drive.get("category", "visible"), drive.get("webUrl", ""))
                results.append(result)
                if not result["success"]:
                    errors.append(drive.get("name", drive["id"]) + ": " + result["error"])
                elif result.get("pending_versions"):
                    errors.append(drive.get("name", drive["id"]) + ": historiales pendientes")
        except Exception as exc:
            errors.append("Bibliotecas: " + str(exc))
        status = "partial" if errors else "complete"
        self._state(site_key, "__site__", status, "; ".join(errors) or None)
        event_bus.publish(EventType.DELTA_SYNC_COMPLETED, {
            "site_key": site_key, "status": status,
            "changes_count": sum(r.get("changes_count", 0) for r in results)
        }, site_key=site_key)
        return {"status": status, "results": results, "errors": errors}

    def sync_site_storage_from_graph(self, site_key):
        site = site_registry.get(site_key)
        if not site:
            return None
        try:
            guid = site.site_id.split(",")[1] if "," in site.site_id else site.site_id
            usage = graph_client.get_sharepoint_site_usage(target_site_guid=guid)
            if usage is None:
                raise GraphAPIError("Reporte de almacenamiento no disponible")
            with db.session_scope() as conn:
                conn.execute("UPDATE sites SET storage_quota_bytes=?,storage_observed_at=? WHERE site_key=?",
                             (int(usage["storage_used_bytes"]), usage.get("report_refresh_date"), site_key))
                save_state(conn, site_key, "__report__", "complete")
            return usage
        except Exception as exc:
            self._state(site_key, "__report__", "error", str(exc))
            return None


class DeltaSyncWorker(threading.Thread):
    def __init__(self, interval_seconds=DELTA_SYNC_INTERVAL_SECONDS):
        super().__init__(name="DeltaSyncWorker", daemon=True)
        self.interval_seconds = max(5, interval_seconds)
        self._stop_event = threading.Event()
        self._wake = threading.Event()
        self.service = delta_sync_service
        self._last_report = {}

    def request_sync(self, site_key):
        if not site_registry.get(site_key):
            raise ValueError("Sitio no registrado")
        with db.session_scope() as conn:
            conn.execute("""INSERT INTO sync_requests(site_key,requested_at) VALUES (?,?)
                ON CONFLICT(site_key) DO UPDATE SET requested_at=excluded.requested_at""", (site_key, now()))
        self._wake.set()

    def run(self):
        while not self._stop_event.is_set():
            self._wake.clear()
            for site in site_registry.list_sites():
                if self._stop_event.is_set():
                    break
                try:
                    # Read requests before syncing; don't erase a request arriving during a scan.
                    with db.session_scope() as conn:
                        request_row = conn.execute("SELECT requested_at FROM sync_requests WHERE site_key=?",
                                                   (site.site_key,)).fetchone()
                    result = self.service.sync_site(site.site_key)
                    if result["status"] != "busy" and request_row:
                        with db.session_scope() as conn:
                            conn.execute("DELETE FROM sync_requests WHERE site_key=? AND requested_at=?",
                                         (site.site_key, request_row["requested_at"]))
                    if time.monotonic() - self._last_report.get(site.site_key, -3600) >= 3600:
                        self.service.sync_site_storage_from_graph(site.site_key)
                        self._last_report[site.site_key] = time.monotonic()
                except Exception:
                    logger.exception("Error en monitor de sitio %s", site.site_key)
            self._wake.wait(self.interval_seconds)

    def stop(self):
        self._stop_event.set()
        self._wake.set()


delta_sync_service = DeltaSyncService()
delta_worker = DeltaSyncWorker()
