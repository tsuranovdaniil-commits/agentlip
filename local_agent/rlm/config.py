"""
RLM Module Configuration for AgentLip.
Reads environment variables with RLM_* prefix.
"""

import os
from dataclasses import dataclass

@dataclass
class RLMConfig:
    token_budget: int = 50000
    soft_budget_ratio: float = 0.8  # Порог самоторможения (80% бюджета)
    max_depth: int = 3
    max_calls: int = 25
    execution_timeout_sec: float = 5.0
    max_stdout_bytes: int = 10000
    journal_required: bool = True
    journal_dir: str = "/data/rlm/journal"
    cache_dir: str = "/data/rlm/cache"

    bridge_base_url: str = "https://bridge-back.admlr.lipetsk.ru/api/v1"
    bridge_api_key: str = ""
    root_model: str = "cifra48/agent"
    sub_model: str = "cifra48/agent"

    @classmethod
    def from_env(cls) -> "RLMConfig":
        return cls(
            token_budget=int(os.environ.get("RLM_TOKEN_BUDGET", "50000")),
            soft_budget_ratio=float(os.environ.get("RLM_SOFT_BUDGET_RATIO", "0.8")),
            max_depth=int(os.environ.get("RLM_MAX_DEPTH", "3")),
            max_calls=int(os.environ.get("RLM_MAX_CALLS", "25")),
            execution_timeout_sec=float(os.environ.get("RLM_TIMEOUT_SEC", "5.0")),
            max_stdout_bytes=int(os.environ.get("RLM_MAX_STDOUT_BYTES", "10000")),
            journal_required=os.environ.get("RLM_JOURNAL_REQUIRED", "true").lower() in ("true", "1", "yes"),
            journal_dir=os.environ.get("RLM_JOURNAL_DIR", "./data/rlm/journal"),
            cache_dir=os.environ.get("RLM_CACHE_DIR", "./data/rlm/cache"),
            bridge_base_url=os.environ.get("BRIDGE_BASE_URL", "https://bridge-back.admlr.lipetsk.ru/api/v1").rstrip("/"),
            bridge_api_key=os.environ.get("BRIDGE_API_KEY", ""),
            root_model=os.environ.get("RLM_ROOT_MODEL", "cifra48/agent"),
            sub_model=os.environ.get("RLM_SUB_MODEL", "cifra48/agent"),
        )
