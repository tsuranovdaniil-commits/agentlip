"""Сетевые папки Windows (SMB2/3) — читаются по протоколу, без монтирования."""
from typing import Iterator

from .base import Connector, FileRef, SourceError


def explain(e: Exception, host: str, share: str = "") -> str:
    """Понятная формулировка вместо технического текста библиотеки."""
    text = str(e)
    low = text.lower()
    if "logon failure" in low or "status_logon_failure" in low:
        return "Сервер отклонил логин или пароль. Проверьте учетные данные."
    if "password_expired" in low or "account_disabled" in low:
        return "Учетная запись заблокирована или у нее истек пароль."
    if "access" in low and "denied" in low:
        return (
            "Учетная запись подключилась, но доступа к этому ресурсу нет. "
            "Нужно, чтобы администратор выдал права на чтение."
        )
    if "bad_network_name" in low or "not found" in low:
        return f"Сервер {host} не знает ресурс «{share}». Проверьте имя папки."
    if "timed out" in low or "timeout" in low:
        return (
            f"Сервер {host} не отвечает. Возможно, он выключен, недоступен "
            "из сети сервера или закрыт межсетевым экраном."
        )
    if ("name or service not known" in low or "getaddrinfo" in low
            or "no address associated" in low):
        return (
            f"Имя сервера «{host}» не удалось найти в сети. "
            "Проверьте написание имени, либо сервер сейчас недоступен."
        )
    if "failed to connect" in low or "connection refused" in low:
        return (
            f"Не удалось соединиться с сервером {host}. Возможно, он выключен "
            "или доступ к нему закрыт межсетевым экраном."
        )
    return f"Ошибка подключения: {text[:200]}"


class SmbConnector(Connector):
    type = "smb"

    def __init__(self, config: dict, password: str = ""):
        super().__init__(config, password)
        self.host = config["host"]
        self.share = config["share"]
        self.subpath = (config.get("path") or "").strip("\\/")
        self.username = config.get("username") or ""
        self.domain = config.get("domain") or ""
        self.port = int(config.get("port") or 445)
        self._registered = False

    # Учетная запись вида DOMAIN\user — smbprotocol ожидает именно такую форму.
    @property
    def _full_user(self) -> str:
        if self.domain and "\\" not in self.username and "@" not in self.username:
            return f"{self.domain}\\{self.username}"
        return self.username

    @property
    def _base(self) -> str:
        base = f"\\\\{self.host}\\{self.share}"
        return f"{base}\\{self.subpath}" if self.subpath else base

    def _connect(self):
        if self._registered:
            return
        import smbclient

        try:
            smbclient.register_session(
                self.host,
                username=self._full_user or None,
                password=self.password or None,
                port=self.port,
            )
        except Exception as e:
            raise SourceError(explain(e, self.host, self.share))
        self._registered = True

    def test(self) -> dict:
        import smbclient

        self._connect()
        try:
            sample = []
            for entry in smbclient.scandir(self._base):
                sample.append(entry.name)
                if len(sample) >= 5:
                    break
        except Exception as e:
            raise SourceError(explain(e, self.host, self.share))
        return {"ok": True, "sample": sample}

    def walk(self) -> Iterator[FileRef]:
        import smbclient

        self._connect()
        for dirpath, _dirs, files in smbclient.walk(self._base):
            for name in files:
                full = f"{dirpath}\\{name}"
                try:
                    st = smbclient.stat(full)
                except Exception:
                    continue
                yield FileRef(
                    uri="smb://" + full.lstrip("\\").replace("\\", "/"),
                    name=name,
                    size=st.st_size,
                    mtime=st.st_mtime,
                    rel_path=full[len(self._base):].lstrip("\\"),
                )

    def read(self, ref: FileRef) -> bytes:
        import smbclient

        self._connect()
        unc = "\\\\" + ref.uri[len("smb://"):].replace("/", "\\")
        with smbclient.open_file(unc, mode="rb") as f:
            return f.read()
