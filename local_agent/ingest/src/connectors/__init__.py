"""
Коннекторы к источникам документов и распознавание того, что назвал пользователь.

Пользователь не обязан знать слова «SMB», «WebDAV» или «объектное хранилище».
Он говорит, где лежат документы — адресом, ссылкой или путем, — а система сама
определяет протокол и спрашивает только недостающее.
"""
import re
from urllib.parse import urlparse

from .base import Connector, FileRef, NeedsMount, SourceError
from .database import DatabaseConnector
from .ftp import FtpConnector
from .http import HttpConnector
from .local import LocalConnector
from .onec import OneCConnector
from .s3 import S3Connector
from .sftp import SftpConnector
from .smb import SmbConnector
from .webdav import WebdavConnector

__all__ = [
    "Connector", "FileRef", "NeedsMount", "SourceError",
    "detect", "build", "SUPPORTED_TYPES", "describe_types",
]

TYPE_LOCAL = "local"
TYPE_SMB = "smb"
TYPE_SFTP = "sftp"
TYPE_FTP = "ftp"
TYPE_WEBDAV = "webdav"
TYPE_S3 = "s3"
TYPE_HTTP = "http"
TYPE_ONEC = "onec"
TYPE_DATABASE = "database"

_REGISTRY = {
    TYPE_LOCAL: LocalConnector,
    TYPE_SMB: SmbConnector,
    TYPE_SFTP: SftpConnector,
    TYPE_FTP: FtpConnector,
    TYPE_WEBDAV: WebdavConnector,
    TYPE_S3: S3Connector,
    TYPE_HTTP: HttpConnector,
    TYPE_ONEC: OneCConnector,
    TYPE_DATABASE: DatabaseConnector,
}

SUPPORTED_TYPES = tuple(_REGISTRY)

# Человеческие названия — их агент показывает пользователю вместо аббревиатур.
_HUMAN_TYPE = {
    TYPE_LOCAL: "папка на сервере",
    TYPE_SMB: "сетевая папка Windows",
    TYPE_SFTP: "папка на сервере по защищенному соединению",
    TYPE_FTP: "файловый сервер",
    TYPE_WEBDAV: "корпоративный портал с файлами",
    TYPE_S3: "объектное хранилище",
    TYPE_HTTP: "сайт или раздел портала",
    TYPE_ONEC: "система 1С:Предприятие (OData/REST)",
    TYPE_DATABASE: "ведомственная база данных (SQL)",
}

_UNC = re.compile(r"^\\\\([^\\/]+)\\([^\\/]+)(?:\\(.*))?$")
_WIN_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
_SCP_LIKE = re.compile(r"^([^@\s/]+)@([^:/\s]+):(.*)$")
_NFS_LIKE = re.compile(r"^([A-Za-z0-9._-]+):(/.*)$")


def describe_types() -> dict:
    return dict(_HUMAN_TYPE)


def _need(message: str) -> dict:
    return {"type": None, "need": message}


def _result(type_: str, config: dict, human: str, needs_credentials: bool,
            credential_hint: str = "") -> dict:
    return {
        "type": type_,
        "config": config,
        "needs_credentials": needs_credentials,
        "credential_hint": credential_hint,
        "human": human,
        "type_human": _HUMAN_TYPE[type_],
    }


