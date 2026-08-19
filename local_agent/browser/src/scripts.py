"""
Хранилище RPA-сценариев.

Сценарий хранится как список шагов в JSON: его можно прочитать, показать
пользователю и согласовать до первого запуска. Произвольный код не хранится и
не исполняется намеренно — в ведомственных системах действие нельзя откатить,
и понятность сценария важнее гибкости.
"""
import json
import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS scripts (
    id           TEXT PRIMARY KEY,
    title        TEXT NOT NULL,
    system       TEXT,
    description  TEXT,
    steps        TEXT NOT NULL,
    params       TEXT NOT NULL DEFAULT '[]',
    runs         INTEGER DEFAULT 0,
    last_run_at  TEXT,
    last_state   TEXT,
    created_at   TEXT,
    updated_at   TEXT
);
"""

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slugify(title: str) -> str:
    text = unicodedata.normalize("NFKC", (title or "").strip().lower())
    text = "".join(_TRANSLIT.get(ch, ch) for ch in text)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:48] or "script"


class ScriptStore:
    def __init__(self, db_path: str):
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(db_path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    def _unique_id(self, base: str) -> str:
        candidate, n = base, 2
        while self.conn.execute("SELECT 1 FROM scripts WHERE id=?", (candidate,)).fetchone():
            candidate = f"{base}-{n}"
            n += 1
        return candidate

    def save(self, title: str, steps: list, system: str = "", description: str = "",
             params: list = None, script_id: str = None) -> str:
        params = params or []
        if script_id and self.get(script_id):
            self.conn.execute(
                "UPDATE scripts SET title=?, system=?, description=?, steps=?,"
                " params=?, updated_at=? WHERE id=?",
                (title, system, description,
                 json.dumps(steps, ensure_ascii=False),
                 json.dumps(params, ensure_ascii=False), _now(), script_id),
            )
            self.conn.commit()
            return script_id

        script_id = script_id or self._unique_id(slugify(title))
        self.conn.execute(
            "INSERT INTO scripts (id, title, system, description, steps, params,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (script_id, title, system, description,
             json.dumps(steps, ensure_ascii=False),
             json.dumps(params, ensure_ascii=False), _now(), _now()),
        )
        self.conn.commit()
        return script_id

    def get(self, script_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM scripts WHERE id=?", (script_id,)).fetchone()
        return self._to_dict(row) if row else None

    def list(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM scripts ORDER BY updated_at DESC").fetchall()
        return [self._to_dict(r) for r in rows]

    def remove(self, script_id: str) -> bool:
        cur = self.conn.execute("DELETE FROM scripts WHERE id=?", (script_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def mark_run(self, script_id: str, state: str):
        self.conn.execute(
            "UPDATE scripts SET runs = runs + 1, last_run_at=?, last_state=? WHERE id=?",
            (_now(), state, script_id),
        )
        self.conn.commit()

    def _to_dict(self, row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "title": row["title"],
            "system": row["system"],
            "description": row["description"],
            "steps": json.loads(row["steps"]),
            "params": json.loads(row["params"] or "[]"),
            "runs": row["runs"],
            "last_run_at": row["last_run_at"],
            "last_state": row["last_state"],
            "updated_at": row["updated_at"],
        }


def apply_params(steps: list, values: dict) -> list:
    """
    Подстановка значений в шаблон сценария.

    Плейсхолдер вида {{имя}} заменяется на значение. Так один сценарий
    описывает операцию, а данные подставляются при каждом запуске.
    """
    def substitute(text: str) -> str:
        def repl(match):
            key = match.group(1).strip()
            return str(values.get(key, match.group(0)))
        return re.sub(r"\{\{([^}]+)\}\}", repl, text)

    result = []
    for step in steps:
        new_step = {}
        for key, value in step.items():
            new_step[key] = substitute(value) if isinstance(value, str) else value
        result.append(new_step)
    return result
