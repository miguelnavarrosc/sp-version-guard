import logging
import re
from typing import Dict, List, Optional
from modules.sites.base_site import BaseSiteModule
from modules.sites.definitions.calidad_ti import CalidadTISite
from modules.sites.definitions.marketing import MarketingSite
from core.database import db

logger = logging.getLogger(__name__)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", (value or "").lower().strip())
    return re.sub(r"-+", "-", slug).strip("-")


class DynamicSite(BaseSiteModule):
    """Sitio SharePoint registrado dinámicamente desde la base de datos / Panel Admin."""

    def __init__(
        self,
        site_key: str,
        name: str,
        url: str,
        site_id: str,
        storage_quota_gb: float = 25.0,
        primary_drive_id: str = "",
        slug: str = "",
        status: str = "active",
    ):
        self._site_key = site_key.strip().rstrip("/")
        self._name = name.strip()
        self._url = url.strip().rstrip("/")
        self._site_id = (site_id or "").strip()
        self._storage_quota_gb = float(storage_quota_gb or 25.0)
        self._primary_drive_id = (primary_drive_id or "").strip()
        self._slug = _slugify(slug or self._url.split("/")[-1] or self._name)
        self._status = status or "active"

    @property
    def site_key(self) -> str:
        return self._site_key

    @property
    def name(self) -> str:
        return self._name

    @property
    def url(self) -> str:
        return self._url

    @property
    def site_id(self) -> str:
        return self._site_id

    @property
    def storage_quota_gb(self) -> float:
        return self._storage_quota_gb

    @property
    def primary_drive_id(self) -> str:
        return self._primary_drive_id

    @property
    def slug(self) -> str:
        return self._slug

    @property
    def status(self) -> str:
        return self._status

    def to_dict(self):
        data = super().to_dict()
        data["slug"] = self.slug
        data["status"] = self.status
        return data


class SiteRegistry:
    """Registro central y extensible de sitios SharePoint gestionados por SP_System."""

    def __init__(self):
        self._sites: Dict[str, BaseSiteModule] = {}
        from config.settings import SEED_DEMO_DEFAULTS
        if SEED_DEMO_DEFAULTS:
            self.register(CalidadTISite())
            self.register(MarketingSite())
        self.load_from_db()

    def register(self, site: BaseSiteModule) -> None:
        """Registra un nuevo módulo de sitio."""
        key = site.site_key.lower().strip().rstrip("/")
        self._sites[key] = site
        logger.info("Sitio registrado: %s (%s)", site.name, site.site_key)

    def load_from_db(self) -> None:
        """Carga sitios dinámicos registrados en la tabla 'sites' de SQLite."""
        try:
            with db.session_scope() as conn:
                rows = conn.execute("""
                    SELECT site_key, name, url, site_id, storage_quota_bytes,
                           slug, primary_drive_id, storage_quota_gb, status
                    FROM sites
                """).fetchall()
                for r in rows:
                    key = (r["site_key"] or "").lower().strip().rstrip("/")
                    if not key:
                        continue
                    if key in self._sites:
                        # Actualizar estado si viene de DB
                        setattr(self._sites[key], "_db_status", r["status"] or "active")
                        continue
                    quota_gb = float(r["storage_quota_gb"] or 0)
                    if not quota_gb and r["storage_quota_bytes"]:
                        quota_gb = round(int(r["storage_quota_bytes"]) / (1024 ** 3), 2)
                    dyn = DynamicSite(
                        site_key=r["site_key"],
                        name=r["name"],
                        url=r["url"],
                        site_id=r["site_id"] or "",
                        storage_quota_gb=quota_gb or 25.0,
                        primary_drive_id=r["primary_drive_id"] or "",
                        slug=r["slug"] or "",
                        status=r["status"] or "active",
                    )
                    self._sites[key] = dyn
        except Exception as exc:
            logger.warning("No se pudieron cargar sitios dinámicos desde DB: %s", exc)

    def reload_from_db(self) -> None:
        """Recarga sitios dinámicos desde SQLite (útil tras alta/edición en Panel Admin)."""
        self.load_from_db()

    def remove(self, site_key: str) -> None:
        """Elimina un sitio del registro en memoria."""
        if not site_key:
            return
        self._sites.pop(site_key.lower().strip().rstrip("/"), None)

    def get(self, site_key: str) -> Optional[BaseSiteModule]:
        """Obtiene un sitio por su clave canónica (URL)."""
        if not site_key:
            return None
        return self._sites.get(site_key.lower().strip().rstrip("/"))

    def get_by_slug(self, slug: str) -> Optional[BaseSiteModule]:
        """Obtiene un sitio por su slug legible o alias (ej: 'calidad-ti', 'marketing-calidad')."""
        if not slug:
            return None
        slug_clean = slug.lower().strip().replace("_", "-")
        for site in self._sites.values():
            canonical_slug = getattr(site, "slug", "").lower().strip()
            if canonical_slug == slug_clean:
                return site
            # Verificar segmento final de la URL (ej: InstitutoparalaCalidad-TI o MarketingCalidad)
            url_leaf = site.url.rstrip("/").split("/")[-1].lower()
            if url_leaf == slug_clean or url_leaf.replace("-", "") == slug_clean.replace("-", ""):
                return site
            # Variaciones comunes
            if canonical_slug == "marketing" and slug_clean in ["marketing", "marketing-calidad", "marketingcalidad"]:
                return site
            if canonical_slug == "calidad-ti" and slug_clean in ["calidad-ti", "calidadti", "ti", "institutoparalacalidad-ti"]:
                return site
        return None

    def list_sites(self, include_inactive: bool = False) -> List[BaseSiteModule]:
        """Retorna la lista de sitios registrados."""
        sites = list(self._sites.values())
        if include_inactive:
            return sites
        return [
            s for s in sites
            if getattr(s, "status", getattr(s, "_db_status", "active")) == "active"
        ]

    def get_default_site(self) -> Optional[BaseSiteModule]:
        """Retorna el sitio principal por defecto (o el primero registrado)."""
        calidad_key = CalidadTISite().site_key.lower().strip()
        if calidad_key in self._sites:
            return self._sites[calidad_key]
        return next(iter(self._sites.values()), None)

    def sync_to_db(self) -> None:
        """Sincroniza los sitios registrados con la tabla 'sites' en SQLite."""
        with db.session_scope() as conn:
            for site in self._sites.values():
                slug_val = getattr(site, "slug", _slugify(site.url.split("/")[-1]))
                conn.execute("""
                    INSERT INTO sites (site_key, name, url, site_id, storage_quota_bytes, slug, primary_drive_id, storage_quota_gb, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active')
                    ON CONFLICT(site_key) DO UPDATE SET
                        name = excluded.name,
                        url = excluded.url,
                        site_id = CASE WHEN excluded.site_id != '' THEN excluded.site_id ELSE sites.site_id END,
                        slug = COALESCE(sites.slug, excluded.slug),
                        primary_drive_id = CASE WHEN excluded.primary_drive_id != '' THEN excluded.primary_drive_id ELSE sites.primary_drive_id END,
                        storage_quota_gb = CASE WHEN sites.storage_quota_gb IS NULL OR sites.storage_quota_gb = 0 THEN excluded.storage_quota_gb ELSE sites.storage_quota_gb END
                """, (
                    site.site_key,
                    site.name,
                    site.url,
                    site.site_id,
                    site.get_storage_quota_bytes(),
                    slug_val,
                    site.primary_drive_id,
                    site.storage_quota_gb,
                ))
            conn.commit()
            logger.info("Sitios sincronizados en base de datos SQLite.")

site_registry = SiteRegistry()
