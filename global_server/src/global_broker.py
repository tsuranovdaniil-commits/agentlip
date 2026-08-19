from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import hashlib
import httpx
import os
import re
import uuid
from qdrant_client import QdrantClient
from qdrant_client.http.models import Distance, VectorParams, PointStruct

app = FastAPI(title="Global Broker API")

QDRANT_URL = os.environ.get("QDRANT_URL", "http://global_qdrant:6333")

# Платформа "Мост" (Bridge API). Совместима с OpenAI, но эмбеддинги
# аутентифицируются заголовком X-API-Key, а не Bearer.
BRIDGE_BASE_URL = os.environ.get("BRIDGE_BASE_URL", "https://bridge-back.admlr.lipetsk.ru/api/v1")
BRIDGE_API_KEY = os.environ.get("BRIDGE_API_KEY", "")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "cifra48/embedding")
VECTOR_SIZE = int(os.environ.get("VECTOR_SIZE", "1024"))

# WAF платформы "Мост" отдает 403 на запросы без браузерного User-Agent.
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

PUBLIC_COLLECTION = "global_public_knowledge"

try:
    qclient = QdrantClient(url=QDRANT_URL)
except Exception as e:
    print(f"Warning: Could not connect to Qdrant at {QDRANT_URL} during startup. {e}")
    qclient = None

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def ministry_slug(ministry_id: str) -> str:
    """
    Имя коллекции Qdrant должно быть ASCII, а MINISTRY_ID приходит на кириллице
    и с пробелами ("Министерство ЖКХ Липецкой области"). Транслитерируем и
    добавляем хеш исходной строки, чтобы разные министерства не схлопнулись
    в один слаг после нормализации.
    """
    lowered = (ministry_id or "unknown").strip().lower()
    translit = "".join(_TRANSLIT.get(ch, ch) for ch in lowered)
    slug = re.sub(r"[^a-z0-9]+", "_", translit).strip("_")[:48]
    digest = hashlib.sha1(lowered.encode("utf-8")).hexdigest()[:8]
    return f"{slug}_{digest}" if slug else digest


def secret_collection(ministry_id: str) -> str:
    return f"secret_{ministry_slug(ministry_id)}"


async def embed(texts: list[str], task: str) -> list[list[float]]:
    """
    Векторизация через модель cifra48/embedding.
    task: retrieval.passage — для сохраняемых документов,
          retrieval.query   — для поисковых запросов.
    """
    if not BRIDGE_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="BRIDGE_API_KEY не задан — векторизация недоступна.",
        )
    payload = {
        "model": EMBED_MODEL,
        "input": texts,
        "task": task,
        "dimensions": VECTOR_SIZE,
        "normalized": True,
    }
    headers = {
        "X-API-Key": BRIDGE_API_KEY,
        "Content-Type": "application/json",
        "User-Agent": BROWSER_UA,
    }
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(f"{BRIDGE_BASE_URL}/embeddings", json=payload, headers=headers)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Bridge API недоступен: {e}")

    # Эндпоинт эмбеддингов отвечает 201, а не 200 — принимаем любой 2xx.
    if not 200 <= resp.status_code < 300:
        raise HTTPException(
            status_code=502,
            detail=f"Bridge API вернул {resp.status_code}: {resp.text[:200]}",
        )
    data = resp.json().get("data")
    if not data:
        raise HTTPException(status_code=502, detail="Bridge API вернул пустой ответ на эмбеддинг.")
    return [item["embedding"] for item in data]


def ensure_collection(name: str):
    if not qclient:
        return
    if not qclient.collection_exists(name):
        qclient.create_collection(
            collection_name=name,
            vectors_config=VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE),
        )
        return

    # Коллекция могла остаться от прототипа с векторами другой размерности.
    info = qclient.get_collection(name)
    params = info.config.params.vectors
    current_size = getattr(params, "size", None)
    if current_size == VECTOR_SIZE:
        return

    if (info.points_count or 0) > 0:
        raise HTTPException(
            status_code=500,
            detail=(
                f"Коллекция '{name}' создана с размерностью {current_size}, "
                f"а сервис работает с {VECTOR_SIZE}. В ней есть данные — "
                f"требуется ручная миграция."
            ),
        )
    qclient.delete_collection(name)
    qclient.create_collection(
        collection_name=name,
        vectors_config=VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE),
    )


class UploadRequest(BaseModel):
    text: str
    ministry_id: str
    is_secret: bool


class SearchRequest(BaseModel):
    query: str
    ministry_id: str


@app.get("/health")
async def health():
    qdrant_ok = False
    collections: list[str] = []
    if qclient:
        try:
            collections = [c.name for c in qclient.get_collections().collections]
            qdrant_ok = True
        except Exception:
            qdrant_ok = False
    return {
        "status": "ok" if qdrant_ok else "degraded",
        "qdrant": {"url": QDRANT_URL, "connected": qdrant_ok, "collections": collections},
        "embeddings": {
            "model": EMBED_MODEL,
            "dimensions": VECTOR_SIZE,
            "api_key_configured": bool(BRIDGE_API_KEY),
        },
    }


@app.post("/upload")
async def global_upload(req: UploadRequest):
    if not qclient:
        raise HTTPException(status_code=503, detail="Qdrant is not connected")

    # Маршрутизация: публичное — в общую базу, секретное — в изолированную
    # коллекцию министерства.
    collection_name = secret_collection(req.ministry_id) if req.is_secret else PUBLIC_COLLECTION
    ensure_collection(collection_name)

    vector = (await embed([req.text], task="retrieval.passage"))[0]
    point_id = str(uuid.uuid4())

    qclient.upsert(
        collection_name=collection_name,
        points=[
            PointStruct(
                id=point_id,
                vector=vector,
                payload={"text": req.text, "owner": req.ministry_id, "is_secret": req.is_secret},
            )
        ],
    )
    return {"status": "success", "collection": collection_name, "id": point_id}


@app.post("/search")
async def global_search(req: SearchRequest):
    if not qclient:
        raise HTTPException(status_code=503, detail="Qdrant is not connected")

    query_vector = (await embed([req.query], task="retrieval.query"))[0]

    def search_in(collection: str):
        # qdrant-client >= 1.12 убрал .search() в пользу .query_points().
        if not qclient.collection_exists(collection):
            return []
        return qclient.query_points(
            collection_name=collection, query=query_vector, limit=3
        ).points

    # 1. Общая публичная база. 2. Своя изолированная секретная база.
    public_results = search_in(PUBLIC_COLLECTION)
    secret_results = search_in(secret_collection(req.ministry_id))

    def format_result(hits):
        return [
            {"text": h.payload.get("text"), "owner": h.payload.get("owner"), "score": round(h.score, 4)}
            for h in hits
        ]

    return {
        "status": "success",
        "public_knowledge": format_result(public_results),
        "own_secret_knowledge": format_result(secret_results),
    }


@app.post("/systematizer/trigger")
async def trigger_systematizer():
    """
    Запуск фоновой RLM-систематизации и реструктуризации двухслойной памяти
    (PostgreSQL долговременная -> Qdrant оперативная).
    """
    try:
        from rlm.background_systematizer import GlobalBackgroundSystematizer
        sys_runner = GlobalBackgroundSystematizer()
        res = await sys_runner.run_idle_systematization()
        return res
    except Exception as e:
        return {"status": "error", "detail": str(e)}

