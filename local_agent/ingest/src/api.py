"""
HTTP-служба модуля изучения.

Через нее агент заводит источники по просьбе пользователя. Учетные данные
остаются внутри этого контейнера: ни агент, ни Local Agent API их не видят и
не хранят — наружу отдается только признак «пароль задан».
"""
import threading

from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel

from . import config, connectors, pipeline
from .connections import ConnectionRegistry, public_view
from .connectors import SourceError
from .manifest import Manifest
from .store import Store

app = FastAPI(title="Ingest Service")

# Тяжелый проход не должен запускаться параллельно сам с собой.
_run_lock = threading.Lock()
_run_state = {"running": False, "last_result": None, "last_log": []}


def registry() -> ConnectionRegistry:
    return ConnectionRegistry(config.CONNECTIONS_PATH)


class DetectRequest(BaseModel):
    raw: str


class AddRequest(BaseModel):
    title: str
    raw: str
    username: str = ""
    password: str = ""
    domain: str = ""
    priority: int = 0
    # Дополнительные поля для отдельных типов: endpoint и region у объектных
    # хранилищ, нестандартный порт и прочее.
    extra: dict = {}


class CredentialsRequest(BaseModel):
    """
    Смена доступа у конкретного источника.

    К разным папкам одного сервера могут быть разные учетные записи, поэтому
    доступ хранится не глобально, а у каждого подключения свой.
    """
    username: str = ""
    password: str = ""
    domain: str = ""


class RunRequest(BaseModel):
    limit: int | None = None


@app.get("/health")
async def health():
    reg = registry()
    conns = reg.list()
    reg.close()
    try:
        chunks = Store().count()
    except Exception:
        chunks = None
    return {
        "status": "ok",
        "connections": len(conns),
        "connections_ok": sum(1 for c in conns if c["status"] == "ok"),
        "chunks_indexed": chunks,
        "running": _run_state["running"],
    }


@app.post("/connections/detect")
async def detect(req: DetectRequest):
    """
    Разбирает адрес, который назвал пользователь, и сообщает, чего не хватает.
    Пользователю не нужно знать протоколы — он говорит, где лежит папка.
    """
    return connectors.detect(req.raw)


@app.get("/connections")
async def list_connections():
    reg = registry()
    items = [public_view(c) for c in reg.list()]
    reg.close()
    return {"connections": items}


@app.post("/connections")
async def add_connection(req: AddRequest):
    """
    Заводит источник и сразу проверяет доступ. Подключение сохраняется даже
    при неудачной проверке — со статусом error и понятным описанием причины,
    чтобы агент мог объяснить пользователю, что именно поправить.
    """
    parsed = connectors.detect(req.raw)
    if not parsed.get("type"):
        raise HTTPException(status_code=400, detail=parsed.get("need", "Не удалось разобрать адрес"))

    cfg = dict(parsed["config"])
    cfg.update({k: v for k, v in (req.extra or {}).items() if v not in (None, "")})
    if req.username:
        cfg["username"] = req.username
    if req.domain:
        cfg["domain"] = req.domain

    if parsed.get("needs_credentials") and not cfg.get("username"):
        hint = parsed.get("credential_hint") or "логин и пароль"
        raise HTTPException(
            status_code=400,
            detail=f"Для этого источника нужны {hint}.",
        )

    reg = registry()
    try:
        conn_id = reg.add(
            title=req.title or parsed.get("human", req.raw),
            type_=parsed["type"],
            config=cfg,
            password=req.password,
            priority=req.priority,
        )
        result = _test_connection(reg, conn_id)
        conn = public_view(reg.get(conn_id))
    finally:
        reg.close()

    return {"connection": conn, "test": result}


