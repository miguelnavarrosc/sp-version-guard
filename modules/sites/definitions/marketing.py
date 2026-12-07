from modules.sites.base_site import BaseSiteModule


class MarketingSite(BaseSiteModule):
    """Definición modular del sitio oficial SharePoint Marketing Calidad."""

    @property
    def site_key(self) -> str:
        return "https://tuempresa.sharepoint.com/sites/Marketing"

    @property
    def name(self) -> str:
        return "Marketing Calidad"

    @property
    def url(self) -> str:
        return "https://tuempresa.sharepoint.com/sites/Marketing"

    @property
    def site_id(self) -> str:
        return "tuempresa.sharepoint.com,00000000-0000-0000-0000-000000000003,00000000-0000-0000-0000-000000000004"

    @property
    def storage_quota_gb(self) -> float:
        return 25.0

    @property
    def primary_drive_id(self) -> str:
        return "b!EsxGpXwvN0ejH1TiraKUkKXZuFfQTFNCgghKCpY5RD_TgnVQ4MidRZrSfcPxQRAQ"

    @property
    def slug(self) -> str:
        return "marketing"

    def to_dict(self):
        data = super().to_dict()
        data["slug"] = self.slug
        return data
