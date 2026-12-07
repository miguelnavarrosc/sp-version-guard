from modules.sites.base_site import BaseSiteModule

class CalidadTISite(BaseSiteModule):
    """Definición modular del sitio oficial SharePoint Calidad - TI."""

    @property
    def site_key(self) -> str:
        return "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI"

    @property
    def name(self) -> str:
        return "Calidad - TI"

    @property
    def url(self) -> str:
        return "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI"

    @property
    def site_id(self) -> str:
        return "calidadpucp.sharepoint.com,ba25394b-9791-45c8-9447-378a7efb2e6d,ce4e3863-551b-4d10-969b-7912b1839560"

    @property
    def storage_quota_gb(self) -> float:
        return 20.41

    @property
    def primary_drive_id(self) -> str:
        return "b!SzklupGXyEWURzeKfvsubWM4Ts4bVRBNlpt5ErGDlWDDPqH3FNn7QY4ZSiSEyVVp"

    @property
    def slug(self) -> str:
        return "calidad-ti"

    def to_dict(self):
        data = super().to_dict()
        data["slug"] = self.slug
        return data
