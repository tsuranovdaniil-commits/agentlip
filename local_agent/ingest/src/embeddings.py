"""
Клиент векторизации через платформу "Мост" с учетом расхода токенов.

Квота на Bridge API есть, точных цифр нет, поэтому расход считается с первого
запуска: без учета невозможно ни спрогнозировать сроки полного охвата корпуса,
ни вовремя остановиться.
"""
import httpx

from . import config


class BudgetExhausted(Exception):
    """Достигнут потолок расхода на текущий прогон."""


class EmbeddingError(Exception):
    pass


class Embedder:
    def __init__(self, budget_tokens: int = 0):
        self.budget_tokens = budget_tokens
        self.spent_tokens = 0
        self.calls = 0
        self._client = httpx.Client(timeout=120.0)

    def close(self):
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @property
    def budget_left(self) -> float:
        if self.budget_tokens <= 0:
            return float("inf")
        return max(0, self.budget_tokens - self.spent_tokens)

    def _estimate(self, texts: list[str]) -> int:
        # Грубая оценка на случай, если сервис не вернул usage.
        return sum(len(t) for t in texts) // 4

    def embed(self, texts: list[str], task: str) -> list[list[float]]:
        """
        task: retrieval.passage — для индексируемых фрагментов,
              retrieval.query   — для поисковых запросов.
        """
        if not texts:
            return []
        if not config.BRIDGE_API_KEY:
            raise EmbeddingError("BRIDGE_API_KEY не задан")
        if self.budget_left <= 0:
            raise BudgetExhausted(f"израсходовано {self.spent_tokens} токенов")

        vectors: list[list[float]] = []
        for start in range(0, len(texts), config.EMBED_BATCH):
            batch = texts[start : start + config.EMBED_BATCH]
            vectors.extend(self._embed_batch(batch, task))
        return vectors

    def _embed_batch(self, batch: list[str], task: str) -> list[list[float]]:
        payload = {
            "model": config.EMBED_MODEL,
            "input": batch,
            "task": task,
            "dimensions": config.VECTOR_SIZE,
            "normalized": True,
        }
        headers = {
            "X-API-Key": config.BRIDGE_API_KEY,
            "Content-Type": "application/json",
            "User-Agent": config.BROWSER_UA,
        }
        try:
            resp = self._client.post(
                f"{config.BRIDGE_BASE_URL}/embeddings", json=payload, headers=headers
            )
        except Exception as e:
            raise EmbeddingError(f"Bridge API недоступен: {e}")

        # Эндпоинт эмбеддингов отвечает 201, а не 200 — принимаем любой 2xx.
        if not 200 <= resp.status_code < 300:
            raise EmbeddingError(f"Bridge API вернул {resp.status_code}: {resp.text[:200]}")

        body = resp.json()
        data = body.get("data")
        if not data:
            raise EmbeddingError("Bridge API вернул пустой ответ на эмбеддинг")

        usage = (body.get("usage") or {}).get("total_tokens")
        self.spent_tokens += usage if isinstance(usage, int) else self._estimate(batch)
        self.calls += 1

        return [item["embedding"] for item in sorted(data, key=lambda d: d.get("index", 0))]
