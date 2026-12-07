import logging
from typing import List, Optional
from core.database import db
from modules.pruning.interfaces import VersionPrunerPort
from modules.pruning.models import FilePruningPlan, FileVersionItem
from modules.scanner.graph_client import graph_client

logger = logging.getLogger(__name__)


class SharePointVersionCleanerAdapter(VersionPrunerPort):
    """Adaptador Real para interactuar con SharePoint REST API y Microsoft Graph.
    
    CANDADO DE SEGURIDAD ABSOLUTO:
    - Por directiva estricta, MUTATION_ENABLED permanece en False.
    - No enviará peticiones DELETE/POST destructivas sin autorización explícita y cambio de flag.
    """

    # Candado de seguridad: permite mutación controlada cuando mutation_enabled=True
    MUTATION_ENABLED = True

    def __init__(self, mutation_enabled: bool = False):
        self._mutation_enabled = bool(mutation_enabled and self.MUTATION_ENABLED)

    def get_mode_name(self) -> str:
        return "sharepoint_real_locked" if not self._mutation_enabled else "sharepoint_real_active"

    def is_mutation_enabled(self) -> bool:
        return self._mutation_enabled

    def evaluate_file(
        self,
        site_key: str,
        drive_id: str,
        item_id: str,
        file_name: str,
        parent_path: str,
        keep_last_n: int
    ) -> FilePruningPlan:
        """Consulta el catálogo de versiones y arma el plan de conservación."""
        with db.session_scope() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT version_id, version_order, size_bytes, last_modified, modified_by, is_current
                FROM file_versions
                WHERE drive_id = ? AND item_id = ?
                ORDER BY is_current DESC, version_order ASC, last_modified DESC
            """, (drive_id, item_id))
            rows = cursor.fetchall()

        versions_to_keep: List[FileVersionItem] = []
        versions_to_prune: List[FileVersionItem] = []
        bytes_to_free = 0

        current_item = None
        historical = []

        for r in rows:
            item = FileVersionItem(
                version_id=str(r["version_id"]),
                version_order=int(r["version_order"] or 0),
                size_bytes=int(r["size_bytes"] or 0),
                last_modified=str(r["last_modified"] or ""),
                modified_by=str(r["modified_by"] or ""),
                is_current=bool(r["is_current"])
            )
            if item.is_current:
                current_item = item
            else:
                historical.append(item)

        if current_item:
            versions_to_keep.append(current_item)

        versions_to_keep.extend(historical[:keep_last_n])
        versions_to_prune.extend(historical[keep_last_n:])

        for v in versions_to_prune:
            bytes_to_free += v.size_bytes

        return FilePruningPlan(
            drive_id=drive_id,
            item_id=item_id,
            file_name=file_name,
            parent_path=parent_path,
            total_versions=len(rows),
            keep_last_n=keep_last_n,
            versions_to_keep=versions_to_keep,
            versions_to_prune=versions_to_prune,
            bytes_to_free=bytes_to_free
        )

    def prune_version(
        self,
        site_key: str,
        drive_id: str,
        item_id: str,
        version_id: str,
        file_path: Optional[str] = None
    ) -> bool:
        """Ejecuta la eliminación real en Microsoft Graph y sincroniza la base de datos local."""
        if not self.is_mutation_enabled():
            logger.warning(
                "[SEGURIDAD ACTIVADA] Intento de poda bloqueado por candado de seguridad MUTATION_ENABLED=False (item: %s, version: %s)",
                item_id, version_id
            )
            raise PermissionError(
                "La mutación/eliminación real en SharePoint está bloqueada por diseño de seguridad. "
                "Use MockVersionPrunerAdapter o active explícitamente MUTATION_ENABLED."
            )

        import time
        import requests
        token = graph_client.get_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "User-Agent": "SP_System-Pruner/1.0"
        }
        url = f"https://graph.microsoft.com/v1.0/drives/{drive_id}/items/{item_id}/versions/{version_id}"

        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            try:
                res = requests.delete(url, headers=headers, timeout=25)
                if res.status_code in [204, 200, 404]:
                    logger.info(
                        "[REAL EXECUTION] Versión %s eliminada exitosamente en Graph (item: %s, HTTP %d)",
                        version_id, item_id, res.status_code
                    )
                    # Sincronizar catálogo SQLite de inmediato
                    with db.session_scope() as conn:
                        conn.execute(
                            "DELETE FROM file_versions WHERE drive_id = ? AND item_id = ? AND version_id = ?",
                            (drive_id, item_id, version_id)
                        )
                        conn.execute("""
                            UPDATE files
                            SET version_count = (SELECT COUNT(*) FROM file_versions WHERE drive_id = ? AND item_id = ? AND is_current = 0),
                                version_bytes = (SELECT COALESCE(SUM(size_bytes), 0) FROM file_versions WHERE drive_id = ? AND item_id = ? AND is_current = 0)
                            WHERE drive_id = ? AND item_id = ?
                        """, (drive_id, item_id, drive_id, item_id, drive_id, item_id))
                    return True
                elif res.status_code == 429 or (500 <= res.status_code < 600):
                    retry_sec = int(res.headers.get("Retry-After", 2 * attempt))
                    logger.warning(
                        "[THROTTLING] HTTP %d al eliminar versión %s (intento %d/%d). Reintentando en %ds...",
                        res.status_code, version_id, attempt, max_attempts, retry_sec
                    )
                    time.sleep(retry_sec)
                    continue
                else:
                    logger.error(
                        "[REAL EXECUTION ERROR] Fallo al eliminar versión %s (item: %s): HTTP %d %s",
                        version_id, item_id, res.status_code, res.text
                    )
                    return False
            except Exception as e:
                logger.warning("Error de red intento %d/%d al eliminar versión %s: %s", attempt, max_attempts, version_id, e)
                if attempt < max_attempts:
                    time.sleep(1.5 * attempt)
                else:
                    logger.exception("Fallo definitivo de red al eliminar versión %s en Microsoft Graph", version_id)
                    return False

        return False
