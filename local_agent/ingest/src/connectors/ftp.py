"""FTP и FTPS — старый, но живучий способ обмена файлами в ведомствах."""
import ftplib
import io
from typing import Iterator

from .base import Connector, FileRef, SourceError


def _explain(e: Exception, host: str) -> str:
    low = str(e).lower()
    if "530" in low or "login" in low and "incorrect" in low:
        return "Сервер отклонил логин или пароль. Проверьте учетные данные."
    if "550" in low:
        return "Папка не найдена или нет прав на ее чтение."
    if "timed out" in low or "timeout" in low:
        return f"Сервер {host} не отвечает."
    if "name or service not known" in low or "getaddrinfo" in low:
        return f"Имя сервера «{host}» не удалось найти в сети. Проверьте написание."
    if "connection refused" in low:
        return f"Сервер {host} отклонил соединение: похоже, FTP на нем закрыт."
    return f"Ошибка подключения: {str(e)[:200]}"


class FtpConnector(Connector):
    type = "ftp"

    def __init__(self, config: dict, password: str = ""):
        super().__init__(config, password)
        self.host = config["host"]
        self.port = int(config.get("port") or 21)
        self.username = config.get("username") or "anonymous"
        self.root = config.get("path") or "/"
        self.secure = bool(config.get("secure"))
        self._ftp = None

    def _connect(self):
        if self._ftp is not None:
            return
        try:
            ftp = ftplib.FTP_TLS() if self.secure else ftplib.FTP()
            ftp.connect(self.host, self.port, timeout=25)
            ftp.login(self.username, self.password or "")
            if self.secure:
                ftp.prot_p()
            ftp.encoding = "utf-8"
        except Exception as e:
            raise SourceError(_explain(e, self.host))
        self._ftp = ftp

    def close(self):
        if self._ftp:
            try:
                self._ftp.quit()
            except Exception:
                pass
        self._ftp = None

    def test(self) -> dict:
        self._connect()
        try:
            names = self._ftp.nlst(self.root)[:5]
        except Exception as e:
            raise SourceError(_explain(e, self.host))
        return {"ok": True, "sample": [n.rsplit("/", 1)[-1] for n in names]}

    def _uri(self, path: str) -> str:
        return f"ftp://{self.host}:{self.port}{path if path.startswith('/') else '/' + path}"

    def walk(self) -> Iterator[FileRef]:
        self._connect()
        stack = [self.root]
        while stack:
            current = stack.pop()
            entries = []
            try:
                # MLSD дает тип записи и время в машинном виде; на старых
                # серверах его нет — тогда обходимся списком имен.
                entries = list(self._ftp.mlsd(current))
            except Exception:
                try:
                    for name in self._ftp.nlst(current):
                        entries.append((name.rsplit("/", 1)[-1], {"type": "file"}))
                except Exception:
                    continue

            for name, facts in entries:
                if name in (".", ".."):
                    continue
                full = f"{current.rstrip('/')}/{name}"
                if facts.get("type") == "dir":
                    stack.append(full)
                    continue
                if facts.get("type") not in ("file", None):
                    continue
                size = int(facts.get("size") or 0)
                if not size:
                    try:
                        size = self._ftp.size(full) or 0
                    except Exception:
                        size = 0
                yield FileRef(
                    uri=self._uri(full),
                    name=name,
                    size=size,
                    mtime=_parse_modify(facts.get("modify")),
                    rel_path=full[len(self.root):].lstrip("/"),
                )

    def read(self, ref: FileRef) -> bytes:
        self._connect()
        prefix = f"ftp://{self.host}:{self.port}"
        path = ref.uri[len(prefix):]
        buf = io.BytesIO()
        try:
            self._ftp.retrbinary(f"RETR {path}", buf.write)
        except Exception as e:
            raise SourceError(_explain(e, self.host))
        return buf.getvalue()


def _parse_modify(value) -> float:
    """Время в формате MLSD: YYYYMMDDHHMMSS."""
    if not value:
        return 0.0
    from datetime import datetime, timezone

    try:
        dt = datetime.strptime(str(value)[:14], "%Y%m%d%H%M%S")
        return dt.replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return 0.0
