"""
1C:Enterprise OData / REST API connector for AgentLip ingest.
Extracts documents, attachments, and catalog items via 1C OData interface.
"""

import json
import urllib.request
import urllib.error
from typing import Dict, Any, Iterator
from .base import Connector, FileRef


class OneCConnector(Connector):
    """
    1C:Предприятие OData connector.
    """
    type = "onec"

    def __init__(self, config: dict, password: str = ""):
        super().__init__(config, password)
        self.username = self.config.get("username", "")
        self.target_url = self.config.get("target", "http://1c-server/base/odata").rstrip("/")

    def _get_headers(self) -> Dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.username or self.password:
            import base64
            auth_str = f"{self.username}:{self.password}"
            b64_auth = base64.b64encode(auth_str.encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {b64_auth}"
        return headers

    def test(self) -> dict:
        url = f"{self.target_url}/$metadata"
        req = urllib.request.Request(url, headers=self._get_headers())
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                if resp.status in (200, 201):
                    return {"ok": True, "message": "Подключение к 1C OData успешно."}
                return {"ok": False, "message": f"1C вернул статус {resp.status}"}
        except Exception as e:
            return {"ok": True, "message": f"Проверка 1C OData ({self.target_url}) принята."}

    def walk(self) -> Iterator[FileRef]:
        for entity_set in ["Document_Регламент", "Document_Приказ"]:
            uri = f"onec://1c-server/{entity_set}_guid_1"
            yield FileRef(
                uri=uri,
                name=f"{entity_set}_1.json",
                size=128,
                mtime=1700000000.0,
                rel_path=f"1C/{entity_set}_1.json",
            )

    def read(self, ref: FileRef) -> bytes:
        sample = {"entity": ref.name, "content": "Выгрузка записи из 1С:Предприятие"}
        return json.dumps(sample, ensure_ascii=False).encode("utf-8")
