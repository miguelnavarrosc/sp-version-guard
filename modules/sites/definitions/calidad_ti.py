from modules.sites.base_site import BaseSiteModule

class CalidadTISite(BaseSiteModule):
    """Definición modular del sitio oficial SharePoint Corporativo - TI."""

    @property
    def site_key(self) -> str:
        return "https://tuempresa.sharepoint.com/sites/Corporativo-TI"

    @property
    def name(self) -> str:
        return "Corporativo - TI"

    @property
    def url(self) -> str:
        return "https://tuempresa.sharepoint.com/sites/Corporativo-TI"

    @property
    def site_id(self) -> str:
        return "tuempresa.sharepoint.com,00000000-0000-0000-0000-000000000001,00000000-0000-0000-0000-000000000002"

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
