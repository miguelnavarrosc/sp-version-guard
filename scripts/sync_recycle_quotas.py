import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.database import db
from modules.scanner.graph_client import graph_client
from modules.sites.definitions.marketing import MarketingSite
from modules.sites.definitions.calidad_ti import CalidadTISite

def main():
    m = MarketingSite()
    c = CalidadTISite()
    dm = graph_client.get(f'/drives/{m.primary_drive_id}')
    dc = graph_client.get(f'/drives/{c.primary_drive_id}')
    m_del = int(dm.get('quota', {}).get('deleted', 0))
    c_del = int(dc.get('quota', {}).get('deleted', 0))
    print(f"Marketing quota.deleted: {m_del} bytes ({m_del / (1024**3):.2f} GB)")
    print(f"Calidad TI quota.deleted: {c_del} bytes ({c_del / (1024**2):.2f} MB)")

    with db.session_scope() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(libraries)")}
        if "deleted_bytes" not in cols:
            conn.execute("ALTER TABLE libraries ADD COLUMN deleted_bytes INTEGER DEFAULT 0")
        conn.execute("UPDATE libraries SET deleted_bytes = ? WHERE drive_id = ?", (m_del, m.primary_drive_id))
        conn.execute("UPDATE libraries SET deleted_bytes = ? WHERE drive_id = ?", (c_del, c.primary_drive_id))
        print("Updated rows:", conn.execute("SELECT site_key, name, deleted_bytes FROM libraries").fetchall())

if __name__ == "__main__":
    main()
