import logging
from typing import Dict, Any, List, Optional
from core.database import db
from modules.sites.registry import site_registry

logger = logging.getLogger(__name__)

class StorageCalculator:
    """
    Calculador de métricas de almacenamiento institucional para sitios SharePoint.
    Analiza:
      - Almacenamiento Activo (archivos vivos)
      - Almacenamiento de Historial de Versiones
      - Diferencia no clasificada (Papelera de reciclaje etapa 1 y 2, metadatos y overhead)
      - Cuota asignada por M365
    """

    @staticmethod
    def get_site_metrics(site_key: str) -> Dict[str, Any]:
        """Calcula el desglose completo de almacenamiento para un sitio específico."""
        site_def = site_registry.get(site_key)
        
        with db.session_scope() as conn:
            # 1. Obtener datos del sitio en base de datos
            site_row = conn.execute("""
                SELECT site_key, name, url, storage_quota_bytes, storage_observed_at, status
                FROM sites
                WHERE site_key = ?
            """, (site_key,)).fetchone()

            if not site_row:
                # Fallback a la definición en código si no está en BD aún
                quota_bytes = site_def.get_storage_quota_bytes() if site_def else 0
                site_name = site_def.name if site_def else "Sitio Desconocido"
                observed_at = None
            else:
                quota_bytes = int(site_row["storage_quota_bytes"] or 0)
                site_name = site_row["name"]
                observed_at = site_row["storage_observed_at"]

            # 2. Métricas de archivos activos y versiones
            files_agg = conn.execute("""
                SELECT 
                    COUNT(*) as total_files,
                    SUM(CASE WHEN status = 'active' AND category != 'recycle_bin' THEN 1 ELSE 0 END) as active_files,
                    SUM(CASE WHEN status = 'deleted' THEN 1 ELSE 0 END) as deleted_files,
                    COALESCE(SUM(CASE WHEN status = 'active' AND category != 'recycle_bin' THEN active_bytes ELSE 0 END), 0) as total_active_bytes,
                    COALESCE(SUM(CASE WHEN status = 'active' AND category != 'recycle_bin' THEN version_bytes ELSE 0 END), 0) as total_version_bytes,
                    COALESCE(SUM(CASE WHEN status = 'active' AND category != 'recycle_bin' THEN version_count ELSE 0 END), 0) as total_versions_in_files
                FROM files
                WHERE site_key = ?
            """, (site_key,)).fetchone()

            total_files = files_agg["total_files"] or 0
            active_files = files_agg["active_files"] or 0
            deleted_files = files_agg["deleted_files"] or 0
            active_bytes = files_agg["total_active_bytes"] or 0
            version_bytes = files_agg["total_version_bytes"] or 0

            # 3. Total de versiones registradas en tabla file_versions
            versions_agg = conn.execute("""
                SELECT 
                    COUNT(*) as total_version_records,
                    COALESCE(SUM(size_bytes), 0) as total_version_table_bytes,
                    SUM(CASE WHEN delete_candidate = 1 THEN 1 ELSE 0 END) as delete_candidates,
                    COALESCE(SUM(CASE WHEN delete_candidate = 1 THEN size_bytes ELSE 0 END), 0) as recoverable_bytes
                FROM file_versions fv
                JOIN files f ON fv.drive_id = f.drive_id AND fv.item_id = f.item_id
                WHERE f.site_key = ? AND f.status = 'active' AND f.category != 'recycle_bin'
            """, (site_key,)).fetchone()

            total_version_records = versions_agg["total_version_records"] or 0
            recoverable_bytes = versions_agg["recoverable_bytes"] or 0

            # 4. Cálculo de Uso Clasificado y Diferencia No Clasificada
            classified_bytes = active_bytes + version_bytes
            
            # La diferencia no clasificada representa papelera de reciclaje y metadata interna
            unclassified_bytes = max(0, quota_bytes - classified_bytes)

            # Porcentajes respecto a la cuota oficial
            pct_active = round((active_bytes / quota_bytes * 100), 2) if quota_bytes > 0 else 0
            pct_versions = round((version_bytes / quota_bytes * 100), 2) if quota_bytes > 0 else 0
            pct_unclassified = round((unclassified_bytes / quota_bytes * 100), 2) if quota_bytes > 0 else 0
            pct_used = round((classified_bytes / quota_bytes * 100), 2) if quota_bytes > 0 else 0

            # 5. Desglose por bibliotecas
            lib_breakdown = conn.execute("""
                SELECT 
                    l.drive_id,
                    l.name,
                    l.category,
                    COUNT(f.item_id) as files_count,
                    COALESCE(SUM(f.active_bytes), 0) as active_bytes,
                    COALESCE(SUM(f.version_bytes), 0) as version_bytes,
                    COALESCE(SUM(f.active_bytes + f.version_bytes), 0) as total_bytes
                FROM libraries l
                LEFT JOIN files f ON l.drive_id = f.drive_id AND l.site_key = f.site_key AND f.status = 'active' AND f.category != 'recycle_bin'
                WHERE l.site_key = ?
                GROUP BY l.drive_id, l.name, l.category
                ORDER BY total_bytes DESC
            """, (site_key,)).fetchall()

            libraries_summary = []
            for lib in lib_breakdown:
                libraries_summary.append({
                    "drive_id": lib["drive_id"],
                    "name": lib["name"],
                    "category": lib["category"],
                    "files_count": lib["files_count"],
                    "active_bytes": lib["active_bytes"],
                    "version_bytes": lib["version_bytes"],
                    "total_bytes": lib["total_bytes"],
                    "active_gb": round(lib["active_bytes"] / (1024**3), 2),
                    "version_gb": round(lib["version_bytes"] / (1024**3), 2),
                    "total_gb": round(lib["total_bytes"] / (1024**3), 2)
                })

            # 6. Top 5 archivos más pesados
            top_files = conn.execute("""
                SELECT item_id, drive_id, library, name, active_bytes, version_bytes, 
                       (active_bytes + version_bytes) as total_file_bytes,
                       version_count, web_url
                FROM files
                WHERE site_key = ? AND status = 'active' AND category != 'recycle_bin'
                ORDER BY total_file_bytes DESC
                LIMIT 5
            """, (site_key,)).fetchall()

            top_files_summary = [dict(tf) for tf in top_files]

            return {
                "site_key": site_key,
                "site_name": site_name,
                "observed_at": observed_at,
                "quota": {
                    "bytes": quota_bytes,
                    "gb": round(quota_bytes / (1024**3), 2),
                    "gb_standard": round(quota_bytes / 1e9, 2)
                },
                "breakdown": {
                    "active_bytes": active_bytes,
                    "active_gb": round(active_bytes / (1024**3), 2),
                    "active_pct": pct_active,
                    "version_bytes": version_bytes,
                    "version_gb": round(version_bytes / (1024**3), 2),
                    "version_pct": pct_versions,
                    "classified_bytes": classified_bytes,
                    "classified_gb": round(classified_bytes / (1024**3), 2),
                    "classified_pct": pct_used,
                    "unclassified_bytes": unclassified_bytes,
                    "unclassified_gb": round(unclassified_bytes / (1024**3), 2),
                    "unclassified_pct": pct_unclassified
                },
                "counts": {
                    "total_files": total_files,
                    "active_files": active_files,
                    "deleted_files": deleted_files,
                    "total_versions": total_version_records,
                    "recoverable_bytes": recoverable_bytes,
                    "recoverable_gb": round(recoverable_bytes / (1024**3), 2)
                },
                "libraries": libraries_summary,
                "top_files": top_files_summary
            }

storage_calculator = StorageCalculator()
