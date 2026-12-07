"""Transactional local projection. Never writes to SharePoint."""
from urllib.parse import quote, unquote, urlsplit


def delete_file(conn, site_key, drive_id, item_id):
    row = conn.execute("SELECT * FROM files WHERE site_key=? AND drive_id=? AND item_id=?",
                       (site_key, drive_id, item_id)).fetchone()
    if not row or row["status"] != "active":
        return None
    # Delta tombstones are not official recycle-bin entries.
    conn.execute("UPDATE files SET status='deleted' WHERE site_key=? AND drive_id=? AND item_id=?",
                 (site_key, drive_id, item_id))
    conn.execute("UPDATE libraries SET deleted_bytes = COALESCE(deleted_bytes, 0) + ? WHERE drive_id = ?",
                 (row["active_bytes"] or 0, drive_id))
    return {"site_key": site_key, "drive_id": drive_id, "item_id": item_id,
            "file_name": row["name"], "bytes_affected": row["active_bytes"],
            "bytes_freed": row["active_bytes"], "active_bytes_removed": row["active_bytes"]}


def descendants(conn, site_key, drive_id, item_id):
    return {r[0] for r in conn.execute("""WITH RECURSIVE subtree(id) AS (
        SELECT ? UNION SELECT n.item_id FROM drive_nodes n JOIN subtree s ON n.parent_id=s.id
        WHERE n.site_key=? AND n.drive_id=?
    ) SELECT id FROM subtree""", (item_id, site_key, drive_id))}


def upsert_file(conn, p):
    previous = conn.execute("SELECT site_key FROM files WHERE drive_id=? AND item_id=?",
                            (p["drive_id"], p["item_id"])).fetchone()
    if previous and previous["site_key"] != p["site_key"]:
        raise ValueError("Conflicto de aislamiento del catálogo")
    conn.execute("""
        INSERT INTO files (drive_id,item_id,site_key,library,category,name,active_bytes,
                           last_modified,parent_path,web_url,status,version_status)
        VALUES (?,?,?,?,?,?,?,?,?,?,'active',?)
        ON CONFLICT(drive_id,item_id) DO UPDATE SET
            library=excluded.library,category=excluded.category,name=excluded.name,
            active_bytes=excluded.active_bytes,last_modified=excluded.last_modified,
            parent_path=excluded.parent_path,web_url=excluded.web_url,status='active',
            version_status=excluded.version_status
    """, (p["drive_id"], p["item_id"], p["site_key"], p.get("library", "Documentos"),
          p.get("category", "visible"), p.get("file_name", p.get("name")), p.get("active_bytes", 0),
          p.get("last_modified", ""), p.get("parent_path", ""), p.get("web_url", ""),
          p.get("version_status", "pending")))
    versions = p.get("versions")
    if p.get("version_checked_at"):
        conn.execute("UPDATE files SET version_checked_at=? WHERE site_key=? AND drive_id=? AND item_id=?",
                     (p["version_checked_at"], p["site_key"], p["drive_id"], p["item_id"]))
    if versions is not None:
        conn.execute("DELETE FROM file_versions WHERE drive_id=? AND item_id=?", (p["drive_id"], p["item_id"]))
        for index, v in enumerate(versions):
            conn.execute("""INSERT INTO file_versions
                (drive_id,item_id,version_id,version_order,size_bytes,last_modified,modified_by,
                 is_current,keep_recommended,delete_candidate) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (p["drive_id"], p["item_id"], v["id"], index, int(v.get("size", 0)),
                 v.get("lastModifiedDateTime"), (v.get("lastModifiedBy") or {}).get("user", {}).get("displayName", ""),
                 int(index == 0), int(index < 3), int(index >= 3)))
        conn.execute("""UPDATE files SET version_count=?,version_bytes=?,version_status='complete'
                        WHERE site_key=? AND drive_id=? AND item_id=?""",
                     (max(0, len(versions)-1), sum(int(v.get("size", 0)) for v in versions[1:]),
                      p["site_key"], p["drive_id"], p["item_id"]))


def reconcile_paths(conn, site_key, drive_id, library_url):
    """Recompute descendants when a parent folder is renamed or moved."""
    nodes = {r["item_id"]: dict(r) for r in conn.execute(
        "SELECT * FROM drive_nodes WHERE site_key=? AND drive_id=?", (site_key, drive_id))}
    cache = {}
    def relative(item_id, seen=None):
        if item_id in cache:
            return cache[item_id]
        seen = set() if seen is None else seen
        if item_id in seen or item_id not in nodes:
            return None
        seen.add(item_id)
        node = nodes[item_id]
        if not node["parent_id"]:
            result = "" if node["is_folder"] else node["name"]
        else:
            parent = relative(node["parent_id"], seen)
            result = None if parent is None else "/".join(filter(None, [parent, node["name"]]))
        cache[item_id] = result
        return result
    base = library_url.split("/Forms/", 1)[0].rstrip("/")
    if not base:
        return
    base_path = unquote(urlsplit(base).path)
    for row in conn.execute("SELECT item_id FROM files WHERE site_key=? AND drive_id=? AND status='active'",
                            (site_key, drive_id)).fetchall():
        path = relative(row["item_id"])
        if path is not None:
            parent = base_path + "/" + path.rsplit("/", 1)[0] if "/" in path else base_path
            conn.execute("UPDATE files SET parent_path=?,web_url=? WHERE site_key=? AND drive_id=? AND item_id=?",
                         (parent, base + "/" + quote(path, safe="/"), site_key, drive_id, row["item_id"]))
