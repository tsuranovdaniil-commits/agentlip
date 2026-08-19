"""
WebDAV — так отдают файлы корпоративные порталы, Nextcloud, SharePoint.

Реализовано на httpx, отдельная библиотека не нужна: достаточно запроса
PROPFIND и разбора XML-ответа.
"""
import xml.etree.ElementTree as ET
from typing import Iterator
from urllib.parse import unquote, urljoin, urlparse

import httpx

from .base import Connector, FileRef, SourceError

_NS = {"d": "DAV:"}


def _explain(status: int, url: str) -> str:
    if status == 401:
        return "Сервер отклонил логин или пароль. Проверьте учетные данные."
    if status == 403:
        return "Учетная запись подключилась, но прав на чтение этой папки нет."
    if status == 404:
        return f"По адресу {url} ничего нет. Проверьте ссылку."
    if status == 405:
        return "Сервер не поддерживает WebDAV по этому адресу."
    return f"Сервер ответил кодом {status}."


class WebdavConnector(Connector):
    type = "webdav"

    def __init__(self, config: dict, password: str = ""):
        super().__init__(config, password)
        self.url = (config.get("url") or "").rstrip("/") + "/"
        self.username = config.get("username") or ""

    def _client(self) -> httpx.Client:
        auth = (self.username, self.password) if self.username else None
        return httpx.Client(auth=auth, timeout=60.0, follow_redirects=True)

    def _propfind(self, url: str, depth: str = "1") -> list[dict]:
        body = (
            '<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop>'
            "<d:displayname/><d:getcontentlength/><d:getlastmodified/>"
            "<d:resourcetype/></d:prop></d:propfind>"
        )
        try:
            with self._client() as client:
                resp = client.request(
                    "PROPFIND", url,
                    headers={"Depth": depth, "Content-Type": "application/xml"},
                    content=body,
                )
        except Exception as e:
            raise SourceError(f"Не удалось связаться с {url}: {e}")

        if resp.status_code not in (207, 200):
            raise SourceError(_explain(resp.status_code, url))

        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError:
            raise SourceError("Сервер вернул ответ, который не удалось разобрать.")

        items = []
        for response in root.findall("d:response", _NS):
            href = response.findtext("d:href", default="", namespaces=_NS)
            if not href:
                continue
            propstat = response.find("d:propstat/d:prop", _NS)
            if propstat is None:
                continue
            is_dir = propstat.find("d:resourcetype/d:collection", _NS) is not None
            length = propstat.findtext("d:getcontentlength", default="0", namespaces=_NS)
            modified = propstat.findtext("d:getlastmodified", default="", namespaces=_NS)
            items.append({
                "href": urljoin(url, href),
                "name": unquote(href.rstrip("/").rsplit("/", 1)[-1]),
                "is_dir": is_dir,
                "size": int(length or 0),
                "mtime": _parse_http_date(modified),
            })
        return items

    def test(self) -> dict:
        items = self._propfind(self.url)
        sample = [i["name"] for i in items if i["href"].rstrip("/") != self.url.rstrip("/")]
        return {"ok": True, "sample": sample[:5]}

    def walk(self) -> Iterator[FileRef]:
        stack = [self.url]
        visited = set()
        while stack:
            current = stack.pop()
            if current in visited:
                continue
            visited.add(current)
            try:
                items = self._propfind(current)
            except SourceError:
                continue
            for item in items:
                if item["href"].rstrip("/") == current.rstrip("/"):
                    continue
                if item["is_dir"]:
                    stack.append(item["href"].rstrip("/") + "/")
                    continue
                yield FileRef(
                    uri=item["href"],
                    name=item["name"],
                    size=item["size"],
                    mtime=item["mtime"],
                    rel_path=unquote(urlparse(item["href"]).path),
                )

    def read(self, ref: FileRef) -> bytes:
        with self._client() as client:
            resp = client.get(ref.uri)
        if resp.status_code != 200:
            raise SourceError(_explain(resp.status_code, ref.uri))
        return resp.content


def _parse_http_date(value: str) -> float:
    if not value:
        return 0.0
    from email.utils import parsedate_to_datetime

    try:
        return parsedate_to_datetime(value).timestamp()
    except (TypeError, ValueError):
        return 0.0
