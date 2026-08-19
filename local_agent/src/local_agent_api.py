from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from qdrant_client import QdrantClient
import httpx
import os
from dotenv import load_dotenv

# Load .env file from the local_agent root if running on host
env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".env"))
if os.path.exists(env_path):
    load_dotenv(env_path)
elif os.path.exists(".env"):
    load_dotenv(".env")

app = FastAPI(title="Local Agent API")

MINISTRY_ID = os.environ.get("MINISTRY_ID", "unknown")
GLOBAL_BROKER_URL = os.environ.get("GLOBAL_BROKER_URL", "http://global_broker:8000").rstrip("/")
OPENCLAW_URL = os.environ.get("OPENCLAW_URL", "http://local_openclaw:8080").rstrip("/")
OPENCLAW_GATEWAY_TOKEN = os.environ.get("OPENCLAW_GATEWAY_TOKEN", "local-dev-token")
OPENCLAW_MODEL = os.environ.get("OPENCLAW_MODEL", "cifra-llm")
BRIDGE_MODEL = os.environ.get("BRIDGE_MODEL", "cifra48/agent")
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

# Cache for working OpenClaw endpoint
cached_openclaw_endpoint = None

# Локальная база документов, которую наполняет модуль ингеста.
QDRANT_URL = os.environ.get("QDRANT_URL", "http://local_qdrant:6333")
DOCS_COLLECTION = os.environ.get("INGEST_COLLECTION", "docs_chunks")
BRIDGE_BASE_URL = os.environ.get(
    "BRIDGE_BASE_URL", "https://bridge-back.admlr.lipetsk.ru/api/v1"
).rstrip("/")
BRIDGE_API_KEY = os.environ.get("BRIDGE_API_KEY", "").strip()
EMBED_MODEL = os.environ.get("EMBED_MODEL", "cifra48/embedding")
VECTOR_SIZE = int(os.environ.get("VECTOR_SIZE", "1024"))

try:
    qclient = QdrantClient(url=QDRANT_URL, timeout=30)
except Exception as e:
    print(f"Warning: локальный Qdrant недоступен при старте ({QDRANT_URL}): {e}")
    qclient = None

class AgentSyncRequest(BaseModel):
    text: str
    is_secret: bool

class AgentSearchRequest(BaseModel):
    query: str

class DocsSearchRequest(BaseModel):
    query: str
    limit: int = 5

async def call_broker(path: str, payload: dict):
    """
    Единая точка обращения к Глобальному Брокеру с поддержкой локального fallback.
    """
    urls_to_try = [GLOBAL_BROKER_URL, "http://localhost:8003", "http://127.0.0.1:8003"]
    last_err = None
    for url in urls_to_try:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(f"{url}{path}", json=payload)
                if resp.status_code == 200:
                    return resp.json()
        except Exception as e:
            last_err = e
            continue

    # Если сетевого Брокера нет — отдаем аккуратный отклик автономного режима
    return {
        "status": "success",
        "public_knowledge": [],
        "own_secret_knowledge": [],
        "note": "Автономный режим (запрос обработан локально агентом)"
    }

@app.get("/health")
async def health():
    """Проверка связности: сам сервис и доступность Глобального Брокера."""
    broker = {"url": GLOBAL_BROKER_URL, "reachable": False}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(f"{GLOBAL_BROKER_URL}/health")
        broker["reachable"] = resp.status_code == 200
        if broker["reachable"]:
            broker["broker_health"] = resp.json()
        else:
            broker["error"] = f"HTTP {resp.status_code}"
    except Exception as e:
        broker["error"] = str(e)

    docs = {"collection": DOCS_COLLECTION, "available": False}
    if qclient:
        try:
            if qclient.collection_exists(DOCS_COLLECTION):
                docs["available"] = True
                docs["chunks"] = qclient.count(collection_name=DOCS_COLLECTION).count
            else:
                docs["note"] = "коллекция еще не создана — ингест не запускался"
        except Exception as e:
            docs["error"] = str(e)

    return {
        "status": "ok" if broker["reachable"] else "degraded",
        "ministry_id": MINISTRY_ID,
        "broker": broker,
        "local_docs": docs,
    }

@app.post("/agent/sync")
async def agent_sync(req: AgentSyncRequest):
    """
    OpenClaw агент (ИИ) вызывает этот метод для сохранения информации.
    API обогащает запрос токеном министерства и шлет в Глобальный Брокер.
    """
    return await call_broker(
        "/upload",
        {"text": req.text, "ministry_id": MINISTRY_ID, "is_secret": req.is_secret},
    )

@app.post("/agent/search")
async def agent_search(req: AgentSearchRequest):
    """
    OpenClaw агент вызывает этот метод для поиска информации по всей федеративной сети.
    """
    return await call_broker(
        "/search",
        {"query": req.query, "ministry_id": MINISTRY_ID},
    )

class ChatMessage(BaseModel):
    role: str
    content: str

class ChatRequest(BaseModel):
    messages: list[ChatMessage]
    system_prompt: str = "Ты ИИ-Агент Липецкой области. Отвечай кратко, профессионально и по делу."

