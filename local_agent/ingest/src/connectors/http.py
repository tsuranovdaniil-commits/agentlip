"""
Обход страниц по HTTP(S) — внешние источники: порталы, разделы с документами.

Тип документа определяется не только по расширению в ссылке, но и по
Content-Type ответа: порталы сплошь и рядом отдают файлы по адресам без
расширения (например /pdf/2501.12345 или /download?id=17), а парсер текста
выбирается именно по расширению.

Обход ограничен одним доменом и стартовым разделом, чтобы не расползаться
по всему интернету.
"""
import os
import re
from html.parser import HTMLParser
from typing import Iterator
from urllib.parse import urljoin, urlparse

import httpx

from .base import Connector, FileRef, SourceError

_DOC_EXT = re.compile(r"\.(pdf|docx|xlsx|csv|txt|md|json)(\?|$)", re.IGNORECASE)

# Сопоставление типа содержимого расширению, по которому выбирается парсер.
_CONTENT_TYPE_EXT = {
    "application/pdf": ".pdf",
    "application/x-pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "text/csv": ".csv",
    "application/csv": ".csv",
    "text/markdown": ".md",
    "application/json": ".json",
    "text/plain": ".txt",
}


def _ext_from_content_type(content_type: str) -> str:
    base = (content_type or "").split(";")[0].strip().lower()
    return _CONTENT_TYPE_EXT.get(base, "")


class _LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            for name, value in attrs:
                if name == "href" and value:
                    self.links.append(value)


class HttpConnector(Connector):
    type = "http"

    def __init__(self, config: dict, password: str = ""):
        super().__init__(config, password)
        self.url = config["url"]
        self.username = config.get("username") or ""
        self.max_pages = int(config.get("max_pages") or 200)
        self.max_files = int(config.get("max_files") or 2000)
        self.same_host_only = config.get("same_host_only", True)
        self._host = urlparse(self.url).netloc

    def _client(self) -> httpx.Client:
        auth = (self.username, self.password) if self.username else None
        return httpx.Client(
            auth=auth, timeout=60.0, follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (compatible; MinistryIngest/1.0)"},
        )

    def _name_for(self, url: str, content_type: str = "") -> str:
        """Имя файла с расширением: без него не выбрать парсер."""
        path = urlparse(url).path
        base = os.path.basename(path.rstrip("/")) or urlparse(url).netloc or "document"
        if os.path.splitext(base)[1]:
            return base
        ext = _ext_from_content_type(content_type)
        return f"{base}{ext}" if ext else base

    def test(self) -> dict:
        try:
            with self._client() as client:
                resp = client.get(self.url)
        except Exception as e:
            raise SourceError(f"Не удалось открыть {self.url}: {e}")
        if resp.status_code == 401:
            raise SourceError("Раздел требует авторизации. Нужны логин и пароль.")
        if resp.status_code == 403:
            raise SourceError("Сервер отказал в доступе к этому разделу.")
        if resp.status_code >= 400:
            raise SourceError(f"Страница ответила кодом {resp.status_code}.")

        content_type = resp.headers.get("content-type", "")

        # Ссылка может вести прямо на документ, а не на страницу со списком.
        if "html" not in content_type.lower():
            ext = _ext_from_content_type(content_type)
            if ext:
                return {"ok": True, "sample": [self._name_for(self.url, content_type)],
                        "single_document": True}
            raise SourceError(
                f"По этому адресу лежит содержимое типа «{content_type.split(';')[0]}», "
                "которое система пока не разбирает."
            )

        parser = _LinkParser()
        parser.feed(resp.text)
        docs = [l for l in parser.links if _DOC_EXT.search(l)]
        if docs:
            return {"ok": True, "sample": [l.rsplit("/", 1)[-1].split("?")[0] for l in docs[:5]]}
        return {
            "ok": True,
            "sample": [],
            "note": ("На самой странице прямых ссылок на файлы не видно — "
                     "документы будут искаться при обходе вложенных разделов."),
        }

    def _allowed(self, url: str) -> bool:
        if not url.startswith(("http://", "https://")):
            return False
        if self.same_host_only and urlparse(url).netloc != self._host:
            return False
        return True

    def walk(self) -> Iterator[FileRef]:
        seen: set[str] = set()
        files_found = 0
        queue = [self.url]

        with self._client() as client:
            while queue and len(seen) < self.max_pages and files_found < self.max_files:
                current = queue.pop(0)
                if current in seen:
                    continue
                seen.add(current)

                # Ссылки с известным расширением отдаем сразу, не тратя запрос:
                # содержимое будет прочитано на этапе разбора.
                if current is not self.url and _DOC_EXT.search(current):
                    files_found += 1
                    yield FileRef(
                        uri=current, name=self._name_for(current), size=0, mtime=0.0,
                        rel_path=urlparse(current).path,
                    )
                    continue

                try:
                    resp = client.get(current)
                except Exception:
                    continue
                if resp.status_code >= 400:
                    continue

                content_type = resp.headers.get("content-type", "")
                if "html" not in content_type.lower():
                    # Адрес без расширения, но с документом за ним.
                    if _ext_from_content_type(content_type):
                        files_found += 1
                        yield FileRef(
                            uri=current,
                            name=self._name_for(current, content_type),
                            size=len(resp.content),
                            mtime=0.0,
                            rel_path=urlparse(current).path,
                        )
                    continue

                parser = _LinkParser()
                parser.feed(resp.text)
                for href in parser.links:
                    target = urljoin(current, href.split("#")[0])
                    if self._allowed(target) and target not in seen:
                        queue.append(target)

    def read(self, ref: FileRef) -> bytes:
        with self._client() as client:
            resp = client.get(ref.uri)
        if resp.status_code >= 400:
            raise SourceError(f"Файл {ref.uri} вернул код {resp.status_code}.")
        return resp.content
