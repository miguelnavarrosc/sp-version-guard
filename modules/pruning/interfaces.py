from abc import ABC, abstractmethod
from typing import List, Optional
from modules.pruning.models import FilePruningPlan, FileVersionItem


class VersionPrunerPort(ABC):
    """Puerto Hexagonal para operaciones de poda y depuración de versiones.
    
    Desacopla la lógica de negocio de los detalles de infraestructura
    (ya sea simulación en memoria/mock o ejecución en Microsoft Graph / SharePoint REST).
    """

    @abstractmethod
    def get_mode_name(self) -> str:
        """Devuelve el nombre descriptivo del modo del adaptador (ej: 'mock_simulation', 'sharepoint_real')."""
        pass

    @abstractmethod
    def is_mutation_enabled(self) -> bool:
        """Indica si el adaptador tiene permisos y autorización activa para mutar o eliminar versiones."""
        pass

    @abstractmethod
    def evaluate_file(
        self,
        site_key: str,
        drive_id: str,
        item_id: str,
        file_name: str,
        parent_path: str,
        keep_last_n: int
    ) -> FilePruningPlan:
        """Evalúa un archivo con versiones y calcula el plan de conservación y poda."""
        pass

    @abstractmethod
    def prune_version(
        self,
        site_key: str,
        drive_id: str,
        item_id: str,
        version_id: str,
        file_path: Optional[str] = None
    ) -> bool:
        """Ejecuta la eliminación de una versión específica.
        
        En el adaptador Mock, registra la simulación y retorna True sin mutar.
        En el adaptador Real, emite la petición DELETE a la API correspondiente.
        """
        pass
