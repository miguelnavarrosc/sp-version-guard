import sys
import logging
from modules.scanner.delta_sync import delta_sync_service
from modules.sites.registry import site_registry

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

def sync_marketing():
    marketing_key = "https://calidadpucp.sharepoint.com/sites/MarketingCalidad"
    site = site_registry.get(marketing_key)
    if not site:
        print(f"Error: Sitio {marketing_key} no encontrado en el registro.")
        sys.exit(1)

    print(f"Iniciando sincronización local para: {site.name} ({marketing_key})...")
    
    # 1. Sincronizar cuota de Graph si está disponible
    print("Consultando reporte de almacenamiento oficial...")
    delta_sync_service.sync_site_storage_from_graph(marketing_key)

    # 2. Sincronizar bibliotecas y delta de archivos
    print("Sincronizando bibliotecas y catálogo de archivos vía Graph...")
    res = delta_sync_service.sync_site(marketing_key)
    print("Resultado de la sincronización:", res)

if __name__ == "__main__":
    sync_marketing()