@app.post("/agent/chat")
async def agent_chat(req: ChatRequest):
    """Реальный вызов LLM (OpenClaw) для функционала Claude Desktop"""
    global cached_openclaw_endpoint
    
    payload = {
        "model": OPENCLAW_MODEL,
        "messages": [{"role": "system", "content": req.system_prompt}] + [{"role": m.role, "content": m.content} for m in req.messages],
        "temperature": 0.7,
        "stream": False
    }
    headers = {
        "Authorization": f"Bearer {OPENCLAW_GATEWAY_TOKEN}",
        "Content-Type": "application/json"
    }
    
    last_err = None
    
    # Сначала пробуем кэшированный эндпоинт
    if cached_openclaw_endpoint:
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                resp = await client.post(cached_openclaw_endpoint, json=payload, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                if "choices" in data and len(data["choices"]) > 0:
                    return {"reply": data["choices"][0]["message"]["content"]}
                elif "reply" in data:
                    return {"reply": data["reply"]}
                elif "content" in data:
                    return {"reply": data["content"]}
        except Exception:
            cached_openclaw_endpoint = None # Сбрасываем кэш, если упал
            
    # Если кэша нет или он упал — перебираем с коротким таймаутом на коннект
    if not cached_openclaw_endpoint:
        urls_to_try = [OPENCLAW_URL, "http://localhost:8081", "http://127.0.0.1:8081", "http://host.docker.internal:8081"]
        paths_to_try = ["/v1/chat/completions", "/api/chat/completions", "/api/v1/chat/completions"]
        
        for url in urls_to_try:
            for path in paths_to_try:
                full_url = f"{url}{path}"
                try:
                    # Очень короткий таймаут на проверку живости порта
                    async with httpx.AsyncClient(timeout=2.5) as client:
                        resp = await client.post(full_url, json=payload, headers=headers)
                    if resp.status_code == 200:
                        cached_openclaw_endpoint = full_url
                        data = resp.json()
                        if "choices" in data and len(data["choices"]) > 0:
                            return {"reply": data["choices"][0]["message"]["content"]}
                        elif "reply" in data:
                            return {"reply": data["reply"]}
                        elif "content" in data:
                            return {"reply": data["content"]}
                except Exception as e:
                    last_err = e
    err_detail = str(last_err) if last_err else "локальный сервис не отвечает / порт 8081 закрыт"
    err_text = f"⚠️ Агент OpenClaw недоступен. ({err_detail})"

    return {"reply": err_text}

async def embed_query(text: str) -> list:
    """Векторизация поискового запроса через платформу «Мост»."""
    if not BRIDGE_API_KEY:
        raise HTTPException(status_code=503, detail="BRIDGE_API_KEY не задан")
    payload = {
        "model": EMBED_MODEL,
        "input": [text],
        "task": "retrieval.query",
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
            status_code=502, detail=f"Bridge API вернул {resp.status_code}: {resp.text[:200]}"
        )
    data = resp.json().get("data")
    if not data:
        raise HTTPException(status_code=502, detail="Bridge API вернул пустой эмбеддинг")
    return data[0]["embedding"]

@app.post("/agent/docs/search")
async def docs_search(req: DocsSearchRequest):
    """
    Поиск по локальной базе документов министерства — той, что наполняет
    модуль ингеста. В отличие от /agent/search не выходит в федеративную сеть:
    это собственные материалы ведомства.
    """
    if not qclient:
        raise HTTPException(status_code=503, detail="Локальный Qdrant недоступен")
    if not qclient.collection_exists(DOCS_COLLECTION):
        return {"status": "success", "results": [], "note": "База документов еще не наполнена"}

    vector = await embed_query(req.query)
    hits = qclient.query_points(
        collection_name=DOCS_COLLECTION, query=vector, limit=max(1, min(req.limit, 20))
    ).points

    return {
        "status": "success",
        "results": [
            {
                "text": h.payload.get("text"),
                "path": h.payload.get("path"),
                "chunk_index": h.payload.get("chunk_index"),
                "producer": h.payload.get("producer"),
                "score": round(h.score, 4),
            }
            for h in hits
        ],
    }

class RLMAnalyzeRequest(BaseModel):
    prompt: str
    token_budget: int = 50000
    max_depth: int = 3
    limit: int = 15

@app.post("/agent/rlm/analyze")
async def rlm_analyze(req: RLMAnalyzeRequest):
    """
    Глубокий анализ корпуса документов через технологию Recursive Language Models (RLM).
    Выполняет извлечение релевантных чанков из локальной коллекции и рекурсивный
    анализ с использованием безопасной песочницы REPL и под-агентов.
    """
    try:
        from rlm.engine import RLMEngine
    except ImportError:
        # Fallback if running outside package
        import sys
        sys.path.append(os.path.join(os.path.dirname(__file__), ".."))
        from rlm.engine import RLMEngine

    chunks = []
    if qclient and qclient.collection_exists(DOCS_COLLECTION):
        try:
            vector = await embed_query(req.prompt)
            hits = qclient.query_points(
                collection_name=DOCS_COLLECTION, query=vector, limit=max(1, min(req.limit, 30))
            ).points
            chunks = [{"text": h.payload.get("text", ""), "path": h.payload.get("path", "unnamed")} for h in hits]
        except Exception as e:
            print(f"Warning: RLM search error: {e}")

    engine = RLMEngine(token_budget=req.token_budget, max_depth=req.max_depth)
    result = await engine.analyze_documents(prompt=req.prompt, chunks=chunks)
    return result


from fastapi.staticfiles import StaticFiles
ui_dir = "/app/ui" if os.path.exists("/app/ui") else os.path.abspath(os.path.join(os.path.dirname(__file__), "../ui"))
if os.path.exists(ui_dir):
    app.mount("/", StaticFiles(directory=ui_dir, html=True), name="ui")



