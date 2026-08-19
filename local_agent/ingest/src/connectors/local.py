"""Каталог, доступный контейнеру напрямую (в том числе примонтированный NFS)."""
import os
from typing import Iterator

from .base import Connector, FileRef, SourceError


class LocalConnector(Connector):
    type = "local"

    def __init__(self, config: dict, password: str = ""):
        super().__init__(config, password)
        self.root = config.get("path") or "/sources"

    def test(self) -> dict:
        if not os.path.isdir(self.root):
            raise SourceError(
                f"Каталог {self.root} не виден серверу. Если это сетевой диск, "
                "он должен быть примонтирован администратором."
            )
        if not os.access(self.root, os.R_OK):
            raise SourceError(f"Нет прав на чтение каталога {self.root}.")
        sample = []
        for entry in os.scandir(self.root):
            sample.append(entry.name)
            if len(sample) >= 5:
                break
        return {"ok": True, "sample": sample}

    def walk(self) -> Iterator[FileRef]:
        for dirpath, _dirs, files in os.walk(self.root):
            for name in files:
                full = os.path.join(dirpath, name)
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                yield FileRef(
                    uri=f"file://{full}",
                    name=name,
                    size=st.st_size,
                    mtime=st.st_mtime,
                    rel_path=os.path.relpath(full, self.root),
                )

    def read(self, ref: FileRef) -> bytes:
        with open(ref.uri[len("file://"):], "rb") as f:
            return f.read()
