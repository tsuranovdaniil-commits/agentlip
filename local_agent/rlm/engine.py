"""
Core RLM Engine for AgentLip.
Orchestrates task decomposition, subagent delegation, REPL execution, audit logging, and summary aggregation.
"""

import asyncio
import time
from typing import List, Dict, Any
from .budget import RLMBudgetTracker, BudgetExceededError
from .config import RLMConfig
from .journal import RLMJournalLogger
from .sandbox import REPLSandbox
from .subagent import SubAgentRunner


class RLMEngine:
    def __init__(self, config: RLMConfig = None, token_budget: int = None, max_depth: int = None):
        self.config = config or RLMConfig.from_env()
        if token_budget:
            self.config.token_budget = token_budget
        if max_depth:
            self.config.max_depth = max_depth

        self.budget = RLMBudgetTracker(
            token_budget=self.config.token_budget,
            soft_budget_ratio=self.config.soft_budget_ratio,
            max_depth=self.config.max_depth,
            max_calls=self.config.max_calls,
        )
        self.sandbox = REPLSandbox(
            execution_timeout_sec=self.config.execution_timeout_sec,
            max_stdout_bytes=self.config.max_stdout_bytes,
        )
        self.subagent_runner = SubAgentRunner(self.budget, self.config)
        self.journal = RLMJournalLogger(self.config.journal_dir, required=self.config.journal_required)

    async def analyze_documents(
        self,
        prompt: str,
        chunks: List[Dict[str, Any]],
        chunk_size: int = 1500,
    ) -> Dict[str, Any]:
        """
        Рекурсивный разбор корпуса документов через RLM.
        """
        start_time = time.time()
        self.journal.log_event("session_start", {"prompt": prompt, "chunks_count": len(chunks)})

        if not chunks:
            res = {
                "status": "warning",
                "summary": "Документы не найдены для проведения RLM-анализа.",
                "budget_stats": self.budget.get_stats(),
            }
            self.journal.log_event("session_end", {"status": "warning", "elapsed_sec": round(time.time() - start_time, 3)})
            return res

        # 1. Параллельный запуск под-агентов на чанках (Map-phase)
        tasks = []
        for i, chunk in enumerate(chunks[:self.config.max_calls]):
            text = chunk.get("text", "")
            path = chunk.get("path", f"doc_{i+1}")
            task_prompt = f"Извлеки ключевые факты, сметы и выводы по запросу: '{prompt}'. Источник: {path}"
            tasks.append(self.subagent_runner.analyze_chunk(task_prompt, text, depth=1))

        try:
            sub_results = await asyncio.gather(*tasks)
        except BudgetExceededError as e:
            res = {
                "status": "error",
                "summary": f"Превышен бюджет RLM: {e}",
                "budget_stats": self.budget.get_stats(),
            }
            self.journal.log_event("session_end", {"status": "error", "error": str(e)})
            return res

        # 2. REPL Stage: Агрегация фрагментов в песочнице с поддержкой самоторможения
        aggregation_script = """
cards = []
for i, res in enumerate(sub_results):
    cards.append(f"--- [Документ/Чанк {i+1}] ---\n{res}")
aggregated_body = "\\n\\n".join(cards)
print(f"RLM Sandbox: Успешно сведено {len(cards)} карточек документов.")
"""
        sandbox_res = self.sandbox.execute(
            aggregation_script,
            local_vars={"sub_results": sub_results}
        )

        aggregated_text = sandbox_res.get("scope", {}).get("aggregated_body", "\n".join(sub_results))

        # 3. Синтез итогового отчета
        final_summary = (
            f"### Результат RLM-анализа по запросу: «{prompt}»\n\n"
            f"**Обработано источников/чанков**: {len(sub_results)}\n"
            f"**Бюджет токенов**: использовано {self.budget.tokens_used} / {self.budget.token_budget} "
            f"(сэкономлено кэшем: {self.budget.cache_saved_tokens})\n\n"
            f"#### Сводные результаты анализа под-агентов:\n\n{aggregated_text}\n\n"
            f"--- \n*Анализ выполнен с использованием технологии Recursive Language Models (RLM)*"
        )

        elapsed = round(time.time() - start_time, 3)
        budget_stats = self.budget.get_stats()

        self.journal.log_event("session_end", {
            "status": "success",
            "elapsed_sec": elapsed,
            "processed_chunks": len(sub_results),
            "tokens_used": budget_stats["tokens_used"],
            "cache_saved_tokens": budget_stats["cache_saved_tokens"],
        })

        return {
            "status": "success",
            "summary": final_summary,
            "processed_chunks": len(sub_results),
            "elapsed_sec": elapsed,
            "budget_stats": budget_stats,
        }
