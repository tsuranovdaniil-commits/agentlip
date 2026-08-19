"""
Служба браузерной автоматизации.

Агент управляет браузером через этот интерфейс, а пользователь одновременно
видит происходящее вживую через noVNC и может вмешаться. Пароли по умолчанию
вводит сам пользователь в видимом окне: агент их не получает и не хранит,
что заодно решает вопрос двухфакторной проверки и электронной подписи.
"""
import asyncio
import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .scripts import ScriptStore, apply_params
from .session import DATA_DIR, SHOTS_DIR, session
from .steps import ACTIONS, Runner

app = FastAPI(title="Browser Automation Service")

SCRIPTS_DB = os.path.join(DATA_DIR, "scripts.sqlite")
NOVNC_URL = os.environ.get("NOVNC_PUBLIC_URL", "http://localhost:6080/vnc.html")

# Текущий прогон: одновременно выполняется только один сценарий, потому что
# браузер один и пользователь наблюдает именно за ним.
_current: dict = {"runner": None, "task": None, "script_id": None, "title": ""}


def store() -> ScriptStore:
    return ScriptStore(SCRIPTS_DB)


class OpenRequest(BaseModel):
    url: str = ""
    profile: str = "default"


class RunStepsRequest(BaseModel):
    steps: list[dict]
    profile: str = "default"
    require_confirmation: bool = True


class RunScriptRequest(BaseModel):
    params: dict = {}
    profile: str = "default"
    require_confirmation: bool = True


class SaveScriptRequest(BaseModel):
    title: str
    steps: list[dict]
    system: str = ""
    description: str = ""
    params: list = []
    script_id: str | None = None


class ResumeRequest(BaseModel):
    approved: bool = True


@app.get("/health")
async def health():
    st = store()
    count = len(st.list())
    st.close()
    runner: Runner = _current["runner"]
    return {
        "status": "ok",
        "browser": await session.info(),
        "novnc_url": NOVNC_URL,
        "scripts": count,
        "run": _run_view(runner),
    }


def _run_view(runner: Runner) -> dict:
    if runner is None:
        return {"state": "idle"}
    return {
        "state": runner.state,
        "title": _current["title"],
        "script_id": _current["script_id"],
        "step": runner.current_index + 1,
        "steps_total": runner.total,
        "waiting_message": runner.waiting_message,
        "extracted": runner.extracted,
    }


# --- ручное управление браузером ------------------------------------------

@app.post("/open")
async def open_browser(req: OpenRequest):
    """
    Открывает браузер и, если задан адрес, переходит по нему.
    Дальше пользователь видит окно через noVNC и может работать сам.
    """
    page = await session.start(req.profile)
    if req.url:
        try:
            await page.goto(req.url, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"Не удалось открыть {req.url}: {e}")
    return {"browser": await session.info(), "novnc_url": NOVNC_URL}


@app.post("/close")
async def close_browser():
    await session.close()
    return {"status": "closed"}


@app.get("/page")
async def page_state():
    """Текущее состояние страницы — что видит пользователь."""
    if not session.is_open:
        return {"open": False}
    page = await session.page()
    try:
        text = await page.locator("body").inner_text()
    except Exception:
        text = ""
    return {
        "open": True,
        "url": page.url,
        "title": await page.title(),
        "text_preview": text[:4000],
    }


@app.post("/screenshot")
async def screenshot():
    if not session.is_open:
        raise HTTPException(status_code=409, detail="Браузер не открыт")
    runner = Runner()
    name = await runner._shot("manual")
    return {"screenshot": name, "url": f"/screenshots/{name}"}


@app.get("/screenshots/{name}")
async def get_screenshot(name: str):
    path = os.path.join(SHOTS_DIR, os.path.basename(name))
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Снимок не найден")
    return FileResponse(path, media_type="image/png")


# --- прогон шагов ----------------------------------------------------------

