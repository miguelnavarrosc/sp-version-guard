import logging
from typing import List, Optional
from core.database import db
from modules.pruning.interfaces import VersionPrunerPort
from modules.pruning.models import FilePruningPlan, FileVersionItem

logger = logging.getLogger(__name__)


class MockVersionPrunerAdapter(VersionPrunerPort):
    """Adaptador de Prueba / Simulación (Mock) para Poda de Versiones.
    
    Garantía de Seguridad:
    - NUNCA emite peticiones destructivas (DELETE) a Microsoft Graph ni SharePoint REST.
    - NUNCA altera o elimina registros de la base de datos real en modo simulación.
    - Calcula exactamente cuántas versiones se podarían conservando la versión actual
      y las últimas N versiones anteriores cronológicas.
    """

    def get_mode_name(self) -> str:
        return "mock_simulation"

    def is_mutation_enabled(self) -> bool:
        return False

    def evaluate_file(
        self,
        site_key: str,
        drive_id: str,
        item_id: str,
        file_name: str,
        parent_path: str,
        keep_last_n: int
    ) -> FilePruningPlan:
        """Evalúa las versiones históricas registradas en la base de datos local para este archivo."""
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

        # Separar versión actual y versiones históricas
        current_version_item = None
        historical_versions = []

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
                current_version_item = item
            else:
                historical_versions.append(item)

        # Regla de Oro: La versión actual siempre se conserva
        if current_version_item:
            versions_to_keep.append(current_version_item)

        # Conservar las últimas keep_last_n versiones anteriores cronológicas
        # (historical_versions ya viene ordenado por version_order ASC o last_modified DESC)
        kept_history = historical_versions[:keep_last_n]
        pruned_history = historical_versions[keep_last_n:]

        versions_to_keep.extend(kept_history)
        versions_to_prune.extend(pruned_history)

        for v in versions_to_prune:
            bytes_to_free += v.size_bytes

        total_versions = len(rows)

        return FilePruningPlan(
            drive_id=drive_id,
            item_id=item_id,
            file_name=file_name,
            parent_path=parent_path,
            total_versions=total_versions,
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
        """Simulación de eliminación: no ejecuta mutaciones externas."""
        logger.debug(
            "[MOCK SIMULACIÓN] Simulando poda de versión %s para item %s (site: %s)",
            version_id, item_id, site_key
        )
        return True
