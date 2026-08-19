"""
Sub-agent runner for executing task decomposition on document chunks.
Features X-API-Key & Bearer headers, sha256 caching, exponential retries, and recursive splitting.
"""

import hashlib
import json
import os
import sqlite3
import time
import httpx
from typing import List, Dict, Any
from .budget import RLMBudgetTracker
from .config import RLMConfig

BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


class SubAgentRunner:
    def __init__(self, budget_tracker: RLMBudgetTracker, config: RLMConfig = None):
        self.budget = budget_tracker
        self.config = config or RLMConfig.from_env()
        self._init_cache()

    def _init_cache(self):
        os.makedirs(self.config.cache_dir, exist_ok=True)
        self.db_path = os.path.join(self.config.cache_dir, "subagent_cache.db")
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS cache (hash TEXT PRIMARY KEY, result TEXT, prompt_tokens INT, completion_tokens INT)"
                )
        except Exception as e:
            print(f"Warning: RLM cache DB init error: {e}")

    def _get_cache(self, content_hash: str):
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT result, prompt_tokens, completion_tokens FROM cache WHERE hash = ?", (content_hash,))
                row = cursor.fetchone()
                if row:
                    return row[0], row[1], row[2]
        except Exception:
            pass
        return None

    def _set_cache(self, content_hash: str, result: str, prompt_tokens: int, completion_tokens: int):
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO cache VALUES (?, ?, ?, ?)",
                    (content_hash, result, prompt_tokens, completion_tokens),
                )
        except Exception:
            pass

    async def analyze_chunk(self, task_instruction: str, chunk_text: str, depth: int = 1) -> str:
        """
        Рекурсивный разбор фрагмента текста под-моделью.
        """
        self.budget.check_depth(depth)

        # 1. Если чанк слишком длинный (>4000 символов) — делаем рекурсивное разбиение
        if len(chunk_text) > 4000 and depth < self.config.max_depth:
            mid = len(chunk_text) // 2
            part1 = chunk_text[:mid]
            part2 = chunk_text[mid:]

            res1 = await self.analyze_chunk(task_instruction, part1, depth=depth + 1)
            res2 = await self.analyze_chunk(task_instruction, part2, depth=depth + 1)

            # Reduce шаг для объединения результатов рекурсивного разбиения
            reduce_text = f"Часть 1:\n{res1}\n\nЧасть 2:\n{res2}"
            return await self.analyze_chunk(f"Объедини аналитические выводы по частям: {task_instruction}", reduce_text, depth=depth)

        # 2. Проверка кэша по sha256 (инструкция + текст)
        combined_payload = f"{task_instruction}::{chunk_text}"
        content_hash = hashlib.sha256(combined_payload.encode("utf-8")).hexdigest()

        cached = self._get_cache(content_hash)
        if cached:
            cached_res, p_tok, c_tok = cached
            self.budget.record_usage(p_tok, c_tok, is_cache_hit=True)
            return f"[Cache Hit] {cached_res}"

        # 3. Подготовка запроса к API платформы «Мост»
        approx_prompt_tokens = int(len(combined_payload) / 4) + 100

        if not self.config.bridge_api_key:
            res = f"[Dev Mode SubAgent depth={depth}]: Анализ фрагмента ({len(chunk_text)} симв.): {chunk_text[:200]}..."
            self.budget.record_usage(approx_prompt_tokens, 50, is_cache_hit=False)
            return res

        payload = {
            "model": self.config.sub_model,
            "messages": [
                {
                    "role": "system",
                    "content": "Ты — экспертный под-агент RLM системы AgentLip. Выполни анализ документа лаконично и со ссылками на факты.",
                },
                {
                    "role": "user",
                    "content": f"Инструкция: {task_instruction}\n\nФрагмент:\n{chunk_text}",
                },
            ],
            "max_tokens": 1000,
            "temperature": 0.2,
        }

        # Обработка заголовков «Мост» (X-API-Key с откатом на Bearer)
        headers = {
            "X-API-Key": self.config.bridge_api_key,
            "Authorization": f"Bearer {self.config.bridge_api_key}",
            "Content-Type": "application/json",
            "User-Agent": BROWSER_UA,
        }

        result_text = None
        comp_tokens = 150

        # Повторные попытки с экспоненциальной задержкой
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=45.0) as client:
                    resp = await client.post(f"{self.config.bridge_base_url}/chat/completions", json=payload, headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        choices = data.get("choices", [])
                        if choices:
                            result_text = choices[0]["message"]["content"].strip()
                            usage = data.get("usage", {})
                            approx_prompt_tokens = usage.get("prompt_tokens", approx_prompt_tokens)
                            comp_tokens = usage.get("completion_tokens", comp_tokens)
                            break
            except Exception as e:
                pass
            time.sleep(0.5 * (attempt + 1))

        if not result_text:
            result_text = f"[SubAgent Fallback depth={depth}]: {chunk_text[:200]}..."

        self.budget.record_usage(approx_prompt_tokens, comp_tokens, is_cache_hit=False)
        self._set_cache(content_hash, result_text, approx_prompt_tokens, comp_tokens)

        return result_text
