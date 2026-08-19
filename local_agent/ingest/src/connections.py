"""
Реестр подключенных источников.

Раньше источник задавался переменной окружения и требовал правки .env и
перезапуска контейнера. Пользователь-неспециалист этого сделать не может,
поэтому подключения живут в базе: агент добавляет их на ходу, они переживают
перезапуск и подхватываются следующим прогоном ингеста.
"""
import json
import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone

from .secrets_store import SecretBox

SCHEMA = """
CREATE TABLE IF NOT EXISTS connections (
    id              TEXT PRIMARY KEY,
    title           TEXT NOT NULL,
    type            TEXT NOT NULL,
    config          TEXT NOT NULL DEFAULT '{}',
    secret          TEXT,
    enabled         INTEGER NOT NULL DEFAULT 1,
    priority        INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'pending',
    last_error      TEXT,
    last_checked_at TEXT,
    files_seen      INTEGER DEFAULT 0,
    created_at      TEXT,
    updated_at      TEXT
);
"""

# Поля конфигурации, которые нельзя показывать наружу.
_SENSITIVE = {"password"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slugify(title: str) -> str:
    """Человекочитаемый идентификатор из русского названия папки."""
    translit = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
        "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
        "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
        "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
        "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    }
    text = unicodedata.normalize("NFKC", (title or "").strip().lower())
    text = "".join(translit.get(ch, ch) for ch in text)
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return slug[:48] or "source"


class ConnectionRegistry:
    def __init__(self, db_path: str):
        data_dir = os.path.dirname(db_path) or "."
        os.makedirs(data_dir, exist_ok=True)
        self.conn = sqlite3.connect(db_path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        try:
            os.chmod(db_path, 0o600)
        except OSError:
            pass
        self.box = SecretBox(data_dir)

    def close(self):
        self.conn.close()

    # --- запись ------------------------------------------------------------

    def add(self, title: str, type_: str, config: dict, password: str = "",
            priority: int = 0, conn_id: str = None) -> str:
        conn_id = conn_id or self._unique_id(slugify(title))
        secret = self.box.encrypt(password) if password else ""
        self.conn.execute(
            "INSERT INTO connections (id, title, type, config, secret, priority,"
            " status, created_at, updated_at) VALUES (?,?,?,?,?,?,'pending',?,?)",
            (conn_id, title, type_, json.dumps(config, ensure_ascii=False),
             secret, priority, _now(), _now()),
        )
        self.conn.commit()
        return conn_id

    def _unique_id(self, base: str) -> str:
        candidate, n = base, 2
        while self.conn.execute(
            "SELECT 1 FROM connections WHERE id = ?", (candidate,)
        ).fetchone():
            candidate = f"{base}-{n}"
            n += 1
        return candidate

    def update_status(self, conn_id: str, status: str, error: str = None,
                      files_seen: int = None):
        fields = ["status = ?", "last_error = ?", "last_checked_at = ?", "updated_at = ?"]
        values = [status, (error or "")[:500], _now(), _now()]
        if files_seen is not None:
            fields.insert(2, "files_seen = ?")
            values.insert(2, files_seen)
        values.append(conn_id)
        self.conn.execute(
            f"UPDATE connections SET {', '.join(fields)} WHERE id = ?", values
        )
        self.conn.commit()

    def set_credentials(self, conn_id: str, username: str = None,
                        password: str = None, domain: str = None):
        """
        Меняет доступ у одного источника.

        Учетные данные хранятся у каждого подключения свои: к разным папкам
        одного и того же сервера сплошь и рядом выдают разные учетные записи.
        """
        row = self.conn.execute(
            "SELECT config FROM connections WHERE id = ?", (conn_id,)
        ).fetchone()
        if row is None:
            return False

        config = json.loads(row["config"] or "{}")
        if username is not None:
            config["username"] = username
        if domain is not None:
            config["domain"] = domain

        if password is None:
            self.conn.execute(
                "UPDATE connections SET config = ?, updated_at = ? WHERE id = ?",
                (json.dumps(config, ensure_ascii=False), _now(), conn_id),
            )
        else:
            self.conn.execute(
                "UPDATE connections SET config = ?, secret = ?, updated_at = ? WHERE id = ?",
                (json.dumps(config, ensure_ascii=False),
                 self.box.encrypt(password), _now(), conn_id),
            )
        self.conn.commit()
        return True

    def set_enabled(self, conn_id: str, enabled: bool):
        self.conn.execute(
            "UPDATE connections SET enabled = ?, updated_at = ? WHERE id = ?",
            (1 if enabled else 0, _now(), conn_id),
        )
        self.conn.commit()

    def remove(self, conn_id: str) -> bool:
        cur = self.conn.execute("DELETE FROM connections WHERE id = ?", (conn_id,))
        self.conn.commit()
        return cur.rowcount > 0

    # --- чтение ------------------------------------------------------------

    def get(self, conn_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM connections WHERE id = ?", (conn_id,)
        ).fetchone()
        return self._to_dict(row) if row else None

    def list(self, only_enabled: bool = False) -> list[dict]:
        sql = "SELECT * FROM connections"
        if only_enabled:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY priority DESC, created_at"
        return [self._to_dict(r) for r in self.conn.execute(sql).fetchall()]

    def password_of(self, conn_id: str) -> str:
        row = self.conn.execute(
            "SELECT secret FROM connections WHERE id = ?", (conn_id,)
        ).fetchone()
        return self.box.decrypt(row["secret"]) if row and row["secret"] else ""

    def _to_dict(self, row: sqlite3.Row) -> dict:
        config = json.loads(row["config"] or "{}")
        return {
            "id": row["id"],
            "title": row["title"],
            "type": row["type"],
            "config": config,
            "has_password": bool(row["secret"]),
            "enabled": bool(row["enabled"]),
            "priority": row["priority"],
            "status": row["status"],
            "last_error": row["last_error"],
            "last_checked_at": row["last_checked_at"],
            "files_seen": row["files_seen"],
            "created_at": row["created_at"],
        }


def public_view(connection: dict) -> dict:
    """Представление без секретов — его безопасно показывать пользователю."""
    safe = dict(connection)
    safe["config"] = {
        k: v for k, v in (connection.get("config") or {}).items() if k not in _SENSITIVE
    }
    return safe
