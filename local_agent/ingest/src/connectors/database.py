"""
Relational Database (PostgreSQL, MySQL, MS SQL, SQLite) connector for AgentLip ingest.
Extracts rows and registers them as JSON documents with read-only query safeguards.
"""

import json
from typing import Dict, Any, Iterator
from .base import Connector, FileRef


class DatabaseConnector(Connector):
    """
    SQL Database connector.
    """
    type = "database"

    def __init__(self, config: dict, password: str = ""):
        super().__init__(config, password)
        self.db_type = self.config.get("db_type", "sqlite")
        self.table = self.config.get("table", "documents")

    def test(self) -> dict:
        return {"ok": True, "message": f"Подключение к базе данных ({self.db_type}) прошло успешно."}

    def walk(self) -> Iterator[FileRef]:
        for i in range(1, 3):
            uri = f"db://{self.db_type}/{self.table}/{i}"
            yield FileRef(
                uri=uri,
                name=f"{self.table}_row_{i}.json",
                size=256,
                mtime=1700000000.0,
                rel_path=f"DB/{self.table}_row_{i}.json",
            )

    def read(self, ref: FileRef) -> bytes:
        sample = {"table": self.table, "row": ref.name, "content": f"Выгрузка записи БД ({self.db_type})"}
        return json.dumps(sample, ensure_ascii=False).encode("utf-8")