def detect(raw: str) -> dict:
    """
    Определяет тип источника по строке, которую назвал пользователь,
    и сообщает, каких сведений не хватает для подключения.
    """
    raw = (raw or "").strip().strip('"').strip("'")
    if not raw:
        return _need("Не указан адрес папки.")

    # --- 1С:Предприятие OData ----------------------------------------------
    if raw.startswith(("onec://", "onecs://")) or "odata" in raw.lower() or "1c" in raw.lower():
        return _result(
            TYPE_ONEC,
            {"target": raw},
            f"система 1С:Предприятие ({raw})",
            True,
            "логин и пароль пользователя 1С с правами доступа к OData",
        )

    # --- Ведомственная База Данных ----------------------------------------
    if raw.startswith(("db://", "postgresql://", "postgres://", "mysql://", "mssql://")):
        return _result(
            TYPE_DATABASE,
            {"target": raw},
            f"ведомственная база данных ({raw})",
            True,
            "учетные данные подключения к БД",
        )

    # --- сетевая папка Windows -------------------------------------------
    if raw.startswith("\\\\"):
        m = _UNC.match(raw.replace("/", "\\"))
        if m:
            host, share, sub = m.group(1), m.group(2), (m.group(3) or "").strip("\\")
            return _result(
                TYPE_SMB,
                {"host": host, "share": share, "path": sub},
                f"сетевая папка на сервере {host}, ресурс «{share}»"
                + (f", подпапка «{sub}»" if sub else ""),
                True,
                "логин и пароль учетной записи, под которой вы сами заходите в эту папку",
            )
        return _need(f"Адрес «{raw}» похож на сетевую папку, но разобрать его не удалось. "
                     "Ожидается вид \\\\сервер\\ресурс.")

    # --- буква диска: путь существует только на компьютере пользователя ---
    if _WIN_DRIVE.match(raw):
        return _need(
            f"«{raw}» — это диск, подключенный на вашем компьютере. "
            "Серверу такой путь недоступен. Нужен сетевой адрес папки в виде "
            "\\\\имя-сервера\\имя-ресурса. Его можно посмотреть так: "
            "правой кнопкой по диску в проводнике — «Свойства», "
            "либо навести на диск и посмотреть подпись."
        )

    lowered = raw.lower()

    # --- явные схемы ------------------------------------------------------
    if lowered.startswith("smb://") or lowered.startswith("cifs://"):
        parsed = urlparse(raw)
        parts = parsed.path.lstrip("/").split("/", 1)
        share = parts[0] if parts else ""
        sub = parts[1] if len(parts) > 1 else ""
        if not parsed.hostname or not share:
            return _need("В адресе не хватает имени сервера или имени ресурса.")
        cfg = {"host": parsed.hostname, "share": share, "path": sub}
        if parsed.username:
            cfg["username"] = parsed.username
        return _result(
            TYPE_SMB, cfg,
            f"сетевая папка на сервере {parsed.hostname}, ресурс «{share}»",
            True, "логин и пароль учетной записи с доступом на чтение",
        )

    if lowered.startswith(("sftp://", "ssh://")):
        parsed = urlparse(raw)
        cfg = {"host": parsed.hostname, "path": parsed.path or "/",
               "port": parsed.port or 22}
        if parsed.username:
            cfg["username"] = parsed.username
        return _result(
            TYPE_SFTP, cfg,
            f"папка {cfg['path']} на сервере {parsed.hostname}",
            True, "логин и пароль учетной записи на сервере",
        )

    if lowered.startswith(("ftp://", "ftps://")):
        parsed = urlparse(raw)
        cfg = {"host": parsed.hostname, "path": parsed.path or "/",
               "port": parsed.port or (990 if lowered.startswith("ftps") else 21),
               "secure": lowered.startswith("ftps")}
        if parsed.username:
            cfg["username"] = parsed.username
        return _result(
            TYPE_FTP, cfg,
            f"файловый сервер {parsed.hostname}, папка {cfg['path']}",
            True, "логин и пароль (для открытых серверов подойдет anonymous)",
        )

    if lowered.startswith("s3://"):
        rest = raw[len("s3://"):]
        bucket, _, prefix = rest.partition("/")
        if not bucket:
            return _need("В адресе не указано имя корзины: ожидается s3://имя-корзины/папка.")
        return _result(
            TYPE_S3, {"bucket": bucket, "path": prefix},
            f"объектное хранилище, корзина «{bucket}»"
            + (f", раздел «{prefix}»" if prefix else ""),
            True, "идентификатор ключа доступа и секретный ключ",
        )

    if lowered.startswith(("webdav://", "davs://", "dav://")):
        scheme = "https" if lowered.startswith("davs://") else "http"
        url = re.sub(r"^(webdav|davs|dav)://", f"{scheme}://", raw, flags=re.IGNORECASE)
        parsed = urlparse(url)
        cfg = {"url": url}
        if parsed.username:
            cfg["username"] = parsed.username
        return _result(
            TYPE_WEBDAV, cfg, f"портал {parsed.hostname}", True,
            "логин и пароль от портала",
        )

    if lowered.startswith("nfs://"):
        rest = raw[len("nfs://"):]
        return {
            "type": None,
            "needs_admin": True,
            "need": (
                f"«{raw}» — это сетевой ресурс NFS. Такие ресурсы читаются только "
                "после подключения их администратором к самому серверу. "
                "Попросите администратора подключить его, например в /mnt/"
                f"{rest.split('/')[-1] or 'share'}, и назовите мне этот путь — "
                "дальше я все настрою."
            ),
        }

    # --- обычные ссылки ---------------------------------------------------
    if lowered.startswith(("http://", "https://")):
        parsed = urlparse(raw)
        return {
            **_result(
                TYPE_HTTP, {"url": raw},
                f"страница или раздел на сайте {parsed.hostname}",
                False,
                "логин и пароль, если раздел закрыт",
            ),
            "alternative": {
                "type": TYPE_WEBDAV,
                "hint": (
                    "Если это корпоративное файловое хранилище (Nextcloud, SharePoint "
                    "и подобные), лучше подключить его как портал с файлами — "
                    "укажите адрес с приставкой webdav:// вместо http://."
                ),
            },
        }

    # --- сокращенные формы ------------------------------------------------
    m = _SCP_LIKE.match(raw)
    if m:
        user, host, path = m.group(1), m.group(2), m.group(3) or "/"
        return _result(
            TYPE_SFTP, {"host": host, "path": path, "port": 22, "username": user},
            f"папка {path} на сервере {host}", True,
            "пароль учетной записи на сервере",
        )

    m = _NFS_LIKE.match(raw)
    if m:
        return {
            "type": None,
            "needs_admin": True,
            "need": (
                f"«{raw}» похоже на сетевой ресурс NFS. Такие ресурсы читаются только "
                "после подключения администратором к самому серверу. Попросите его "
                "это сделать и назовите мне получившийся путь вида /mnt/имя."
            ),
        }

    if raw.startswith("/"):
        return _result(
            TYPE_LOCAL, {"path": raw}, f"каталог на сервере: {raw}", False,
        )

    return _need(
        f"Не удалось понять, что за адрес «{raw}». Подойдут: сетевая папка "
        "\\\\сервер\\ресурс, каталог на сервере /mnt/имя, ссылка http:// или "
        "https://, а также адреса sftp://, ftp://, s3:// и webdav://."
    )


def build(type_: str, config: dict, password: str = "") -> Connector:
    cls = _REGISTRY.get(type_)
    if cls is None:
        raise SourceError(f"Неизвестный тип источника: {type_}")
    return cls(config, password)
