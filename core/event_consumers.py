"""Domain consumers; scanner notifications follow the database commit."""
import queue
import threading
from core.database import db
from core.event_bus import event_bus, EventType
from modules.scanner.catalog import delete_file, upsert_file

_sse_clients = {}
_sse_lock = threading.Lock()


def register_sse_client(site_key):
    client = queue.Queue(maxsize=100)
    with _sse_lock:
        _sse_clients.setdefault(site_key, []).append(client)
    return client


def unregister_sse_client(site_key, client):
    with _sse_lock:
        if client in _sse_clients.get(site_key, []):
            _sse_clients[site_key].remove(client)


def broadcast_to_sse(site_key, event):
    with _sse_lock:
        clients = list(_sse_clients.get(site_key, [])) + list(_sse_clients.get("*", []))
    for client in clients:
        try:
            client.put_nowait(event)
        except queue.Full:
            pass


def handle_file_deleted(event):
    p = event.get("data", event)
    site = event.get("site_key") or p.get("site_key")
    if not p.get("projection_committed"):
        with db.session_scope() as conn:
            result = delete_file(conn, site, p["drive_id"], p["item_id"])
        if result:
            p.update(result)
    broadcast_to_sse(site, event)


def handle_file_updated(event):
    p = event.get("data", event)
    site = event.get("site_key") or p.get("site_key")
    if not p.get("projection_committed"):
        with db.session_scope() as conn:
            upsert_file(conn, dict(p, site_key=site))
    broadcast_to_sse(site, event)


def handle_delta_completed(event):
    # Cursor and projection are committed together by the scanner.
    broadcast_to_sse(event.get("site_key"), event)


def handle_webhook(event):
    from modules.scanner.delta_sync import delta_worker
    from modules.sites.registry import site_registry
    resource = event.get("data", {}).get("resource", "")
    with db.session_scope() as conn:
        libraries = conn.execute("SELECT site_key,drive_id FROM libraries").fetchall()
    for site in site_registry.list_sites():
        if site.site_id in resource or any(r["site_key"] == site.site_key and r["drive_id"] in resource for r in libraries):
            delta_worker.request_sync(site.site_key)


def register_event_consumers():
    for ev in [EventType.FILE_DELETED, "file.deleted"]:
        event_bus.subscribe(ev, handle_file_deleted)
    for ev in [EventType.FILE_UPDATED, EventType.FILE_CREATED, "file.updated", "file.created"]:
        event_bus.subscribe(ev, handle_file_updated)
    for ev in [EventType.DELTA_SYNC_COMPLETED, "delta.completed"]:
        event_bus.subscribe(ev, handle_delta_completed)
    for ev in [EventType.STORAGE_RECALCULATED, "storage.recalculated"]:
        event_bus.subscribe(ev, lambda ev: broadcast_to_sse(ev.get("site_key"), ev))
    event_bus.subscribe(EventType.GRAPH_WEBHOOK_RECEIVED, handle_webhook)