@app.post("/connections/{conn_id}/test")
async def test_connection(conn_id: str):
    reg = registry()
    try:
        if reg.get(conn_id) is None:
            raise HTTPException(status_code=404, detail=f"Подключение «{conn_id}» не найдено")
        result = _test_connection(reg, conn_id)
        conn = public_view(reg.get(conn_id))
    finally:
        reg.close()
    return {"connection": conn, "test": result}


def _test_connection(reg: ConnectionRegistry, conn_id: str) -> dict:
    conn = reg.get(conn_id)
    try:
        connector = connectors.build(conn["type"], conn["config"], reg.password_of(conn_id))
        info = connector.test()
    except SourceError as e:
        reg.update_status(conn_id, "error", str(e))
        return {"ok": False, "error": str(e)}
    except Exception as e:
        reg.update_status(conn_id, "error", str(e))
        return {"ok": False, "error": f"Непредвиденная ошибка: {e}"}

    reg.update_status(conn_id, "ok")
    return {"ok": True, "sample": info.get("sample", [])}


@app.post("/connections/{conn_id}/credentials")
async def set_credentials(conn_id: str, req: CredentialsRequest):
    """Сменить доступ к одному источнику и сразу перепроверить его."""
    reg = registry()
    try:
        if reg.get(conn_id) is None:
            raise HTTPException(status_code=404, detail=f"Подключение «{conn_id}» не найдено")
        reg.set_credentials(
            conn_id,
            username=req.username or None,
            password=req.password if req.password else None,
            domain=req.domain or None,
        )
        result = _test_connection(reg, conn_id)
        conn = public_view(reg.get(conn_id))
    finally:
        reg.close()
    return {"connection": conn, "test": result}


@app.get("/connections/types")
async def connection_types():
    """Какие виды источников система умеет подключать."""
    return {"types": connectors.describe_types()}


@app.post("/connections/{conn_id}/enable")
async def enable_connection(conn_id: str, enabled: bool = True):
    reg = registry()
    try:
        if reg.get(conn_id) is None:
            raise HTTPException(status_code=404, detail=f"Подключение «{conn_id}» не найдено")
        reg.set_enabled(conn_id, enabled)
        conn = public_view(reg.get(conn_id))
    finally:
        reg.close()
    return {"connection": conn}


@app.delete("/connections/{conn_id}")
async def remove_connection(conn_id: str):
    reg = registry()
    try:
        removed = reg.remove(conn_id)
    finally:
        reg.close()
    if not removed:
        raise HTTPException(status_code=404, detail=f"Подключение «{conn_id}» не найдено")
    return {"status": "removed", "id": conn_id}


@app.get("/status")
async def status():
    manifest = Manifest(config.MANIFEST_PATH)
    stats = manifest.stats()
    forecast = manifest.forecast(config.DAILY_DOCS)
    runs = [dict(r) for r in manifest.recent_runs(5)]
    manifest.close()
    return {
        "coverage": stats,
        "forecast": forecast,
        "recent_runs": runs,
        "running": _run_state["running"],
        "last_result": _run_state["last_result"],
    }


def _background_run(limit: int | None):
    lines: list[str] = []

    def log(message: str = ""):
        lines.append(message)
        print(message, flush=True)

    try:
        result = pipeline.run(limit=limit, log=log)
        _run_state["last_result"] = result
    except Exception as e:
        _run_state["last_result"] = {"error": str(e)}
        log(f"[ошибка] прогон прерван: {e}")
    finally:
        _run_state["last_log"] = lines[-100:]
        _run_state["running"] = False
        if _run_lock.locked():
            _run_lock.release()


@app.post("/run")
async def start_run(req: RunRequest, background: BackgroundTasks):
    """Запуск дневной порции. Возвращается сразу, ход работы — в /status."""
    if not _run_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Разбор уже идет")
    _run_state["running"] = True
    background.add_task(_background_run, req.limit)
    return {"status": "started", "limit": req.limit or config.DAILY_DOCS}


@app.get("/run/log")
async def run_log():
    return {"running": _run_state["running"], "log": _run_state["last_log"]}
