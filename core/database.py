import sqlite3
import datetime
from contextlib import contextmanager
from pathlib import Path
from werkzeug.security import generate_password_hash
from config.settings import (
    DATABASE_PATH,
    INITIAL_ADMIN_EMAIL,
    INITIAL_ADMIN_NAME,
    INITIAL_ADMIN_PASSWORD,
    SEED_DEMO_DEFAULTS,
)

class Database:
    def __init__(self, db_path: Path = DATABASE_PATH):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def session_scope(self):
        """Context manager seguro que asegura commit, rollback y cierre de conexión."""
        conn = self.get_connection()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self):
        with self.session_scope() as conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                full_name TEXT NOT NULL,
                role TEXT DEFAULT 'operator',
                assigned_site_key TEXT NOT NULL,
                is_active INTEGER DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sites (
                site_key TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                site_id TEXT,
                storage_quota_bytes INTEGER DEFAULT 0,
                storage_observed_at TEXT,
                last_delta_token TEXT,
                status TEXT DEFAULT 'active'
            );

            CREATE TABLE IF NOT EXISTS libraries (
                drive_id TEXT PRIMARY KEY,
                site_key TEXT NOT NULL,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                web_url TEXT,
                status TEXT DEFAULT 'complete'
            );

            CREATE TABLE IF NOT EXISTS files (
                drive_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                site_key TEXT NOT NULL,
                library TEXT NOT NULL,
                category TEXT DEFAULT 'visible',
                name TEXT NOT NULL,
                active_bytes INTEGER DEFAULT 0,
                version_status TEXT DEFAULT 'complete',
                version_count INTEGER DEFAULT 0,
                version_bytes INTEGER DEFAULT 0,
                last_modified TEXT,
                parent_path TEXT,
                web_url TEXT,
                status TEXT DEFAULT 'active',
                PRIMARY KEY (drive_id, item_id)
            );

            CREATE TABLE IF NOT EXISTS file_versions (
                drive_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                version_id TEXT NOT NULL,
                version_order INTEGER,
                size_bytes INTEGER DEFAULT 0,
                last_modified TEXT,
                modified_by TEXT,
                is_current INTEGER DEFAULT 0,
                keep_recommended INTEGER DEFAULT 0,
                delete_candidate INTEGER DEFAULT 0,
                PRIMARY KEY (drive_id, item_id, version_id)
            );

            CREATE TABLE IF NOT EXISTS event_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                site_key TEXT NOT NULL,
                event_type TEXT NOT NULL,
                item_id TEXT,
                file_name TEXT,
                bytes_affected INTEGER DEFAULT 0,
                details TEXT,
                timestamp TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_files_site ON files(site_key, status);
            CREATE INDEX IF NOT EXISTS idx_files_size ON files(site_key, active_bytes DESC);
            CREATE INDEX IF NOT EXISTS idx_events_site ON event_log(site_key, timestamp DESC);
            CREATE TABLE IF NOT EXISTS sync_state (
                site_key TEXT NOT NULL,
                resource_key TEXT NOT NULL,
                delta_link TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                last_success_at TEXT,
                last_attempt_at TEXT,
                error TEXT,
                PRIMARY KEY (site_key, resource_key)
            );
            CREATE TABLE IF NOT EXISTS drive_nodes (
                site_key TEXT NOT NULL,
                drive_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                parent_id TEXT,
                name TEXT NOT NULL,
                is_folder INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (drive_id, item_id)
            );
            CREATE TABLE IF NOT EXISTS sync_requests (
                site_key TEXT PRIMARY KEY,
                requested_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_nodes_parent ON drive_nodes(site_key,drive_id,parent_id);

            CREATE TABLE IF NOT EXISTS pruning_schedules (
                site_key TEXT PRIMARY KEY,
                enabled INTEGER DEFAULT 0,
                mode TEXT DEFAULT 'simulation',
                keep_last_n INTEGER DEFAULT 10,
                days_of_week TEXT DEFAULT '4',
                run_time TEXT DEFAULT '22:00',
                allow_site_admin_edit INTEGER DEFAULT 1,
                min_keep_versions INTEGER DEFAULT 3,
                last_run_at TEXT,
                last_run_slot TEXT,
                last_status TEXT,
                last_message TEXT,
                updated_at TEXT,
                updated_by TEXT
            );

            CREATE TABLE IF NOT EXISTS pruning_job_logs (
                job_id TEXT PRIMARY KEY,
                site_key TEXT NOT NULL,
                site_name TEXT,
                trigger_type TEXT DEFAULT 'manual',
                triggered_by TEXT,
                mode TEXT NOT NULL,
                keep_last_n INTEGER NOT NULL,
                status TEXT NOT NULL,
                total_files_analyzed INTEGER DEFAULT 0,
                total_files_affected INTEGER DEFAULT 0,
                total_versions_pruned INTEGER DEFAULT 0,
                total_bytes_freed INTEGER DEFAULT 0,
                total_gb_freed REAL DEFAULT 0.0,
                duration_seconds REAL DEFAULT 0.0,
                message TEXT,
                started_at TEXT NOT NULL,
                completed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS pruning_item_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                site_key TEXT NOT NULL,
                drive_id TEXT,
                item_id TEXT,
                file_name TEXT NOT NULL,
                parent_path TEXT,
                version_id TEXT NOT NULL,
                size_bytes INTEGER DEFAULT 0,
                mode TEXT NOT NULL,
                action_status TEXT NOT NULL,
                logged_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_pruning_job_logs_site ON pruning_job_logs(site_key, started_at DESC);
            CREATE INDEX IF NOT EXISTS idx_pruning_item_logs_job ON pruning_item_logs(job_id);
            """)

            conn.execute("BEGIN IMMEDIATE")
            columns = {r[1] for r in conn.execute("PRAGMA table_info(files)")}
            if "recycle_stage" not in columns:
                conn.execute("ALTER TABLE files ADD COLUMN recycle_stage TEXT DEFAULT 'unknown'")
            if "version_checked_at" not in columns:
                conn.execute("ALTER TABLE files ADD COLUMN version_checked_at TEXT")

            columns_lib = {r[1] for r in conn.execute("PRAGMA table_info(libraries)")}
            if "deleted_bytes" not in columns_lib:
                conn.execute("ALTER TABLE libraries ADD COLUMN deleted_bytes INTEGER DEFAULT 0")

            columns_sites = {r[1] for r in conn.execute("PRAGMA table_info(sites)")}
            if "slug" not in columns_sites:
                conn.execute("ALTER TABLE sites ADD COLUMN slug TEXT")
            if "primary_drive_id" not in columns_sites:
                conn.execute("ALTER TABLE sites ADD COLUMN primary_drive_id TEXT")
            if "storage_quota_gb" not in columns_sites:
                conn.execute("ALTER TABLE sites ADD COLUMN storage_quota_gb REAL DEFAULT 0")

            if SEED_DEMO_DEFAULTS:
                # Semilla de usuario inicial de ejemplo si no existe
                cur = conn.execute("SELECT id FROM users WHERE email = ?", ("mnavarroi@calidadpucp.pe",))
                if not cur.fetchone():
                    now_str = datetime.datetime.now().isoformat(timespec="seconds")
                    pw_hash = generate_password_hash("admin123")
                    conn.execute("""
                    INSERT INTO users (email, password_hash, full_name, role, assigned_site_key, is_active, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """, (
                        "mnavarroi@calidadpucp.pe",
                        pw_hash,
                        "Administrador Calidad - TI",
                        "admin",
                        "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI",
                        1,
                        now_str
                    ))

                # Semilla de superadministrador institucional PUCP
                cur_sa = conn.execute("SELECT id FROM users WHERE email = ?", ("admin.ic1@calidadpucp.pe",))
                if not cur_sa.fetchone():
                    now_str = datetime.datetime.now().isoformat(timespec="seconds")
                    sa_hash = generate_password_hash("Calidad2026#")
                    conn.execute("""
                    INSERT INTO users (email, password_hash, full_name, role, assigned_site_key, is_active, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """, (
                        "admin.ic1@calidadpucp.pe",
                        sa_hash,
                        "Superadministrador Calidad",
                        "superadmin",
                        "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI",
                        1,
                        now_str
                    ))
            else:
                # Modo multi-empresa limpio: si se definieron INITIAL_ADMIN_* explícitamente en .env y la BD está vacía, crearlo;
                # de lo contrario dejar 0 usuarios para que el dueño complete la pantalla /setup en su primer arranque.
                count_row = conn.execute("SELECT COUNT(*) FROM users").fetchone()
                if (count_row[0] if count_row else 0) == 0 and INITIAL_ADMIN_EMAIL and INITIAL_ADMIN_PASSWORD:
                    now_str = datetime.datetime.now().isoformat(timespec="seconds")
                    init_hash = generate_password_hash(INITIAL_ADMIN_PASSWORD)
                    conn.execute("""
                    INSERT INTO users (email, password_hash, full_name, role, assigned_site_key, is_active, created_at)
                    VALUES (?, ?, ?, 'superadmin', '', 1, ?)
                    """, (
                        INITIAL_ADMIN_EMAIL.lower(),
                        init_hash,
                        INITIAL_ADMIN_NAME or "Superadministrador",
                        now_str
                    ))
            conn.commit()

db = Database()