async def _launch(steps: list[dict], profile: str, require_confirmation: bool,
                  title: str, script_id: str = None):
    runner: Runner = _current["runner"]
    if runner is not None and runner.state in ("running", "waiting"):
        raise HTTPException(status_code=409, detail="Уже выполняется другой сценарий")

    unknown = {s.get("action") for s in steps} - set(ACTIONS)
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"Неизвестные действия в сценарии: {', '.join(sorted(map(str, unknown)))}. "
                   f"Допустимые: {', '.join(ACTIONS)}",
        )

    runner = Runner(require_confirmation=require_confirmation)
    _current.update({"runner": runner, "script_id": script_id, "title": title})
    _current["task"] = asyncio.create_task(runner.run(steps, profile))
    return runner


@app.post("/run/steps")
async def run_steps(req: RunStepsRequest):
    """Разовый прогон шагов без сохранения сценария."""
    runner = await _launch(req.steps, req.profile, req.require_confirmation, "разовая задача")
    await asyncio.sleep(0.5)
    return {"started": True, "run": _run_view(runner), "novnc_url": NOVNC_URL}


@app.get("/run")
async def run_state():
    runner: Runner = _current["runner"]
    if runner is None:
        return {"state": "idle"}
    view = _run_view(runner)
    view["log"] = runner.log[-30:]
    view["screenshots"] = runner.screenshots[-5:]
    if runner.state in ("done", "error"):
        task = _current["task"]
        if task is not None and task.done():
            view["result"] = task.result()
    return view


@app.post("/run/resume")
async def resume_run(req: ResumeRequest):
    """
    Продолжить после остановки: пользователь ввел пароль, прошел проверку
    или подтвердил действие, меняющее данные.
    """
    runner: Runner = _current["runner"]
    if runner is None or runner.state != "waiting":
        raise HTTPException(status_code=409, detail="Сейчас никто не ждет подтверждения")
    runner.resume(req.approved)
    await asyncio.sleep(0.3)
    return {"run": _run_view(runner)}


@app.post("/run/abort")
async def abort_run():
    runner: Runner = _current["runner"]
    if runner is None:
        raise HTTPException(status_code=409, detail="Нечего останавливать")
    runner.abort()
    return {"status": "aborting"}


# --- сценарии --------------------------------------------------------------

@app.get("/scripts")
async def list_scripts():
    st = store()
    items = st.list()
    st.close()
    return {"scripts": [
        {k: v for k, v in s.items() if k != "steps"} | {"steps_count": len(s["steps"])}
        for s in items
    ]}


@app.get("/scripts/{script_id}")
async def get_script(script_id: str):
    st = store()
    script = st.get(script_id)
    st.close()
    if script is None:
        raise HTTPException(status_code=404, detail=f"Сценарий «{script_id}» не найден")
    return script


@app.post("/scripts")
async def save_script(req: SaveScriptRequest):
    unknown = {s.get("action") for s in req.steps} - set(ACTIONS)
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"Неизвестные действия: {', '.join(sorted(map(str, unknown)))}. "
                   f"Допустимые: {', '.join(ACTIONS)}",
        )
    st = store()
    script_id = st.save(req.title, req.steps, req.system, req.description,
                        req.params, req.script_id)
    script = st.get(script_id)
    st.close()
    return {"script": script}


@app.delete("/scripts/{script_id}")
async def remove_script(script_id: str):
    st = store()
    removed = st.remove(script_id)
    st.close()
    if not removed:
        raise HTTPException(status_code=404, detail=f"Сценарий «{script_id}» не найден")
    return {"status": "removed", "id": script_id}


@app.post("/scripts/{script_id}/run")
async def run_script(script_id: str, req: RunScriptRequest):
    st = store()
    script = st.get(script_id)
    if script is None:
        st.close()
        raise HTTPException(status_code=404, detail=f"Сценарий «{script_id}» не найден")

    missing = [p for p in script["params"] if p not in req.params]
    if missing:
        st.close()
        raise HTTPException(
            status_code=400,
            detail=f"Не хватает данных для запуска: {', '.join(missing)}",
        )

    steps = apply_params(script["steps"], req.params)
    st.mark_run(script_id, "started")
    st.close()

    runner = await _launch(steps, req.profile, req.require_confirmation,
                           script["title"], script_id)
    await asyncio.sleep(0.5)
    return {"started": True, "run": _run_view(runner), "novnc_url": NOVNC_URL}
