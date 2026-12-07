from modules.sites.base_site import BaseSiteModule


class MarketingSite(BaseSiteModule):
    """Definición modular del sitio oficial SharePoint Marketing Calidad."""

    @property
    def site_key(self) -> str:
        return "https://calidadpucp.sharepoint.com/sites/MarketingCalidad"

    @property
    def name(self) -> str:
        return "Marketing Calidad"

    @property
    def url(self) -> str:
        return "https://calidadpucp.sharepoint.com/sites/MarketingCalidad"

    @property
    def site_id(self) -> str:
        return "calidadpucp.sharepoint.com,a546cc12-2f7c-4737-a31f-54e2ada29490,57b8d9a5-4cd0-4253-8208-4a0a9639443f"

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
