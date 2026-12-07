"""Isolated regression tests. No production DB or network is used.

Run: .venv/Scripts/python.exe -B -m unittest discover -s tests -p test_dynamic_sync.py -v
"""
import os
import sys
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

if "core.database" in sys.modules:
    raise RuntimeError("Ejecute esta suite de forma aislada antes de importar la base de datos")
_temporary = tempfile.TemporaryDirectory(prefix="sp-sync-tests-")
os.environ["SP_SYSTEM_DATABASE_PATH"] = str(Path(_temporary.name) / "test.sqlite3")

from core.database import db
from core.event_bus import event_bus, EventType
from core.event_consumers import handle_file_deleted, handle_file_updated
from core.exceptions import GraphAPIError, PermissionDeniedError
from core.process_lock import process_lock
from modules.scanner.graph_client import GraphClient
from modules.scanner.delta_sync import DeltaSyncService
from modules.scanner.catalog import upsert_file
from modules.sites.registry import site_registry
from modules.events.sse_manager import sse_manager
from run import create_app
logging.disable(logging.CRITICAL)


class DynamicSyncTests(unittest.TestCase):
    def setUp(self):
        event_bus.wait_idle()
        self.network = patch("requests.sessions.Session.request", side_effect=AssertionError("Network forbidden"))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.site = site_registry.get_default_site()
        self.key = self.site.site_key
        with db.session_scope() as conn:
            for table in ("files", "file_versions", "libraries", "drive_nodes", "sync_state", "sync_requests", "event_log"):
                conn.execute("DELETE FROM " + table)
            conn.execute("UPDATE sites SET storage_quota_bytes=1000,storage_observed_at='2026-09-01'")
        self.service = DeltaSyncService()
        self.graph = patch("modules.scanner.delta_sync.graph_client")
        self.client_graph = self.graph.start()
        self.addCleanup(self.graph.stop)
        self.client_graph.get_item_versions.return_value = []
        self.sharepoint = patch("modules.scanner.delta_sync.sharepoint_client")
        self.client_sp = self.sharepoint.start()
        self.addCleanup(self.sharepoint.stop)
        self.client_sp.configured.return_value = False
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 1

    def tearDown(self):
        event_bus.wait_idle()

    def item(self, id="f", size=100, name="archivo.pdf", parent="root", modified="2026-09-07T10:00:00Z"):
        return dict(id=id, name=name, size=size, file={}, lastModifiedDateTime=modified,
                    parentReference={"id": parent}, webUrl=self.site.url + "/Docs/" + name)

    def delta(self, values, link="https://graph.microsoft.com/v1.0/drives/d/root/delta?token=1"):
        self.client_graph.get_delta.return_value = {"value": values, "@odata.deltaLink": link}
        return self.service.sync_drive("d", self.key, "Docs", library_url=self.site.url + "/Docs")

    def files(self):
        with db.session_scope() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM files ORDER BY item_id")]

    def test_initial_delta_enumerates_and_removes_stale_catalog(self):
        with db.session_scope() as conn:
            upsert_file(conn, dict(site_key=self.key, drive_id="d", item_id="old", name="old.pdf"))
        self.assertTrue(self.delta([self.item()])["success"])
        self.assertIsNone(self.client_graph.get_delta.call_args.kwargs["delta_token_or_link"])
        self.assertEqual({r["item_id"]: r["status"] for r in self.files()}, {"f": "active", "old": "deleted"})

    def test_pagination_reads_all_pages(self):
        client = GraphClient()
        with patch.object(client, "get", side_effect=[
            {"value": [{"id": "a"}], "@odata.nextLink": "https://graph.microsoft.com/beta/page2"},
            {"value": [{"id": "b"}, {"id": "a"}]}]) as get:
            self.assertEqual(len(client.get_collection("sites/test/recycleBin/items")), 2)
            self.assertEqual(get.call_count, 2)

    def test_malformed_collection_is_error(self):
        client = GraphClient()
        with patch.object(client, "get", return_value={"@removed": {}, "status_code": 404}):
            with self.assertRaises(GraphAPIError):
                client.get_collection("sites/test/recycleBin/items")

    def test_http_404_and_410_are_not_tombstones(self):
        client = GraphClient()
        for code in (404, 410):
            with patch.object(client, "_get_headers", return_value={}), patch.object(client._session, "get", return_value=Mock(status_code=code)):
                with self.assertRaises(GraphAPIError) as caught:
                    client.get("drives/d/root/delta")
                self.assertEqual(caught.exception.status_code, code)

    def test_graph_forbids_mutations_and_foreign_pagination_hosts(self):
        client = GraphClient()
        for method in ("post", "delete", "put", "patch"):
            with self.assertRaises(PermissionDeniedError):
                getattr(client, method)("https://graph.microsoft.com/sites/s")
            with self.assertRaises(PermissionDeniedError):
                getattr(client._session, method)("https://graph.microsoft.com/sites/s")
        with self.assertRaises(GraphAPIError):
            client.get("https://attacker.example/next")

    def test_recycle_snapshot_error_preserves_previous_and_empty_clears(self):
        self.client_graph.get_collection.return_value = [dict(id="r", name="borrado.pdf", size=90)]
        self.assertEqual(self.service.sync_recycle_bin(self.key), 1)
        self.client_graph.get_collection.side_effect = GraphAPIError("denied", 403)
        with self.assertRaises(GraphAPIError):
            self.service.sync_recycle_bin(self.key)
        self.assertEqual(len(self.files()), 1)
        with db.session_scope() as conn:
            self.assertEqual(conn.execute("SELECT status FROM sync_state WHERE resource_key='__recycle__'").fetchone()[0], "error")
        self.client_graph.get_collection.side_effect = None
        self.client_graph.get_collection.return_value = []
        self.assertEqual(self.service.sync_recycle_bin(self.key), 0)
        self.assertEqual(self.files(), [])

    def test_recycle_does_not_double_count_active_or_versions(self):
        self.delta([self.item(size=100)])
        self.client_graph.get_collection.return_value = [dict(id="r", name="borrado.pdf", size=90)]
        self.service.sync_recycle_bin(self.key)
        data = self.client.get("/api/site/data?category=recycle_bin").get_json()["data"]
        self.assertEqual(data["metrics"]["active_bytes"], 100)
        self.assertEqual(data["metrics"]["recycle_bin_bytes"], 90)
        self.assertEqual(data["metrics"]["item_count"], 1)
        self.assertEqual(data["items"][0]["version_bytes"], 0)
        self.assertEqual(data["category_counts"]["recycle_bin"], 1)

    def test_duplicate_delete_and_restore(self):
        self.delta([self.item()])
        event = dict(site_key=self.key, data=dict(drive_id="d", item_id="f"))
        handle_file_deleted(event)
        handle_file_deleted(event)
        self.assertEqual(self.files()[0]["active_bytes"], 100)
        self.assertEqual(self.files()[0]["status"], "deleted")
        self.delta([self.item(size=200, name="restaurado.pdf")])
        row = self.files()[0]
        self.assertEqual((row["status"], row["category"], row["library"], row["active_bytes"]), ("active", "visible", "Docs", 200))

    def test_delta_failure_preserves_cursor_and_projection(self):
        self.delta([self.item()])
        self.client_graph.get_delta.side_effect = [
            {"value": [self.item(size=999)], "@odata.nextLink": "https://graph.microsoft.com/page2"},
            GraphAPIError("temporary", 503)]
        self.assertFalse(self.service.sync_drive("d", self.key)["success"])
        self.assertEqual(self.files()[0]["active_bytes"], 100)
        with db.session_scope() as conn:
            self.assertTrue(conn.execute("SELECT delta_link FROM sync_state WHERE resource_key='d'").fetchone()[0].endswith("token=1"))

    def test_expired_cursor_reenumerates_without_latest(self):
        self.delta([self.item()])
        self.client_graph.get_delta.side_effect = [GraphAPIError("gone", 410), {"value": [], "@odata.deltaLink": "https://graph.microsoft.com/new"}]
        self.assertTrue(self.service.sync_drive("d", self.key)["success"])
        self.assertIsNone(self.client_graph.get_delta.call_args.kwargs["delta_token_or_link"])
        self.assertEqual(self.files()[0]["status"], "deleted")

    def test_last_occurrence_wins(self):
        self.delta([self.item(size=100), {"id": "f", "deleted": {}}, self.item(size=300)])
        self.assertEqual(self.files()[0]["active_bytes"], 300)

    def test_folder_rename_updates_descendant_path(self):
        self.delta([dict(id="root", name="Docs", root={}, folder={}),
                    dict(id="folder", name="Antes", folder={}, parentReference={"id": "root"}), self.item(parent="folder")])
        self.delta([dict(id="folder", name="Después", folder={}, parentReference={"id": "root"})])
        row = self.files()[0]
        self.assertTrue(row["parent_path"].endswith("/Después"))
        self.assertIn("Despu%C3%A9s/archivo.pdf", row["web_url"])

    def test_versions_exclude_current_and_report_date_is_preserved(self):
        self.client_graph.get_item_versions.return_value = [dict(id="2.0", size=100), dict(id="1.0", size=80)]
        self.delta([self.item()])
        row = self.files()[0]
        self.assertEqual((row["version_count"], row["version_bytes"]), (1, 80))
        with db.session_scope() as conn:
            self.assertEqual(conn.execute("SELECT storage_observed_at FROM sites WHERE site_key=?", (self.key,)).fetchone()[0], "2026-09-01")

    def test_all_libraries_have_separate_checkpoints(self):
        self.client_graph.get_collection.return_value = []
        self.client_graph.get_drives.return_value = [dict(id="a", name="A"), dict(id="b", name="B")]
        self.client_graph.get_delta.side_effect = [dict(value=[], **{"@odata.deltaLink": "https://graph.microsoft.com/a"}),
                                                   dict(value=[], **{"@odata.deltaLink": "https://graph.microsoft.com/b"})]
        self.assertEqual(self.service.sync_site(self.key)["status"], "partial")
        with db.session_scope() as conn:
            cursors = dict(conn.execute("SELECT resource_key,delta_link FROM sync_state WHERE delta_link IS NOT NULL"))
        self.assertEqual(set(cursors), {"a", "b"})

    def test_zero_metrics_and_pagination_clamp(self):
        self.delta([])
        data = self.client.get("/api/site/data?page=999").get_json()["data"]
        self.assertEqual(data["metrics"]["item_count"], 0)
        self.assertEqual(data["pagination"]["page"], 1)

    def test_foreign_path_cannot_be_overridden_by_own_query(self):
        for route in ("storage", "files", "libraries"):
            response = self.client.get("/api/sites/foreign/" + route, query_string={"site": self.key})
            self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get("/api/events/stream?site=foreign").status_code, 403)
        self.assertEqual(self.client.get("/api/site/data?site=foreign").status_code, 403)

    def test_unknown_assignment_never_falls_back_to_default_portal(self):
        with db.session_scope() as conn:
            conn.execute("UPDATE users SET assigned_site_key='missing' WHERE id=1")
        try:
            self.assertEqual(self.client.get("/").status_code, 404)
            self.assertEqual(self.client.get("/api/site/data").status_code, 404)
        finally:
            with db.session_scope() as conn:
                conn.execute("UPDATE users SET assigned_site_key=? WHERE id=1", (self.key,))

    def test_webhook_validates_post_challenge_and_state(self):
        self.assertEqual(self.client.post("/api/events/webhook?validationToken=hello").data, b"hello")
        with patch.dict(os.environ, {"SP_SYSTEM_WEBHOOK_CLIENT_STATE": "test-secret"}):
            self.assertEqual(self.client.post("/api/events/webhook", json={"value": [{"clientState": "bad"}]}).status_code, 403)
            response = self.client.post("/api/events/webhook", json={"value": [{"clientState": "test-secret", "resource": "sites/" + self.site.site_id}]})
            self.assertEqual(response.status_code, 202)
            event_bus.wait_idle()
            with db.session_scope() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM sync_requests WHERE site_key=?", (self.key,)).fetchone()[0], 1)

    def test_manual_sync_is_queued_not_run_inside_request(self):
        response = self.client.post("/api/sites/calidad-ti/sync")
        self.assertEqual(response.status_code, 202)
        self.client_graph.get_delta.assert_not_called()

    def test_shared_lock_prevents_overlapping_process_work(self):
        path = str(db.db_path) + ".test.lock"
        with process_lock(path) as first:
            self.assertTrue(first)
            with process_lock(path) as second:
                self.assertFalse(second)

    def test_sse_is_site_scoped_after_commit(self):
        user = dict(id=1, email="test", role="operator", assigned_site_key=self.key)
        session = sse_manager.register(user)
        try:
            self.delta([self.item()])
            event_bus.wait_idle()
            event = session.queue.get_nowait()
            self.assertEqual(event["type"], EventType.FILE_CREATED)
            self.assertEqual(self.files()[0]["status"], "active")
            event_bus.publish(EventType.DELTA_SYNC_COMPLETED, {}, site_key="foreign")
            event_bus.wait_idle()
            self.assertTrue(session.queue.empty())
        finally:
            sse_manager.unregister(session.client_id)

    def test_graph_bin_scope_is_limited_not_certified_complete(self):
        self.client_graph.get_collection.return_value = []
        self.service.sync_recycle_bin(self.key)
        with db.session_scope() as conn:
            self.assertEqual(conn.execute("SELECT status FROM sync_state WHERE resource_key='__recycle__'").fetchone()[0], "limited")

    def test_rest_preserves_first_and_second_stage(self):
        self.client_sp.configured.return_value = True
        self.client_sp.recycle_bin.return_value = [dict(id="one",name="a.pdf",size=10,stage="first_stage"),
                                                  dict(id="two",name="b.pdf",size=20,stage="second_stage")]
        self.service.sync_recycle_bin(self.key)
        data = self.client.get("/api/site/data?category=recycle_bin").get_json()["data"]
        self.assertEqual({i["recycle_stage"] for i in data["items"]}, {"first_stage", "second_stage"})
        self.assertEqual(data["metrics"]["active_bytes"], 0)
        self.assertEqual(data["metrics"]["recycle_bin_bytes"], 30)

    def test_rest_collection_paginates_and_checks_host(self):
        from modules.scanner.sharepoint_client import SharePointClient
        client = SharePointClient()
        endpoint = self.site.url + "/_api/site/RecycleBin"
        responses = [Mock(status_code=200, json=lambda: {"value": [{"Id":"1","LeafName":"a","Size":10,"ItemState":1}],
                     "odata.nextLink": endpoint + "?$skiptoken=next"}),
                     Mock(status_code=200, json=lambda: {"value": [{"Id":"2","LeafName":"b","Size":20,"ItemState":2}]})]
        with patch.object(client, "_token", return_value="fake"), patch("modules.scanner.sharepoint_client.requests.get", side_effect=responses) as get:
            items = client.recycle_bin(self.site.url)
            self.assertEqual([i["stage"] for i in items], ["first_stage", "second_stage"])
            self.assertEqual(get.call_count, 2)
        evil = Mock(status_code=200, json=lambda: {"value": [], "odata.nextLink":"https://evil.example/next"})
        with patch.object(client, "_token", return_value="fake"), patch("modules.scanner.sharepoint_client.requests.get", return_value=evil) as get:
            with self.assertRaises(GraphAPIError):
                client.recycle_bin(self.site.url)
            self.assertEqual(get.call_count, 1)

    def test_deleted_folder_removes_descendants_but_keeps_moved_file(self):
        self.delta([dict(id="root",name="Docs",root={},folder={}),
                    dict(id="folder",name="Old",folder={},parentReference={"id":"root"}),
                    self.item(id="gone",parent="folder"), self.item(id="moved",parent="folder")])
        self.delta([dict(id="folder",deleted={}), self.item(id="moved",parent="root")])
        states = {r["item_id"]: r["status"] for r in self.files()}
        self.assertEqual(states, {"gone":"deleted", "moved":"active"})

    def test_version_enrichment_is_bounded_and_resumable(self):
        self.delta([self.item(id=str(i)) for i in range(45)])
        self.assertEqual(self.client_graph.get_item_versions.call_count, 40)
        self.assertEqual(sum(r["version_status"] == "pending" for r in self.files()), 5)
        self.delta([])
        self.assertEqual(sum(r["version_status"] == "pending" for r in self.files()), 0)

    def test_failed_versions_are_retried_without_erasing_inventory(self):
        self.client_graph.get_item_versions.side_effect = GraphAPIError("denied",403)
        self.delta([self.item()])
        self.assertEqual(self.files()[0]["active_bytes"], 100)
        self.assertEqual(self.files()[0]["version_status"], "pending")
        self.client_graph.get_item_versions.side_effect = None
        self.delta([])
        self.assertEqual(self.files()[0]["version_status"], "complete")

    def test_version_plan_preserves_sysalm_keep_latest_three(self):
        self.client_graph.get_item_versions.return_value = [dict(id=str(i),size=10) for i in (4,3,2,1)]
        self.delta([self.item()])
        with db.session_scope() as conn:
            row = conn.execute("SELECT SUM(keep_recommended),SUM(delete_candidate) FROM file_versions").fetchone()
        self.assertEqual(tuple(row), (3,1))

    def test_projection_transaction_failure_does_not_advance_cursor(self):
        self.delta([self.item()])
        with patch("modules.scanner.delta_sync.reconcile_paths", side_effect=RuntimeError("DB projection failed")):
            self.assertFalse(self.delta([self.item(size=700)], link="https://graph.microsoft.com/next")["success"])
        self.assertEqual(self.files()[0]["active_bytes"], 100)
        with db.session_scope() as conn:
            self.assertTrue(conn.execute("SELECT delta_link FROM sync_state WHERE resource_key='d'").fetchone()[0].endswith("token=1"))

    def test_authentication_and_safe_redirect(self):
        anonymous = self.app.test_client()
        self.assertEqual(anonymous.get("/api/site/data").status_code, 401)
        self.assertNotIn(b"admin123", anonymous.get("/login").data)
        result = anonymous.post("/login?next=https://evil.example", json={"email":"mnavarroi@calidadpucp.pe", "password":"admin123"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.get_json()["redirect"], "/")
        self.assertIn("HttpOnly", result.headers.get("Set-Cookie", ""))
        self.assertIn("SameSite=Lax", result.headers.get("Set-Cookie", ""))

    def test_zero_report_is_persisted(self):
        self.client_graph.get_sharepoint_site_usage.return_value = dict(storage_used_bytes=0,report_refresh_date="2026-09-07")
        self.service.sync_site_storage_from_graph(self.key)
        data = self.client.get("/api/site/data").get_json()["data"]
        self.assertEqual(data["metrics"]["storage_used_bytes"], 0)

    def test_recycle_export_excludes_inferred_tombstones(self):
        self.delta([self.item()])
        self.delta([dict(id="f",deleted={})])
        self.client_graph.get_collection.return_value=[dict(id="recycled",name="oficial.pdf",size=23)]
        self.service.sync_recycle_bin(self.key)
        export = self.client.get("/api/site/export?category=recycle_bin")
        self.assertEqual(export.status_code, 200)
        self.assertIn(b"oficial.pdf", export.data)
        self.assertNotIn(b"archivo.pdf", export.data)

    def test_disabled_user_cannot_keep_streaming(self):
        session = sse_manager.register(dict(id=1,email="test",role="admin",assigned_site_key=self.key))
        try:
            self.assertTrue(sse_manager._still_authorized(session))
            with db.session_scope() as conn:
                conn.execute("UPDATE users SET is_active=0 WHERE id=1")
            self.assertFalse(sse_manager._still_authorized(session))
        finally:
            with db.session_scope() as conn:
                conn.execute("UPDATE users SET is_active=1 WHERE id=1")
            sse_manager.unregister(session.client_id)

    def test_pending_history_never_resurrects_deleted_folder_child(self):
        self.client_graph.get_item_versions.side_effect = GraphAPIError("pending",503)
        self.delta([dict(id="root",name="Docs",root={},folder={}),
                    dict(id="folder",name="Old",folder={},parentReference={"id":"root"}), self.item(parent="folder")])
        self.client_graph.get_item_versions.reset_mock()
        self.delta([dict(id="folder",deleted={})])
        self.assertEqual(self.files()[0]["status"], "deleted")
        self.client_graph.get_item_versions.assert_not_called()

    def test_moved_subfolder_survives_deleted_parent_regardless_of_event_order(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                self.delta([dict(id="root",name="Docs",root={},folder={}),
                            dict(id="parent",name="Parent",folder={},parentReference={"id":"root"}),
                            dict(id="child",name="Child",folder={},parentReference={"id":"parent"}), self.item(parent="child")])
                events = [dict(id="parent",deleted={}), dict(id="child",name="Child",folder={},parentReference={"id":"root"})]
                self.delta(list(reversed(events)) if reverse else events)
                self.assertEqual(self.files()[0]["status"], "active")
                self.assertTrue(self.files()[0]["parent_path"].endswith("/Docs/Child"))


if __name__ == "__main__":
    unittest.main()
