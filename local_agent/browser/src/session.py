"""
Управление браузером.

Браузер запускается ВИДИМЫМ на виртуальном экране, который транслируется через
noVNC. Это не отладочная возможность, а обязательное условие работы: пользователь
должен видеть, что делает агент в ведомственной системе, и иметь возможность
вмешаться — ввести пароль, пройти двухфакторную проверку, остановить работу.
"""
import asyncio
import os

DATA_DIR = os.environ.get("BROWSER_DATA_DIR", "/data")
PROFILE_DIR = os.path.join(DATA_DIR, "profiles")
SHOTS_DIR = os.path.join(DATA_DIR, "screenshots")


class BrowserSession:
    """
    Один браузер на весь контейнер, с сохраняемым профилем.

    Профиль постоянный: вход в систему, выполненный пользователем один раз,
    переживает перезапуск задачи, и повторно вводить пароль не требуется.
    """

    def __init__(self):
        self._playwright = None
        self._context = None
        self._page = None
        self._lock = asyncio.Lock()
        self.profile = "default"

    @property
    def is_open(self) -> bool:
        return self._context is not None

    async def start(self, profile: str = "default"):
        async with self._lock:
            if self._context is not None and self.profile == profile:
                return self._page
            if self._context is not None:
                await self._close_unlocked()

            from playwright.async_api import async_playwright

            os.makedirs(os.path.join(PROFILE_DIR, profile), exist_ok=True)
            os.makedirs(SHOTS_DIR, exist_ok=True)

            self._playwright = await async_playwright().start()
            self._context = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=os.path.join(PROFILE_DIR, profile),
                headless=False,  # окно должно быть видно пользователю через noVNC
                viewport={"width": 1400, "height": 820},
                locale="ru-RU",
                timezone_id="Europe/Moscow",
                args=["--start-maximized", "--disable-dev-shm-usage"],
            )
            self.profile = profile
            pages = self._context.pages
            self._page = pages[0] if pages else await self._context.new_page()
            return self._page

    async def page(self):
        if self._page is None:
            await self.start(self.profile)
        return self._page

    async def _close_unlocked(self):
        if self._context is not None:
            try:
                await self._context.close()
            except Exception:
                pass
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
        self._context = self._playwright = self._page = None

    async def close(self):
        async with self._lock:
            await self._close_unlocked()

    async def info(self) -> dict:
        if self._page is None:
            return {"open": False, "profile": self.profile}
        try:
            return {
                "open": True,
                "profile": self.profile,
                "url": self._page.url,
                "title": await self._page.title(),
            }
        except Exception as e:
            return {"open": True, "profile": self.profile, "error": str(e)}


session = BrowserSession()
