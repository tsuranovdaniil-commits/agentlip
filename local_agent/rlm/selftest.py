"""
Offline Self-Test Suite for RLM Module.
Executes security, budget, sandbox, cache, journal, and engine verification without external dependencies.
"""

import asyncio
import os
import shutil
import tempfile
import sys

# Ensure local imports work when executed directly
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from rlm.config import RLMConfig
from rlm.budget import RLMBudgetTracker, BudgetExceededError
from rlm.sandbox import REPLSandbox, SandboxSecurityError
from rlm.journal import RLMJournalLogger
from rlm.subagent import SubAgentRunner
from rlm.engine import RLMEngine


def test_sandbox_security():
    print("[SelfTest] 1. Проверка безопасности песочницы Sandbox (AST)...")
    sandbox = REPLSandbox(execution_timeout_sec=2.0)

    # 1. Попытка запрещенного импорта
    bad_code_1 = "import os; os.system('echo hacked')"
    res1 = sandbox.execute(bad_code_1)
    assert not res1["success"], "Ошибка: Sandbox пропустил 'import os'!"

    # 2. Попытка dunder доступа
    bad_code_2 = "x = (1).__class__.__subclasses__()"
    res2 = sandbox.execute(bad_code_2)
    assert not res2["success"], "Ошибка: Sandbox пропустил dunder-доступ!"

    # 3. Безопасный код
    good_code = "a = [1, 2, 3]; b = sum(a); print(f'Sum: {b}')"
    res3 = sandbox.execute(good_code)
    assert res3["success"], f"Ошибка в валидном коде: {res3['error']}"
    assert "Sum: 6" in res3["stdout"], "Ошибка stdout в песочнице!"

    print("  -> Песочница успешно заблокировала уязвимости и выполнила безопасный код.")


def test_budget_tracker():
    print("[SelfTest] 2. Проверка бюджета токенов (RLMBudgetTracker)...")
    tracker = RLMBudgetTracker(token_budget=1000, soft_budget_ratio=0.8, max_calls=5)

    tracker.record_usage(400, 200, is_cache_hit=False) # 600 токенов
    assert not tracker.is_soft_limit_reached(), "Порог 80% ошибочно сработал при 600/1000"

    tracker.record_usage(150, 100, is_cache_hit=False) # всего 850 токенов
    assert tracker.is_soft_limit_reached(), "Порог 80% должен сработать при 850/1000"

    try:
        tracker.record_usage(300, 100, is_cache_hit=False) # 1250 > 1000
        assert False, "Ошибка: Не сработало исключение BudgetExceededError!"
    except BudgetExceededError:
        pass

    print("  -> Мягкий и жёсткий пороги бюджета токенов работают корректно.")


def test_journal_logger():
    print("[SelfTest] 3. Проверка журнала аудита (RLMJournalLogger)...")
    temp_dir = tempfile.mkdtemp()
    try:
        logger = RLMJournalLogger(journal_dir=temp_dir, required=True)
        logger.log_event("test_event", {"param": "value_123"})
        logger.close()

        files = os.listdir(temp_dir)
        assert len(files) == 1, "Журнал аудита не создал файл .jsonl!"
        with open(os.path.join(temp_dir, files[0]), "r", encoding="utf-8") as f:
            content = f.read()
            assert "test_event" in content and "value_123" in content, "Содержимое журнала неверно!"
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    print("  -> Журнал аудита JSONL успешно записывает события.")


async def test_engine_run():
    print("[SelfTest] 4. Проверка работы оркестратора RLM (RLMEngine)...")
    temp_dir = tempfile.mkdtemp()
    try:
        config = RLMConfig(
            token_budget=20000,
            journal_dir=os.path.join(temp_dir, "journal"),
            cache_dir=os.path.join(temp_dir, "cache"),
            bridge_api_key="", # Dev mode
        )
        engine = RLMEngine(config=config)
        test_chunks = [
            {"text": "Смета на ремонт котельной №1 в с. Доброе составляет 1.2 млн рублей.", "path": "smeta_1.pdf"},
            {"text": "Постановление №12 по ремонту теплосетей в 2026 году.", "path": "post_12.docx"},
        ]
        result = await engine.analyze_documents("Сводка расходов по ЖКХ", test_chunks)

        assert result["status"] == "success", f"Сбой RLM Engine: {result.get('summary')}"
        assert "RLM-анализа" in result["summary"], "Итоговый текст RLM не содержит заголовок!"
        assert result["processed_chunks"] == 2, "Неверное число обработанных чанков!"
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    print("  -> Сквозной прогон RLMEngine успешно выполнен!")


def main():
    print("=" * 60)
    print("      ЗАПУСК САМОТЕСТИРОВАНИЯ МОДУЛЯ RLM (AGENTLIP)")
    print("=" * 60)

    test_sandbox_security()
    test_budget_tracker()
    test_journal_logger()
    asyncio.run(test_engine_run())

    print("=" * 60)
    print("      ВСЕ САМОТЕСТЫ RLM УСПЕШНО ПРОЙДЕНЫ (SUCCESS)")
    print("=" * 60)


if __name__ == "__main__":
    main()
