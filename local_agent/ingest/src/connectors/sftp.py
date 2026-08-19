"""Файлы по SSH/SFTP — типовой способ доступа к серверам на Linux."""
import stat as stat_module
from typing import Iterator

from .base import Connector, FileRef, SourceError


def _explain(e: Exception, host: str) -> str:
    low = str(e).lower()
    if "authentication failed" in low or "auth" in low and "fail" in low:
        return "Сервер отклонил логин или пароль. Проверьте учетные данные."
    if "no such file" in low:
        return "Учетные данные подошли, но указанной папки на сервере нет."
    if "permission denied" in low:
        return "Учетная запись подключилась, но прав на чтение этой папки нет."
    if "timed out" in low or "timeout" in low:
        return f"Сервер {host} не отвечает. Возможно, он выключен или закрыт межсетевым экраном."
    if "name or service not known" in low or "getaddrinfo" in low:
        return f"Имя сервера «{host}» не удалось найти в сети. Проверьте написание."
    if "connection refused" in low:
        return f"Сервер {host} отклонил соединение: похоже, доступ по SSH на нем закрыт."
    return f"Ошибка подключения: {str(e)[:200]}"


class SftpConnector(Connector):
    type = "sftp"

    def __init__(self, config: dict, password: str = ""):
        super().__init__(config, password)
        self.host = config["host"]
        self.port = int(config.get("port") or 22)
        self.username = config.get("username") or ""
        self.root = config.get("path") or "."
        self._client = None
        self._sftp = None

    def _connect(self):
        if self._sftp is not None:
            return
        import paramiko

        client = paramiko.SSHClient()
        # Ключ сервера принимаем автоматически: администратора, который заранее
        # внес бы отпечаток, в этой схеме нет.
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(
                hostname=self.host,
                port=self.port,
                username=self.username or None,
                password=self.password or None,
                timeout=20,
                allow_agent=False,
                look_for_keys=False,
            )
            self._sftp = client.open_sftp()
        except Exception as e:
            raise SourceError(_explain(e, self.host))
        self._client = client

    def close(self):
        if self._sftp:
            self._sftp.close()
        if self._client:
            self._client.close()
        self._sftp = self._client = None

    def test(self) -> dict:
        self._connect()
        try:
            names = self._sftp.listdir(self.root)[:5]
        except Exception as e:
            raise SourceError(_explain(e, self.host))
        return {"ok": True, "sample": names}

    def _uri(self, path: str) -> str:
        return f"sftp://{self.host}:{self.port}{path if path.startswith('/') else '/' + path}"

    def walk(self) -> Iterator[FileRef]:
        self._connect()
        stack = [self.root]
        while stack:
            current = stack.pop()
            try:
                entries = self._sftp.listdir_attr(current)
            except Exception:
                continue
            for attr in entries:
                full = f"{current.rstrip('/')}/{attr.filename}"
                if stat_module.S_ISDIR(attr.st_mode or 0):
                    stack.append(full)
                    continue
                yield FileRef(
                    uri=self._uri(full),
                    name=attr.filename,
                    size=attr.st_size or 0,
                    mtime=float(attr.st_mtime or 0),
                    rel_path=full[len(self.root):].lstrip("/"),
                )

    def read(self, ref: FileRef) -> bytes:
        self._connect()
        prefix = f"sftp://{self.host}:{self.port}"
        path = ref.uri[len(prefix):]
        with self._sftp.open(path, "rb") as f:
            return f.read()
