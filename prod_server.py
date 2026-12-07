"""
SP_System - Runner de Producción con Servidor WSGI Waitress.
Inicia el DeltaSyncWorker en segundo plano y sirve la aplicación en modo producción
multihilo en 0.0.0.0 (accesible desde la IP del servidor 192.168.227.108).
"""

import os
import sys
import logging
from pathlib import Path

# Asegurar path base
BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from config.settings import PORT
from modules.scanner.delta_sync import delta_worker
from modules.pruning.scheduler import pruning_scheduler
from run import app

logger = logging.getLogger("SP_System.Production")

if __name__ == "__main__":
    from waitress import serve

    # 1. Iniciar workers asíncronos (DeltaSync + PruningScheduler)
    try:
        delta_worker.start()
        logger.info("DeltaSyncWorker arrancado en segundo plano con éxito.")
    except Exception as e:
        logger.warning("Aviso al iniciar DeltaSyncWorker: %s", e)

    try:
        pruning_scheduler.start()
        logger.info("PruningSchedulerWorker arrancado en segundo plano con éxito.")
    except Exception as e:
        logger.warning("Aviso al iniciar PruningSchedulerWorker: %s", e)

    # 2. Configuración de producción
    prod_host = os.environ.get("HOST", "0.0.0.0")
    prod_port = int(os.environ.get("PORT", PORT or 5000))
    threads = int(os.environ.get("WAITRESS_THREADS", 8))

    # Detección dinámica de IP
    try:
        from scripts.get_local_ip import get_local_ip
        detected_ip = get_local_ip()
    except Exception:
        detected_ip = "127.0.0.1"

    display_ip = os.environ.get("DISPLAY_IP", detected_ip)

    logger.info("=" * 65)
    logger.info("INICIANDO SP_SYSTEM CON WAITRESS WSGI (MULTIHILO)")
    logger.info("Interfaz de enlace: http://%s:%s (Hilos: %d)", prod_host, prod_port, threads)
    logger.info("Acceso desde esta PC:     http://127.0.0.1:%s", prod_port)
    logger.info("Acceso desde otro equipo: http://%s:%s", display_ip, prod_port)
    logger.info("Garantía:          100%% Solo Lectura (GET) en Microsoft Graph")
    logger.info("=" * 65)

    # 3. Servir aplicación con Waitress
    serve(
        app,
        host=prod_host,
        port=prod_port,
        threads=threads,
        channel_timeout=120,
        cleanup_interval=30
    )
