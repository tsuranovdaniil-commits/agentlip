"""
Манифест — журнал работы модуля, живущий между запусками.

Полный обход корпуса растянут на месяцы, поэтому состояние обязано переживать
перезапуски контейнера: что уже изучено, что изменилось с прошлого раза, что
стоит в очереди и в каком порядке.
"""
import os
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    path            TEXT PRIMARY KEY,
    source          TEXT NOT NULL,
    connection_id   TEXT,
    -- Имя файла хранится отдельно: у ссылок вида /pdf/2501.12345 расширения в
    -- адресе нет, а парсер выбирается именно по нему.
    name            TEXT,
    size            INTEGER,
    mtime           REAL,
    content_hash    TEXT,
    indexed_hash    TEXT,
    status          TEXT NOT NULL DEFAULT 'discovered',
    priority        INTEGER NOT NULL DEFAULT 0,
    chunk_count     INTEGER DEFAULT 0,
    text_chars      INTEGER DEFAULT 0,
    error           TEXT,
    discovered_at   TEXT,
    indexed_at      TEXT,
    updated_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);
CREATE INDEX IF NOT EXISTS idx_documents_queue ON documents(status, priority DESC, mtime DESC);

CREATE TABLE IF NOT EXISTS runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at      TEXT,
    finished_at     TEXT,
    discovered      INTEGER DEFAULT 0,
    indexed         INTEGER DEFAULT 0,
    skipped         INTEGER DEFAULT 0,
    failed          INTEGER DEFAULT 0,
    embed_tokens    INTEGER DEFAULT 0,
    note            TEXT
);
"""

# Документ ждет разбора, если его еще не индексировали или содержимое изменилось.
PENDING_STATUSES = ("discovered", "changed", "failed")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Manifest:
    def __init__(self, path: str):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self):
        """Мягкое обновление схемы для баз, заведенных предыдущей версией."""
        existing = {r["name"] for r in self.conn.execute("PRAGMA table_info(documents)")}
        if "connection_id" not in existing:
            self.conn.execute("ALTER TABLE documents ADD COLUMN connection_id TEXT")
        if "name" not in existing:
            self.conn.execute("ALTER TABLE documents ADD COLUMN name TEXT")

    def close(self):
        self.conn.close()

    # --- обход -------------------------------------------------------------

    def observe(self, path: str, source: str, size: int, mtime: float, priority: int,
                connection_id: str = None, name: str = None) -> str:
        """
        Регистрирует найденный файл и возвращает его статус.

        Файл, чьи размер и время изменения совпадают с записанными, не
        перечитывается — это главная экономия при повторных обходах корпуса,
        где меняется малая доля документов.
        """
        row = self.conn.execute(
            "SELECT size, mtime, status, indexed_hash FROM documents WHERE path = ?", (path,)
        ).fetchone()

        if row is None:
            self.conn.execute(
                "INSERT INTO documents (path, source, connection_id, name, size, mtime,"
                " status, priority, discovered_at, updated_at)"
                " VALUES (?,?,?,?,?,?,'discovered',?,?,?)",
                (path, source, connection_id, name, size, mtime, priority, _now(), _now()),
            )
            self.conn.commit()
            return "discovered"

        unchanged = row["size"] == size and abs((row["mtime"] or 0) - mtime) < 1e-6
        if unchanged:
            if row["status"] not in ("indexed", "skipped"):
                return row["status"]
            return "unchanged"

        self.conn.execute(
            "UPDATE documents SET size=?, mtime=?, status='changed', priority=?,"
            " connection_id=?, name=COALESCE(?, name), updated_at=? WHERE path=?",
            (size, mtime, priority, connection_id, name, _now(), path),
        )
        self.conn.commit()
        return "changed"

    # --- очередь -----------------------------------------------------------

    def next_batch(self, limit: int) -> list[sqlite3.Row]:
        """
        Дневная порция. Порядок: сначала приоритетные пути, внутри них —
        свежие документы. Так недавно появившиеся материалы попадают в базу
        быстро, даже если полный обход корпуса займет годы.
        """
        placeholders = ",".join("?" * len(PENDING_STATUSES))
        return self.conn.execute(
            f"SELECT * FROM documents WHERE status IN ({placeholders})"
            " ORDER BY priority DESC, mtime DESC LIMIT ?",
            (*PENDING_STATUSES, limit),
        ).fetchall()

    def mark_indexed(self, path: str, content_hash: str, chunks: int, chars: int):
        self.conn.execute(
            "UPDATE documents SET status='indexed', content_hash=?, indexed_hash=?,"
            " chunk_count=?, text_chars=?, error=NULL, indexed_at=?, updated_at=?"
            " WHERE path=?",
            (content_hash, content_hash, chunks, chars, _now(), _now(), path),
        )
        self.conn.commit()

    def mark_skipped(self, path: str, reason: str):
        self.conn.execute(
            "UPDATE documents SET status='skipped', error=?, updated_at=? WHERE path=?",
            (reason, _now(), path),
        )
        self.conn.commit()

    def mark_failed(self, path: str, error: str):
        self.conn.execute(
            "UPDATE documents SET status='failed', error=?, updated_at=? WHERE path=?",
            (error[:500], _now(), path),
        )
        self.conn.commit()

    def mark_unchanged_indexed(self, path: str, content_hash: str):
        """Содержимое совпало с уже проиндексированным — вектора не пересчитываем."""
        self.conn.execute(
            "UPDATE documents SET status='indexed', content_hash=?, updated_at=? WHERE path=?",
            (content_hash, _now(), path),
        )
        self.conn.commit()

    # --- прогоны -----------------------------------------------------------

    def start_run(self, note: str = "") -> int:
        cur = self.conn.execute(
            "INSERT INTO runs (started_at, note) VALUES (?,?)", (_now(), note)
        )
        self.conn.commit()
        return cur.lastrowid

    def finish_run(self, run_id: int, **counters):
        self.conn.execute(
            "UPDATE runs SET finished_at=?, discovered=?, indexed=?, skipped=?,"
            " failed=?, embed_tokens=? WHERE id=?",
            (
                _now(),
                counters.get("discovered", 0),
                counters.get("indexed", 0),
                counters.get("skipped", 0),
                counters.get("failed", 0),
                counters.get("embed_tokens", 0),
                run_id,
            ),
        )
        self.conn.commit()

    # --- отчетность --------------------------------------------------------

    def stats(self) -> dict:
        rows = self.conn.execute(
            "SELECT status, COUNT(*) c FROM documents GROUP BY status"
        ).fetchall()
        by_status = {r["status"]: r["c"] for r in rows}
        total = sum(by_status.values())
        indexed = by_status.get("indexed", 0)
        pending = sum(by_status.get(s, 0) for s in PENDING_STATUSES)
        chunks = self.conn.execute(
            "SELECT COALESCE(SUM(chunk_count),0) c FROM documents"
        ).fetchone()["c"]
        tokens = self.conn.execute(
            "SELECT COALESCE(SUM(embed_tokens),0) t FROM runs"
        ).fetchone()["t"]
        return {
            "total_documents": total,
            "by_status": by_status,
            "indexed": indexed,
            "pending": pending,
            "coverage_percent": round(100.0 * indexed / total, 2) if total else 0.0,
            "total_chunks": chunks,
            "embed_tokens_all_runs": tokens,
        }

    def recent_runs(self, limit: int = 5) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()

    def forecast(self, daily_docs: int) -> dict:
        """
        Сколько осталось при текущем темпе. Полезно именно потому, что охват
        корпуса — это марафон: цифра показывает, когда база станет полной.
        """
        s = self.stats()
        pending = s["pending"]
        if daily_docs <= 0:
            return {"pending": pending, "days_left": None}
        days = (pending + daily_docs - 1) // daily_docs
        return {
            "pending": pending,
            "daily_docs": daily_docs,
            "days_left": days,
            "approx_months_left": round(days / 30.0, 1),
        }
