import math
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class FileVersionItem:
    """Representa una versión individual de un archivo en SharePoint."""
    version_id: str
    version_order: int
    size_bytes: int
    last_modified: str
    modified_by: str
    is_current: bool = False

    @property
    def size_mb(self) -> float:
        return round(self.size_bytes / (1024 * 1024), 2)


@dataclass
class FilePruningPlan:
    """Plan de depuración para un archivo específico."""
    drive_id: str
    item_id: str
    file_name: str
    parent_path: str
    total_versions: int
    keep_last_n: int
    versions_to_keep: List[FileVersionItem] = field(default_factory=list)
    versions_to_prune: List[FileVersionItem] = field(default_factory=list)
    bytes_to_free: int = 0

    @property
    def gb_to_free(self) -> float:
        return round(self.bytes_to_free / (1024 ** 3), 4)

    @property
    def has_prunable_versions(self) -> bool:
        return len(self.versions_to_prune) > 0


@dataclass
class PruningProgressUpdate:
    """DTO para emitir actualizaciones de progreso en tiempo real (SSE / Polling)."""
    job_id: str
    site_key: str
    processed_files: int
    total_files: int
    pruned_versions_count: int
    freed_bytes: int
    percentage: float
    status: str  # "running", "completed", "failed"
    current_file_name: str = ""

    @property
    def freed_gb(self) -> float:
        return round(self.freed_bytes / (1024 ** 3), 4)


@dataclass
class PruningJobSummary:
    """Resumen consolidado al finalizar un trabajo de depuración o simulación."""
    job_id: str
    site_key: str
    site_name: str
    keep_last_n: int
    mode: str  # "simulation" (Mock) | "real"
    total_files_analyzed: int
    total_files_affected: int
    total_versions_pruned: int
    total_bytes_freed: int
    total_gb_freed: float
    message: str
    duration_seconds: float = 0.0

    def to_dict(self) -> dict:
        return {
            "job_id": self.job_id,
            "site_key": self.site_key,
            "site_name": self.site_name,
            "keep_last_n": self.keep_last_n,
            "mode": self.mode,
            "total_files_analyzed": self.total_files_analyzed,
            "total_files_affected": self.total_files_affected,
            "total_versions_pruned": self.total_versions_pruned,
            "total_bytes_freed": self.total_bytes_freed,
            "total_gb_freed": self.total_gb_freed,
            "message": self.message,
            "duration_seconds": self.duration_seconds
        }
