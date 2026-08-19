"""
Token and depth budgeting controller for RLM execution sessions.
Supports soft threshold (self-braking), hard threshold, and actual API usage tracking.
"""

class BudgetExceededError(Exception):
    """Raised when RLM execution exceeds hard token or call limits."""
    pass


class RLMBudgetTracker:
    def __init__(
        self,
        token_budget: int = 50000,
        soft_budget_ratio: float = 0.8,
        max_depth: int = 3,
        max_calls: int = 25
    ):
        self.token_budget = token_budget
        self.soft_threshold = int(token_budget * soft_budget_ratio)
        self.max_depth = max_depth
        self.max_calls = max_calls

        self.tokens_used = 0
        self.total_calls = 0
        self.cache_saved_tokens = 0

    def is_soft_limit_reached(self) -> bool:
        """Порог самоторможения (переход на детерминированный проход без рекурсии)."""
        return self.tokens_used >= self.soft_threshold

    def check_depth(self, target_depth: int):
        if target_depth > self.max_depth:
            raise BudgetExceededError(
                f"Достигнута максимальная глубина рекурсии RLM: {target_depth} > {self.max_depth}"
            )

    def record_usage(self, prompt_tokens: int, completion_tokens: int, is_cache_hit: bool = False):
        self.total_calls += 1
        total = prompt_tokens + completion_tokens

        if is_cache_hit:
            self.cache_saved_tokens += total
            return

        if self.total_calls > self.max_calls:
            raise BudgetExceededError(
                f"Превышено максимальное число вызовов моделей RLM: {self.total_calls} > {self.max_calls}"
            )

        self.tokens_used += total
        if self.tokens_used > self.token_budget:
            raise BudgetExceededError(
                f"Превышен жёсткий лимит токенов RLM: {self.tokens_used} > {self.token_budget}"
            )

    def get_stats(self) -> dict:
        return {
            "tokens_used": self.tokens_used,
            "token_budget": self.token_budget,
            "soft_threshold": self.soft_threshold,
            "soft_limit_reached": self.is_soft_limit_reached(),
            "total_calls": self.total_calls,
            "max_calls": self.max_calls,
            "max_depth": self.max_depth,
            "cache_saved_tokens": self.cache_saved_tokens,
        }
