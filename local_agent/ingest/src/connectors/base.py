"""Общие типы коннекторов к источникам документов."""
from dataclasses import dataclass
from typing import Iterator


@dataclass
class FileRef:
    uri: str        # глобально уникальный идентификатор документа
    name: str
    size: int
    mtime: float
    rel_path: str


class SourceError(Exception):
    """Источник недоступен, учетные данные неверны или ресурс не найден."""


class NeedsMount(SourceError):
    """
    Источник нельзя прочитать из пространства пользователя — требуется
    монтирование администратором (NFS и подобные).
    """


class Connector:
    """
    Интерфейс источника.

    Реализации читают данные напрямую по протоколу, без монтирования в ядре:
    монтирование потребовало бы привилегий контейнера и перезапуска при каждом
    новом источнике, то есть участия администратора.
    """

    type = "base"

    def __init__(self, config: dict, password: str = ""):
        self.config = config
        self.password = password

    def test(self) -> dict:
        raise NotImplementedError

    def walk(self) -> Iterator[FileRef]:
        raise NotImplementedError

    def read(self, ref: FileRef) -> bytes:
        raise NotImplementedError

    def close(self):
        pass
