"""
Audit Journal Logger for RLM execution compliance.
Records timestamps, execution hashes, call stats, and token usage to JSONL logs.
"""

import json
import os
import time
from typing import Dict, Any


class RLMJournalLogger:
    def __init__(self, journal_dir: str, required: bool = True):
        self.journal_dir = journal_dir
        self.required = required
        self.log_file = None
        self._init_journal()

    def _init_journal(self):
        try:
            os.makedirs(self.journal_dir, exist_ok=True)
            date_str = time.strftime("%Y-%m-%d")
            filepath = os.path.join(self.journal_dir, f"rlm_audit_{date_str}.jsonl")
            self.log_file = open(filepath, "a", encoding="utf-8")
        except Exception as e:
            if self.required:
                raise RuntimeError(f"Невозможно инициализировать обязательный журнал аудита RLM в '{self.journal_dir}': {e}")
            print(f"Warning: RLM Journal non-critical initialization failure: {e}")

    def log_event(self, event_type: str, details: Dict[str, Any]):
        if not self.log_file:
            return

        entry = {
            "timestamp": time.time(),
            "iso_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "event_type": event_type,
            **details,
        }

        try:
            self.log_file.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self.log_file.flush()
        except Exception as e:
            if self.required:
                raise RuntimeError(f"Сбой записи в обязательный журнал аудита RLM: {e}")

    def close(self):
        if self.log_file:
            try:
                self.log_file.close()
            except Exception:
                pass
            self.log_file = None
