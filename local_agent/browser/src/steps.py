"""
Исполнитель шагов сценария.

Сценарий — это список описанных шагов, а не произвольный код. Так пользователь
может прочитать сценарий целиком перед запуском и понять, что именно система
сделает в ведомственной информационной системе. Для ИС, ГИС и ФГИС это
принципиально: цена ошибочного действия там высокая, а откатить его чаще всего
нельзя.
"""
import asyncio
import os
import time
from datetime import datetime, timezone

from .session import SHOTS_DIR, session

# Шаги, меняющие данные в чужой системе. Перед ними исполнитель останавливается
# и ждет подтверждения, если сценарий запущен в режиме с подтверждениями.
MUTATING_ACTIONS = {"click", "press", "upload", "submit"}

ACTIONS = (
    "goto", "click", "fill", "select", "press", "wait_for", "wait_ms",
    "wait_for_user", "confirm", "extract", "screenshot", "upload", "submit",
)


class StepError(Exception):
    pass


class PausedForUser(Exception):
    """Исполнение остановлено до действия пользователя."""


class Runner:
    """
    Прогон сценария с журналом, снимками экрана и точками остановки.

    Пользователь наблюдает работу вживую через noVNC, а журнал остается
    после прогона — чтобы можно было разобрать, что именно произошло.
    """

    def __init__(self, require_confirmation: bool = True, take_shots: bool = True):
        self.require_confirmation = require_confirmation
        self.take_shots = take_shots
        self.log: list[dict] = []
        self.extracted: dict = {}
        self.screenshots: list[str] = []
        self.state = "idle"          # idle | running | waiting | done | error
        self.waiting_message = ""
        self.current_index = -1
        self.total = 0
        self._resume = asyncio.Event()
        self._abort = False

    # --- управление извне --------------------------------------------------

    def resume(self, approved: bool = True):
        self._abort = not approved
        self._resume.set()

    def abort(self):
        self._abort = True
        self._resume.set()

    # --- служебное ---------------------------------------------------------

    def _record(self, index: int, step: dict, status: str, detail: str = ""):
        entry = {
            "index": index,
            "action": step.get("action"),
            "description": step.get("description") or "",
            "status": status,
            "detail": detail,
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self.log.append(entry)
        return entry

    async def _shot(self, tag: str) -> str:
        page = await session.page()
        os.makedirs(SHOTS_DIR, exist_ok=True)
        name = f"{int(time.time() * 1000)}_{tag}.png"
        path = os.path.join(SHOTS_DIR, name)
        try:
            await page.screenshot(path=path, full_page=False)
            self.screenshots.append(name)
            return name
        except Exception:
            return ""

    async def _pause(self, message: str):
        self.state = "waiting"
        self.waiting_message = message
        self._resume.clear()
        await self._resume.wait()
        self.waiting_message = ""
        self.state = "running"
        if self._abort:
            raise StepError("Прогон остановлен пользователем")

    # --- шаги --------------------------------------------------------------

    async def _execute(self, step: dict):
        action = step.get("action")
        page = await session.page()
        timeout = int(step.get("timeout", 30)) * 1000

        if action == "goto":
            url = step["url"]
            await page.goto(url, timeout=timeout, wait_until="domcontentloaded")
            return f"открыт {url}"

        if action == "click":
            await page.click(step["selector"], timeout=timeout)
            return f"нажато: {step['selector']}"

        if action == "fill":
            await page.fill(step["selector"], str(step.get("value", "")), timeout=timeout)
            # Значение не пишем в журнал: в поле мог быть введен персональный
            # или служебный реквизит.
            return f"заполнено поле {step['selector']}"

        if action == "select":
            await page.select_option(step["selector"], str(step.get("value", "")), timeout=timeout)
            return f"выбрано значение в {step['selector']}"

        if action == "press":
            await page.press(step.get("selector") or "body", step["key"], timeout=timeout)
            return f"нажата клавиша {step['key']}"

        if action == "wait_for":
            await page.wait_for_selector(step["selector"], timeout=timeout)
            return f"дождались {step['selector']}"

        if action == "wait_ms":
            await asyncio.sleep(int(step.get("ms", 1000)) / 1000)
            return "пауза"

        if action == "upload":
            await page.set_input_files(step["selector"], step["path"], timeout=timeout)
            return f"приложен файл {os.path.basename(step['path'])}"

        if action == "extract":
            name = step.get("name") or "value"
            selector = step["selector"]
            if step.get("all"):
                values = [t.strip() for t in await page.locator(selector).all_inner_texts()]
                self.extracted[name] = values
                return f"извлечено значений: {len(values)}"
            try:
                await page.wait_for_selector(selector, timeout=timeout)
            except Exception:
                self.extracted[name] = None
                return "значение не найдено"
            value = (await page.locator(selector).first.inner_text()).strip()
            self.extracted[name] = value
            return f"извлечено «{name}»"

        if action == "screenshot":
            name = await self._shot(step.get("name") or "step")
            return f"снимок {name}"

        if action == "submit":
            # Отдельное действие именно для отправки: его всегда видно в журнале
            # и по нему срабатывает подтверждение.
            await page.click(step["selector"], timeout=timeout)
            return "форма отправлена"

        if action == "wait_for_user":
            await self._pause(step.get("message") or "Требуется действие пользователя")
            return "пользователь продолжил"

        if action == "confirm":
            await self._pause(step.get("message") or "Подтвердите продолжение")
            return "подтверждено"

        raise StepError(f"неизвестное действие «{action}»")

    # --- прогон ------------------------------------------------------------

    async def run(self, steps: list[dict], profile: str = "default") -> dict:
        self.state = "running"
        self.total = len(steps)
        await session.start(profile)

        try:
            for index, step in enumerate(steps):
                self.current_index = index
                action = step.get("action")

                if action not in ACTIONS:
                    raise StepError(f"шаг {index + 1}: неизвестное действие «{action}»")

                # Останов перед изменением данных в чужой системе.
                if (self.require_confirmation and action in MUTATING_ACTIONS
                        and step.get("confirm", action == "submit")):
                    described = step.get("description") or f"{action} {step.get('selector', '')}"
                    await self._shot(f"before_{index}")
                    await self._pause(f"Шаг {index + 1} из {len(steps)}: {described}. Продолжать?")

                try:
                    detail = await self._execute(step)
                    self._record(index, step, "ok", detail)
                except StepError:
                    raise
                except Exception as e:
                    shot = await self._shot(f"error_{index}")
                    self._record(index, step, "error", f"{type(e).__name__}: {str(e)[:300]}")
                    self.state = "error"
                    return self._result(f"Шаг {index + 1} не выполнен: {e}", shot)

                if self.take_shots and action in ("goto", "submit", "click"):
                    await self._shot(f"after_{index}")

            self.state = "done"
            return self._result()

        except StepError as e:
            self._record(self.current_index, {"action": "-"}, "error", str(e))
            self.state = "error"
            return self._result(str(e))

    def _result(self, error: str = "", shot: str = "") -> dict:
        return {
            "state": self.state,
            "error": error,
            "steps_done": len([e for e in self.log if e["status"] == "ok"]),
            "steps_total": self.total,
            "extracted": self.extracted,
            "screenshots": self.screenshots,
            "error_screenshot": shot,
            "log": self.log,
        }
