"""Read-only SharePoint REST recycle bin (both stages), using app-only certificate auth."""
import json
import os
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit, urljoin
import msal
import requests
from config.settings import GRAPH_CONFIG_FILE
from core.exceptions import GraphAPIError


class SharePointClient:
    def __init__(self):
        self._app = None
        self._lock = threading.Lock()

    @staticmethod
    def configured():
        return bool(os.environ.get("SP_SYSTEM_SP_CERTIFICATE_KEY_PATH") and
                    os.environ.get("SP_SYSTEM_SP_CERTIFICATE_THUMBPRINT"))

    def _token(self, origin):
        if not self.configured():
            raise GraphAPIError("Papelera completa requiere certificado de aplicación SharePoint", 401)
        with self._lock:
            if self._app is None:
                with open(GRAPH_CONFIG_FILE, encoding="utf-8") as stream:
                    creds = json.load(stream)
                credential = {
                    "private_key": Path(os.environ["SP_SYSTEM_SP_CERTIFICATE_KEY_PATH"]).read_text(encoding="utf-8"),
                    "thumbprint": os.environ["SP_SYSTEM_SP_CERTIFICATE_THUMBPRINT"]
                }
                if os.environ.get("SP_SYSTEM_SP_CERTIFICATE_PASSPHRASE"):
                    credential["passphrase"] = os.environ["SP_SYSTEM_SP_CERTIFICATE_PASSPHRASE"]
                self._app = msal.ConfidentialClientApplication(
                    creds["client_id"], authority=f"https://login.microsoftonline.com/{creds['tenant_id']}",
                    client_credential=credential)
            result = self._app.acquire_token_for_client(scopes=[origin + "/.default"])
            if "access_token" not in result:
                raise GraphAPIError("No se pudo autenticar la aplicación con SharePoint REST", 401)
            return result["access_token"]

    def recycle_bin(self, site_url):
        parsed = urlsplit(site_url)
        if parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".sharepoint.com"):
            raise GraphAPIError("URL de SharePoint no permitida")
        origin = f"https://{parsed.netloc}"
        endpoint = site_url.rstrip("/") + "/_api/site/RecycleBin"
        url = endpoint + "?$select=Id,LeafName,DirName,Size,ItemState,DeletedDate&$top=5000"
        seen, items = set(), {}
        while url:
            candidate = urlsplit(url)
            if candidate.scheme != "https" or candidate.netloc != parsed.netloc or candidate.path != urlsplit(endpoint).path or url in seen:
                raise GraphAPIError("Paginación SharePoint no permitida")
            seen.add(url)
            for attempt in range(3):
                try:
                    response = requests.get(url, headers={"Authorization": "Bearer " + self._token(origin),
                        "Accept": "application/json;odata=nometadata"}, timeout=35, allow_redirects=False)
                except requests.RequestException as exc:
                    if attempt == 2:
                        raise GraphAPIError("Error de red consultando SharePoint") from exc
                    time.sleep(2 ** attempt)
                    continue
                if response.status_code == 200:
                    break
                if (response.status_code == 429 or response.status_code >= 500) and attempt < 2:
                    time.sleep(min(60, int(response.headers.get("Retry-After", 2 ** attempt))))
                    continue
                raise GraphAPIError(f"SharePoint REST HTTP {response.status_code}; verifique certificado y permisos del sitio",
                                    response.status_code)
            payload = response.json()
            body = payload.get("d", payload)
            values = body.get("results", body.get("value"))
            if not isinstance(values, list):
                raise GraphAPIError("Papelera REST incompleta")
            for item in values:
                if not item.get("Id") or "Size" not in item or not item.get("LeafName"):
                    raise GraphAPIError("Elemento REST incompleto")
                stage = {1: "first_stage", 2: "second_stage", "1": "first_stage", "2": "second_stage"}.get(item.get("ItemState"), "unknown")
                items[item["Id"]] = dict(id=item["Id"], name=item["LeafName"], size=int(item["Size"]),
                    deletedDateTime=item.get("DeletedDate", ""), deletedFromLocation=item.get("DirName", ""), stage=stage)
            next_link = body.get("__next") or payload.get("@odata.nextLink") or payload.get("odata.nextLink")
            url = urljoin(url, next_link) if next_link else None
        return list(items.values())


sharepoint_client = SharePointClient()
