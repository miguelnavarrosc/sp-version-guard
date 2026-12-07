import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "config"
DATA_DIR = BASE_DIR / "data"


def _load_dotenv(env_path: Path) -> None:
    """Carga variables desde .env sin sobreescribir variables ya definidas en el entorno."""
    if not env_path.exists():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, val)
    except Exception:
        pass


_load_dotenv(BASE_DIR / ".env")

DATABASE_PATH = Path(os.environ.get("SP_SYSTEM_DATABASE_PATH", str(DATA_DIR / "sp_system.sqlite3")))

# Asegurar que el directorio de datos exista
DATA_DIR.mkdir(parents=True, exist_ok=True)

SECRET_KEY = os.environ.get("SP_SYSTEM_SECRET_KEY") or secrets.token_hex(32)
GRAPH_CONFIG_FILE = CONFIG_DIR / "graph_credentials.json"

# Configuración de Servidor
PORT = int(os.environ.get("PORT", 5000))
HOST = os.environ.get("HOST", "127.0.0.1")
DEBUG = os.environ.get("DEBUG", "False").lower() in ("1", "true")

# Rutas de sincronización Delta periódica (sondeo reactivo cada 10 segundos)
DELTA_SYNC_INTERVAL_SECONDS = int(os.environ.get("DELTA_SYNC_INTERVAL", 10))

# Parametrización multi-empresa: si es false, inicia con la base de datos vacía sin datos semilla
SEED_DEMO_DEFAULTS = os.environ.get("SEED_DEMO_DEFAULTS", "false").lower() in ("1", "true", "yes")
INITIAL_ADMIN_EMAIL = os.environ.get("INITIAL_ADMIN_EMAIL", "").strip()
INITIAL_ADMIN_PASSWORD = os.environ.get("INITIAL_ADMIN_PASSWORD", "").strip()
INITIAL_ADMIN_NAME = os.environ.get("INITIAL_ADMIN_NAME", "Superadministrador").strip()
