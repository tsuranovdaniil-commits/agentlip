"""
Nightly RLM Cron Worker for AgentLip (Dreaming Phase).
Periodically processes new documents from registered connections during idle/nightly hours,
runs RLM analysis via local_agent_api, and updates Qdrant vector memory.
"""

import asyncio
import json
import os
import time
import urllib.request
import urllib.error
from typing import Dict, Any, List

AGENT_API_URL = os.environ.get("AGENT_API_URL", "http://local_agent_api:8000").rstrip("/")


class NightlyRLMWorker:
    def __init__(self, agent_api_url: str = AGENT_API_URL):
        self.agent_api_url = agent_api_url

    def run_nightly_enrichment(self, prompt: str = "Выполни ночную RLM-обогатительную сводку новых документов"):
        """
        Запускает цикл обогащения новых материалов через RLM.
        """
        print(f"[Nightly RLM Cron] Запуск ночной фазы (Dreaming)...")
        url = f"{self.agent_api_url}/agent/rlm/analyze"
        payload = json.dumps({
            "prompt": prompt,
            "token_budget": 50000,
            "max_depth": 3,
            "limit": 15
        }).encode("utf-8")

        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"}
        )

        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                summary = data.get("summary", "")
                stats = data.get("budget_stats", {})
                print(f"[Nightly RLM Cron] Ночной проход завершен успешно!")
                print(f"  -> Обработано токенов: {stats.get('tokens_used', 0)}")
                print(f"  -> Резюме: {summary[:150]}...")
                return data
        except Exception as e:
            print(f"[Nightly RLM Cron] Ошибка ночного прохода: {e}")
            return {"status": "error", "message": str(e)}


if __name__ == "__main__":
    worker = NightlyRLMWorker()
    worker.run_nightly_enrichment()
