from abc import ABC, abstractmethod
from typing import Any

class BaseSiteModule(ABC):
    """Clase base abstracta para la definición modular de sitios de SharePoint."""

    @property
    @abstractmethod
    def site_key(self) -> str:
        """Identificador canónico del sitio (usualmente su URL en minúsculas)."""
        pass

    @property
    @abstractmethod
    def name(self) -> str:
        """Nombre legible del sitio (ej. Calidad - TI)."""
        pass

    @property
    @abstractmethod
    def url(self) -> str:
        """URL web principal del sitio en SharePoint."""
        pass

    @property
    @abstractmethod
    def site_id(self) -> str:
        """Site ID de Microsoft Graph (formato: tenant,site_guid,web_guid)."""
        pass

    @property
    @abstractmethod
    def storage_quota_gb(self) -> float:
        """Cuota oficial asignada en GB (según Centro de Administración M365)."""
        pass

    @property
    def primary_drive_id(self) -> str:
        """Drive ID de la biblioteca principal de documentos."""
        return ""

    def get_storage_quota_bytes(self) -> int:
        """Retorna la cuota en bytes: primero busca el valor dinámico sincronizado desde la API de Microsoft Graph en DB."""
        try:
            from core.database import db
            with db.session_scope() as conn:
                row = conn.execute("SELECT storage_quota_bytes FROM sites WHERE site_key = ?", (self.site_key,)).fetchone()
                if row and row["storage_quota_bytes"]:
                    return int(row["storage_quota_bytes"])
        except Exception:
            pass
        return int(self.storage_quota_gb * (1024 ** 3))

    def to_dict(self) -> dict[str, Any]:
        return {
            "site_key": self.site_key,
            "name": self.name,
            "url": self.url,
            "site_id": self.site_id,
            "storage_quota_gb": self.storage_quota_gb,
            "storage_quota_bytes": self.get_storage_quota_bytes(),
            "primary_drive_id": self.primary_drive_id
        }
