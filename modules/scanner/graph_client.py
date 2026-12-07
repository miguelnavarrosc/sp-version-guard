import json
import logging
import time
import threading
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any, Dict, Optional
import msal
import requests

from config.settings import GRAPH_CONFIG_FILE
from core.crypto import decrypt_value
from core.exceptions import GraphAPIError, PermissionDeniedError

logger = logging.getLogger(__name__)

GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
DEFAULT_SCOPES = ["https://graph.microsoft.com/.default"]

class GraphClient:
    """
    Cliente seguro de sólo lectura (GET) para Microsoft Graph API.
    Utiliza MSAL con flujo Client Credentials y autenticación por aplicación.
    """

    def __init__(self, config_path: Path = GRAPH_CONFIG_FILE):
        self.config_path = Path(config_path)
        self._app: Optional[msal.ConfidentialClientApplication] = None
        self._session = requests.Session()
        self._token_lock = threading.Lock()

        # Bloqueo adicional de seguridad a nivel de sesión HTTP interna
        def _blocked_mutation(*args, **kwargs):
            raise PermissionDeniedError("OPERACIÓN BLOQUEADA: SP_System opera exclusivamente en modo lectura institucional.")
        self._session.post = _blocked_mutation
        self._session.delete = _blocked_mutation
        self._session.put = _blocked_mutation
        self._session.patch = _blocked_mutation

        # Lazy initialization: importing the application must not contact Microsoft.

    def _load_credentials(self) -> None:
        if not self.config_path.exists():
            raise FileNotFoundError(f"Archivo de credenciales Graph no encontrado en: {self.config_path}")

        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                creds = json.load(f)
            
            self.tenant_id = decrypt_value(creds["tenant_id"])
            self.client_id = decrypt_value(creds["client_id"])
            self._client_secret = decrypt_value(creds["client_secret"])
            self.authority = f"https://login.microsoftonline.com/{self.tenant_id}"

            self._app = msal.ConfidentialClientApplication(
                client_id=self.client_id,
                authority=self.authority,
                client_credential=self._client_secret
            )
            logger.info("MSAL ConfidentialClientApplication inicializado con éxito (tenant: %s)", self.tenant_id)
        except Exception as e:
            logger.exception("Error inicializando MSAL Client: %s", e)
            raise GraphAPIError(f"Error cargando credenciales de Microsoft Graph: {e}")

    def reload_credentials(self) -> None:
        """Fuerza la recarga de credenciales desde config/graph_credentials.json en el siguiente uso."""
        with self._token_lock:
            self._app = None

    def get_token(self) -> str:
        with self._token_lock:
            return self._get_token_unlocked()

    def _get_token_unlocked(self) -> str:
        """Obtiene un token de acceso válido (usando caché de MSAL o solicitando uno nuevo)."""
        if not self._app:
            self._load_credentials()

        # Intentar obtener token desde la caché interna de MSAL
        accounts = self._app.get_accounts()
        result = self._app.acquire_token_silent(scopes=DEFAULT_SCOPES, account=accounts[0] if accounts else None)

        if not result or "access_token" not in result:
            logger.debug("Solicitando nuevo token de acceso a Microsoft Identity...")
            result = self._app.acquire_token_for_client(scopes=DEFAULT_SCOPES)

        if "access_token" in result:
            return result["access_token"]

        error_msg = result.get("error_description", result.get("error", "Error desconocido adquiriendo token"))
        logger.error("Fallo al adquirir token Graph: %s", error_msg)
        raise GraphAPIError(f"No se pudo adquirir token para Microsoft Graph: {error_msg}")

    def _get_headers(self) -> Dict[str, str]:
        token = self.get_token()
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "User-Agent": "SP_System-SyncWorker/1.0"
        }

    def get(self, url: str, params: Optional[Dict[str, Any]] = None, max_retries: int = 3) -> Dict[str, Any]:
        """
        Ejecuta una petición GET contra Microsoft Graph API con reintentos para 429 (Throttling).
        Garantía institucional: Sólo operaciones de lectura (GET) están permitidas.
        """
        if not url.startswith("http"):
            full_url = f"{GRAPH_BASE_URL}/{url.lstrip('/')}"
        else:
            full_url = url

        parsed = urlsplit(full_url)
        if parsed.scheme != "https" or parsed.netloc.lower() != "graph.microsoft.com":
            raise GraphAPIError("Enlace Graph no permitido")

        for attempt in range(1, max_retries + 1):
            try:
                headers = self._get_headers()
                response = self._session.get(full_url, headers=headers, params=params, timeout=35, allow_redirects=False)

                if response.status_code == 200:
                    return response.json()

                if response.status_code == 429 or response.status_code >= 500:
                    retry_after = min(60, int(response.headers.get("Retry-After", 2 ** attempt)))
                    logger.warning("Microsoft Graph rate limit (429). Reintento en %s s (intento %s/%s)",
                                   retry_after, attempt, max_retries)
                    if attempt < max_retries:
                        time.sleep(retry_after)
                        continue

                # Si es un error de recurso no encontrado u otro código
                if response.status_code in (404, 410):
                    logger.warning("Recurso no encontrado en Graph (%s): %s", response.status_code, full_url)
                    raise GraphAPIError(f"Graph HTTP {response.status_code}", status_code=response.status_code)

                try:
                    error_data = response.json() if response.content else {}
                except ValueError:
                    error_data = {}
                err_message = error_data.get("error", {}).get("message", f"HTTP {response.status_code}: {response.text}")
                logger.error("Error en Graph GET %s: %s", full_url, err_message)
                raise GraphAPIError(f"Graph API GET error ({response.status_code}): {err_message}", status_code=response.status_code)

            except requests.RequestException as e:
                logger.warning("Excepción de red en intento %s/%s: %s", attempt, max_retries, e)
                if attempt == max_retries:
                    raise GraphAPIError(f"Error de conexión con Microsoft Graph: {e}")
                time.sleep(attempt * 2)

        raise GraphAPIError(f"Fallo al completar la petición Graph a {full_url} tras {max_retries} intentos.")

    def get_delta(self, drive_id: str, delta_token_or_link: Optional[str] = None) -> Dict[str, Any]:
        """
        Consulta el endpoint Delta de una biblioteca específica de OneDrive / SharePoint.
        Soporta reanudar desde un deltaLink completo o un token.
        """
        if delta_token_or_link and delta_token_or_link.startswith("http"):
            # Usar directamente el deltaLink recibido en el ciclo anterior
            return self.get(delta_token_or_link)

        url = f"drives/{drive_id}/root/delta"
        params = {}
        if delta_token_or_link:
            params["token"] = delta_token_or_link

        return self.get(url, params=params if params else None)

    def get_drive_item(self, drive_id: str, item_id: str) -> Dict[str, Any]:
        """Obtiene los metadatos de un elemento específico dentro de un drive."""
        return self.get(f"drives/{drive_id}/items/{item_id}")

    def get_item_versions(self, drive_id: str, item_id: str) -> list[Dict[str, Any]]:
        """Obtiene el historial de versiones de un archivo."""
        url = f"drives/{drive_id}/items/{item_id}/versions"
        return self.get_collection(url)

    def get_collection(self, url: str) -> list[Dict[str, Any]]:
        """Read every page; a partial/error response is never an empty collection."""
        items, seen = {}, set()
        while url:
            if url in seen:
                raise GraphAPIError("Paginación Graph cíclica")
            seen.add(url)
            page = self.get(url)
            if not isinstance(page, dict) or not isinstance(page.get("value"), list):
                raise GraphAPIError("Respuesta Graph incompleta: falta value")
            for item in page["value"]:
                if not isinstance(item, dict) or not item.get("id"):
                    raise GraphAPIError("Elemento Graph sin identificador")
                items[item["id"]] = item
            url = page.get("@odata.nextLink")
            if url is not None and (not isinstance(url, str) or not url):
                raise GraphAPIError("Enlace de paginación inválido")
        return list(items.values())

    def get_site(self, site_id: str) -> Dict[str, Any]:
        """Obtiene la información de un sitio por su ID."""
        return self.get(f"sites/{site_id}")

    def get_drives(self, site_id: str) -> list[Dict[str, Any]]:
        """Lista todas las bibliotecas de documentos (drives) del sitio."""
        return self.get_collection(f"sites/{site_id}/drives")

    def get_sharepoint_site_usage(self, target_site_guid: Optional[str] = None, period: str = "D7") -> Optional[Dict[str, Any]]:
        """
        Consulta en vivo la API oficial de Informes de Microsoft Graph:
        GET /reports/getSharePointSiteUsageDetail(period='D7')
        Descarga y procesa el reporte de almacenamiento dinámico del Centro de Administración.
        """
        import csv
        import io
        token = self.get_token()
        url = f"{GRAPH_BASE_URL}/reports/getSharePointSiteUsageDetail(period='{period}')"
        headers = {
            "Authorization": f"Bearer {token}",
            "User-Agent": "SP_System/1.0"
        }
        res = self._session.get(url, headers=headers, allow_redirects=True, timeout=45)
        if res.status_code != 200:
            logger.warning("Fallo al consultar reporte Graph SiteUsageDetail: %s", res.status_code)
            return None

        f = io.StringIO(res.text)
        reader = csv.DictReader(f)
        all_sites = {}

        for row in reader:
            s_id = (row.get("Site Id") or "").lower()
            if not s_id:
                continue
            used_bytes = int(row.get("Storage Used (Byte)") or 0)
            file_count = int(row.get("File Count") or 0)
            allocated_bytes = int(row.get("Storage Allocated (Byte)") or 0)
            info = {
                "site_id": s_id,
                "storage_used_bytes": used_bytes,
                "storage_used_gb": round(used_bytes / (1024 ** 3), 2),
                "file_count": file_count,
                "storage_allocated_bytes": allocated_bytes,
                "report_refresh_date": row.get("Report Refresh Date"),
                "last_activity_date": row.get("Last Activity Date"),
                "owner_display_name": row.get("Owner Display Name"),
                "owner_principal_name": row.get("Owner Principal Name")
            }
            all_sites[s_id] = info
            if target_site_guid and target_site_guid.lower() in s_id:
                return info

        if target_site_guid:
            return None
        return all_sites

    def post(self, *args, **kwargs):
        """Bloqueo explícito de seguridad en modo solo lectura."""
        raise PermissionDeniedError("OPERACIÓN BLOQUEADA: SP_System opera exclusivamente en modo lectura institucional.")

    def delete(self, *args, **kwargs):
        """Bloqueo explícito de seguridad en modo solo lectura."""
        raise PermissionDeniedError("OPERACIÓN BLOQUEADA: SP_System opera exclusivamente en modo lectura institucional.")

    def patch(self, *args, **kwargs):
        """Bloqueo explícito de seguridad en modo solo lectura."""
        raise PermissionDeniedError("OPERACIÓN BLOQUEADA: SP_System opera exclusivamente en modo lectura institucional.")

    def put(self, *args, **kwargs):
        """Bloqueo explícito de seguridad en modo solo lectura."""
        raise PermissionDeniedError("OPERACIÓN BLOQUEADA: SP_System opera exclusivamente en modo lectura institucional.")

graph_client = GraphClient()
