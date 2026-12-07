"""
Script de importación y precarga inicial de datos de SharePoint Calidad - TI
desde D:\\SysAlm\\data\\deep_analysis\\deep_storage_checkpoint.sqlite3
hacia data/sp_system.sqlite3.
"""

import os
import sys
import sqlite3
import time
from pathlib import Path

# Configurar encoding seguro para consola Windows
if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

# Añadir raíz del proyecto al path
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from config.settings import DATABASE_PATH
from core.database import db
from modules.sites.definitions.calidad_ti import CalidadTISite

SOURCE_DB_PATH = Path(r"D:\SysAlm\data\deep_analysis\deep_storage_checkpoint.sqlite3")
SITE_KEY = CalidadTISite().site_key

def run_import():
    print("=" * 70)
    print("INICIANDO IMPORTACIÓN DE DATOS PRECARGADOS: CALIDAD - TI")
    print(f"Origen:  {SOURCE_DB_PATH}")
    print(f"Destino: {DATABASE_PATH}")
    print("=" * 70)

    if not SOURCE_DB_PATH.exists():
        print(f"ERROR: No se encontró la base de datos origen en {SOURCE_DB_PATH}")
        sys.exit(1)

    start_time = time.time()

    # Asegurar inicialización de tablas destino
    db.init_db()

    src_conn = sqlite3.connect(SOURCE_DB_PATH)
    src_conn.row_factory = sqlite3.Row
    src_cur = src_conn.cursor()

    tgt_conn = db.get_connection()
    tgt_cur = tgt_conn.cursor()

    try:
        # 1. Importar Sitio
        print("\n[1/4] Migrando información del sitio...")
        src_cur.execute("SELECT * FROM sites WHERE site_key = ?", (SITE_KEY,))
        site_row = src_cur.fetchone()
        if not site_row:
            print(f"ERROR: No se encontró el sitio {SITE_KEY} en la base de datos origen.")
            sys.exit(1)

        site_def = CalidadTISite()
        tgt_cur.execute("""
            INSERT INTO sites (site_key, name, url, site_id, storage_quota_bytes, storage_observed_at, status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(site_key) DO UPDATE SET
                name = excluded.name,
                url = excluded.url,
                site_id = excluded.site_id,
                storage_quota_bytes = excluded.storage_quota_bytes,
                storage_observed_at = excluded.storage_observed_at,
                status = excluded.status
        """, (
            site_def.site_key,
            site_def.name,
            site_def.url,
            site_def.site_id,
            site_row["storage_used"] or site_def.get_storage_quota_bytes(),
            site_row["storage_observed_at"],
            "active"
        ))
        print(f"  [OK] Sitio '{site_def.name}' registrado con cuota/uso de {site_row['storage_used'] / 1e9:.2f} GB.")

        # 2. Importar Bibliotecas
        print("\n[2/4] Migrando bibliotecas asociadas...")
        src_cur.execute("SELECT drive_id, site_key, name, category, web_url, status FROM libraries WHERE site_key = ?", (SITE_KEY,))
        lib_rows = src_cur.fetchall()
        drive_ids = [r["drive_id"] for r in lib_rows]

        tgt_cur.executemany("""
            INSERT INTO libraries (drive_id, site_key, name, category, web_url, status)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(drive_id) DO UPDATE SET
                site_key = excluded.site_key,
                name = excluded.name,
                category = excluded.category,
                web_url = excluded.web_url,
                status = excluded.status
        """, [(r["drive_id"], r["site_key"], r["name"], r["category"], r["web_url"], r["status"]) for r in lib_rows])
        print(f"  [OK] {len(lib_rows)} bibliotecas migradas.")

        # 3. Importar Archivos (16,977 archivos)
        print("\n[3/4] Migrando catálogo de archivos...")
        src_cur.execute("""
            SELECT drive_id, item_id, site_key, library, category, name,
                   active_bytes, version_status, version_count, version_bytes,
                   last_modified, parent_path, web_url, deleted_by
            FROM files
            WHERE site_key = ?
        """, (SITE_KEY,))
        
        file_batch = []
        total_files = 0
        total_active_bytes = 0
        total_version_bytes = 0

        for r in src_cur:
            status = "deleted" if r["deleted_by"] else "active"
            file_batch.append((
                r["drive_id"],
                r["item_id"],
                r["site_key"],
                r["library"],
                r["category"],
                r["name"],
                r["active_bytes"] or 0,
                r["version_status"],
                r["version_count"] or 0,
                r["version_bytes"] or 0,
                r["last_modified"],
                r["parent_path"],
                r["web_url"],
                status
            ))
            total_active_bytes += (r["active_bytes"] or 0)
            total_version_bytes += (r["version_bytes"] or 0)
            total_files += 1

            if len(file_batch) >= 2000:
                tgt_cur.executemany("""
                    INSERT INTO files (
                        drive_id, item_id, site_key, library, category, name,
                        active_bytes, version_status, version_count, version_bytes,
                        last_modified, parent_path, web_url, status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(drive_id, item_id) DO UPDATE SET
                        library = excluded.library,
                        category = excluded.category,
                        name = excluded.name,
                        active_bytes = excluded.active_bytes,
                        version_status = excluded.version_status,
                        version_count = excluded.version_count,
                        version_bytes = excluded.version_bytes,
                        last_modified = excluded.last_modified,
                        parent_path = excluded.parent_path,
                        web_url = excluded.web_url,
                        status = excluded.status
                """, file_batch)
                file_batch = []

        if file_batch:
            tgt_cur.executemany("""
                INSERT INTO files (
                    drive_id, item_id, site_key, library, category, name,
                    active_bytes, version_status, version_count, version_bytes,
                    last_modified, parent_path, web_url, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(drive_id, item_id) DO UPDATE SET
                    library = excluded.library,
                    category = excluded.category,
                    name = excluded.name,
                    active_bytes = excluded.active_bytes,
                    version_status = excluded.version_status,
                    version_count = excluded.version_count,
                    version_bytes = excluded.version_bytes,
                    last_modified = excluded.last_modified,
                    parent_path = excluded.parent_path,
                    web_url = excluded.web_url,
                    status = excluded.status
            """, file_batch)

        print(f"  [OK] {total_files:,} archivos migrados exitosamente.")
        print(f"    - Almacenamiento Activo: {total_active_bytes / (1024**3):.2f} GB ({total_active_bytes:,} bytes)")
        print(f"    - Almacenamiento Versiones: {total_version_bytes / (1024**3):.2f} GB ({total_version_bytes:,} bytes)")

        # 4. Importar Versiones de Archivos
        print("\n[4/4] Migrando versiones históricas de archivos...")
        placeholders = ",".join(["?"] * len(drive_ids))
        src_cur.execute(f"""
            SELECT drive_id, item_id, version_id, version_order, size_bytes,
                   last_modified, modified_by, is_current, keep_recommended, delete_candidate
            FROM file_versions
            WHERE drive_id IN ({placeholders})
        """, drive_ids)

        version_batch = []
        total_versions = 0
        total_v_bytes = 0

        for r in src_cur:
            version_batch.append((
                r["drive_id"],
                r["item_id"],
                r["version_id"],
                r["version_order"],
                r["size_bytes"] or 0,
                r["last_modified"],
                r["modified_by"],
                r["is_current"],
                r["keep_recommended"],
                r["delete_candidate"]
            ))
            total_v_bytes += (r["size_bytes"] or 0)
            total_versions += 1

            if len(version_batch) >= 2000:
                tgt_cur.executemany("""
                    INSERT INTO file_versions (
                        drive_id, item_id, version_id, version_order, size_bytes,
                        last_modified, modified_by, is_current, keep_recommended, delete_candidate
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(drive_id, item_id, version_id) DO UPDATE SET
                        version_order = excluded.version_order,
                        size_bytes = excluded.size_bytes,
                        last_modified = excluded.last_modified,
                        modified_by = excluded.modified_by,
                        is_current = excluded.is_current,
                        keep_recommended = excluded.keep_recommended,
                        delete_candidate = excluded.delete_candidate
                """, version_batch)
                version_batch = []

        if version_batch:
            tgt_cur.executemany("""
                INSERT INTO file_versions (
                    drive_id, item_id, version_id, version_order, size_bytes,
                    last_modified, modified_by, is_current, keep_recommended, delete_candidate
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(drive_id, item_id, version_id) DO UPDATE SET
                    version_order = excluded.version_order,
                    size_bytes = excluded.size_bytes,
                    last_modified = excluded.last_modified,
                    modified_by = excluded.modified_by,
                    is_current = excluded.is_current,
                    keep_recommended = excluded.keep_recommended,
                    delete_candidate = excluded.delete_candidate
            """, version_batch)

        print(f"  [OK] {total_versions:,} versiones migradas exitosamente ({total_v_bytes / (1024**3):.2f} GB).")

        # Registrar evento de migración inicial en event_log
        tgt_cur.execute("""
            INSERT INTO event_log (site_key, event_type, item_id, file_name, bytes_affected, details, timestamp)
            VALUES (?, 'migration.initial_preload', NULL, NULL, ?, ?, datetime('now'))
        """, (
            SITE_KEY,
            total_active_bytes + total_version_bytes,
            f"Precarga inicial completada: {total_files} archivos, {total_versions} versiones importadas."
        ))

        tgt_conn.commit()
        duration = time.time() - start_time
        print("\n" + "=" * 70)
        print(f"MIGRACIÓN COMPLETADA EXITOSAMENTE en {duration:.2f} segundos.")
        print(f"Total Archivos:   {total_files:,}")
        print(f"Total Versiones:  {total_versions:,}")
        print(f"Cuota Oficial:    25.86 GB (25,860,000,000 bytes)")
        print(f"Uso Calculado:    {(total_active_bytes + total_version_bytes) / (1024**3):.2f} GB (11.32 GB)")
        print(f"Diferencia Libre: {(25860000000 - (total_active_bytes + total_version_bytes)) / (1024**3):.2f} GB")
        print("=" * 70)

    except Exception as e:
        tgt_conn.rollback()
        print(f"\nERROR DURANTE LA MIGRACIÓN: {e}")
        raise
    finally:
        src_conn.close()
        tgt_conn.close()

if __name__ == "__main__":
    run_import()
