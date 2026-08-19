"""Конфигурация модуля ингеста. Всё через переменные окружения."""
import os


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _paths(name: str, default: str = "") -> list[str]:
    raw = os.environ.get(name, "") or default
    return [p.strip() for p in raw.replace(";", ",").split(",") if p.strip()]


# --- Источники -------------------------------------------------------------
# Каталоги монтируются в контейнер только на чтение.
SOURCES = _paths("INGEST_SOURCES", "/sources")

# Глобы, документы под которыми разбираются в первую очередь.
PRIORITY_GLOBS = _paths("INGEST_PRIORITY_GLOBS")

# Расширения, которые модуль вообще рассматривает.
SUPPORTED_EXTENSIONS = {".txt", ".md", ".docx", ".xlsx", ".pdf", ".csv", ".json"}

MAX_FILE_BYTES = _int("INGEST_MAX_FILE_BYTES", 64 * 1024 * 1024)

# --- Дневная порция --------------------------------------------------------
# Полный обход корпуса рассчитан на месяцы и годы: модуль берет ограниченную
# порцию за запуск и возвращается к остатку в следующий раз. Манифест хранит
# состояние между запусками, поэтому работа продолжается, а не начинается заново.
DAILY_DOCS = _int("INGEST_DAILY_DOCS", 100)

# Страховочный потолок по токенам на запуск. 0 — без ограничения.
RUN_TOKEN_BUDGET = _int("INGEST_RUN_TOKEN_BUDGET", 0)

# --- Хранилище -------------------------------------------------------------
MANIFEST_PATH = os.environ.get("INGEST_MANIFEST_PATH", "/data/manifest.sqlite")
# Реестр подключенных источников — их заводит агент, а не администратор.
CONNECTIONS_PATH = os.environ.get("INGEST_CONNECTIONS_PATH", "/data/connections.sqlite")
QDRANT_URL = os.environ.get("QDRANT_URL", "http://local_qdrant:6333")
COLLECTION = os.environ.get("INGEST_COLLECTION", "docs_chunks")

# --- Векторизация ----------------------------------------------------------
BRIDGE_BASE_URL = os.environ.get(
    "BRIDGE_BASE_URL", "https://bridge-back.admlr.lipetsk.ru/api/v1"
)
BRIDGE_API_KEY = os.environ.get("BRIDGE_API_KEY", "")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "cifra48/embedding")
VECTOR_SIZE = _int("VECTOR_SIZE", 1024)
EMBED_BATCH = _int("INGEST_EMBED_BATCH", 32)

# WAF платформы "Мост" отдает 403 на запросы без браузерного User-Agent.
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

# --- Чанкинг ---------------------------------------------------------------
CHUNK_CHARS = _int("INGEST_CHUNK_CHARS", 1200)
CHUNK_OVERLAP = _int("INGEST_CHUNK_OVERLAP", 200)

# --- Принадлежность --------------------------------------------------------
MINISTRY_ID = os.environ.get("MINISTRY_ID", "unknown")

# Идентификатор поставщика данных. Ингест — не единственный путь наполнения
# базы: агент пишет туда же через save_knowledge, возможны и другие каналы.
# Поле позволяет отличать происхождение записи и переиндексировать выборочно.
PRODUCER = "ingest"
