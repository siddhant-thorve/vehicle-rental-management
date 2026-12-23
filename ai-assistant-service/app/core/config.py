import os
from pathlib import Path


SERVICE_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = SERVICE_ROOT.parent


def _path_from_env(name: str, default: str) -> Path:
    value = Path(os.getenv(name, default))
    return value if value.is_absolute() else SERVICE_ROOT / value


CAPGEMINI_BASE_URL = os.getenv(
    "CAPGEMINI_BASE_URL",
    "https://openai.generative.engine.capgemini.com/v1/responses",
)
CAPGEMINI_MODEL_NAME = os.getenv("CAPGEMINI_MODEL_NAME", "openai.gpt-4o")
CAPGEMINI_API_KEY = os.getenv("CAPGEMINI_API_KEY", "")
CAPGEMINI_EMBEDDINGS_URL = os.getenv(
    "CAPGEMINI_EMBEDDINGS_URL",
    "https://openai.generative.engine.capgemini.com/v1/embeddings",
)
CAPGEMINI_EMBEDDING_MODEL = os.getenv(
    "CAPGEMINI_EMBEDDING_MODEL", "amazon.titan-embed-text-v2:0"
)
CAPGEMINI_EMBEDDING_DIMENSION = int(
    os.getenv("CAPGEMINI_EMBEDDING_DIMENSION", "1024")
)
AUTH_JWT_SECRET = os.getenv("AUTH_JWT_SECRET", "")
FASTAPI_HOST = os.getenv("FASTAPI_HOST", "127.0.0.1")
FASTAPI_PORT = int(os.getenv("FASTAPI_PORT", "8006"))
STREAMLIT_PORT = int(os.getenv("STREAMLIT_PORT", "8501"))
AI_SERVICE_URL = os.getenv("AI_SERVICE_URL", "http://127.0.0.1:8006").rstrip("/")
FLEET_SERVICE_URL = os.getenv("FLEET_SERVICE_URL", "http://127.0.0.1:8002").rstrip("/")
BOOKING_SERVICE_URL = os.getenv("BOOKING_SERVICE_URL", "http://127.0.0.1:8003").rstrip("/")
CATALOG_SERVICE_URL = os.getenv(
    "CATALOG_SERVICE_URL", "http://127.0.0.1:8005"
).rstrip("/")
OPERATIONS_SERVICE_URL = os.getenv(
    "OPERATIONS_SERVICE_URL", "http://127.0.0.1:8004"
).rstrip("/")
SQLITE_DB_PATH = _path_from_env(
    "SQLITE_DB_PATH", "app/vector_store/rag_storage.db"
)
DOCUMENTS_DIR = _path_from_env("DOCUMENTS_DIR", "documents")
PROJECT_DOCUMENTS_DIR = _path_from_env(
    "PROJECT_DOCUMENTS_DIR", str(PROJECT_ROOT / "documents")
)
PROJECT_README_PATH = _path_from_env(
    "PROJECT_README_PATH", str(PROJECT_ROOT / "README.md")
)
MAX_UPLOAD_SIZE_BYTES = int(os.getenv("MAX_UPLOAD_SIZE_MB", "10")) * 1024 * 1024
DEFAULT_CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "1000"))
DEFAULT_CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "200"))
DEFAULT_TOP_K = int(os.getenv("TOP_K", "5"))
DEFAULT_SIMILARITY_THRESHOLD = float(os.getenv("SIMILARITY_THRESHOLD", "0.2"))
PROJECT_DOCUMENT_SYNC_INTERVAL_SECONDS = max(
    10, int(os.getenv("PROJECT_DOCUMENT_SYNC_INTERVAL_SECONDS", "60"))
)

