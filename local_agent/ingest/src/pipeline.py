"""
Конвейер ингеста: обход подключенных источников и разбор дневной порции.

Модуль рассчитан на долгую дистанцию. Он не пытается переварить корпус за один
проход: берет ограниченную порцию, фиксирует состояние в манифесте и
возвращается к остатку при следующем запуске. Полный охват ведомства — это
месяцы работы, и архитектура исходит именно из этого.

Источники берутся из реестра подключений, а не из переменной окружения:
их заводит агент по просьбе пользователя, без правки конфигурации и перезапуска.
"""
import fnmatch
import os

from . import config
from .chunking import chunk
from .connections import ConnectionRegistry
from .connectors import SourceError, build
from .embeddings import BudgetExhausted, Embedder
from .extract import NeedsOCR, Unsupported, extract
from .manifest import Manifest
from .store import Store, content_hash


def _priority(uri: str, base: int) -> int:
    """Приоритет подключения плюс надбавка за приоритетные глобы."""
    for pattern in config.PRIORITY_GLOBS:
        if fnmatch.fnmatch(uri, pattern):
            return base + 100
    return base


def bootstrap_env_sources(registry: ConnectionRegistry, log=print):
    """
    Совместимость со старой настройкой: пути из INGEST_SOURCES заводятся как
    обычные подключения, если их еще нет в реестре.
    """
    existing = {
        (c["type"], c["config"].get("path")) for c in registry.list()
    }
    for path in config.SOURCES:
        if ("local", path) in existing:
            continue
        if not os.path.isdir(path):
            continue
        conn_id = registry.add(
            title=f"Каталог {path}", type_="local", config={"path": path}
        )
        registry.update_status(conn_id, "ok")
        log(f"[реестр] каталог {path} заведен как подключение «{conn_id}»")


def crawl(manifest: Manifest, registry: ConnectionRegistry, log=print) -> dict:
    """Этап 0: обход всех включенных источников. Без вызовов модели, дешево."""
    counters = {"seen": 0, "discovered": 0, "changed": 0, "unchanged": 0, "ignored": 0}

    connections = registry.list(only_enabled=True)
    if not connections:
        log("[обход] нет подключенных источников")
        return counters

    for conn in connections:
        try:
            connector = build(conn["type"], conn["config"],
                              registry.password_of(conn["id"]))
        except SourceError as e:
            registry.update_status(conn["id"], "error", str(e))
            log(f"[обход] «{conn['title']}»: {e}")
            continue

        seen_here = 0
        try:
            for ref in connector.walk():
                counters["seen"] += 1
                seen_here += 1

                ext = os.path.splitext(ref.name)[1].lower()
                if ext not in config.SUPPORTED_EXTENSIONS:
                    counters["ignored"] += 1
                    continue
                if ref.size > config.MAX_FILE_BYTES:
                    counters["ignored"] += 1
                    continue

                status = manifest.observe(
                    ref.uri, conn["id"], ref.size, ref.mtime,
                    _priority(ref.uri, conn["priority"]), connection_id=conn["id"],
                    name=ref.name,
                )
                if status in counters:
                    counters[status] += 1
        except SourceError as e:
            registry.update_status(conn["id"], "error", str(e))
            log(f"[обход] «{conn['title']}» стал недоступен: {e}")
            continue
        except Exception as e:
            registry.update_status(conn["id"], "error", str(e))
            log(f"[обход] «{conn['title']}» ошибка обхода: {e}")
            continue

        registry.update_status(conn["id"], "ok", files_seen=seen_here)

    log(
        f"[обход] источников {len(connections)}, файлов просмотрено {counters['seen']}, "
        f"новых {counters['discovered']}, изменившихся {counters['changed']}, "
        f"без изменений {counters['unchanged']}, вне охвата {counters['ignored']}"
    )
    return counters


def process_batch(manifest: Manifest, registry: ConnectionRegistry, store: Store,
                  embedder: Embedder, limit: int, log=print) -> dict:
    """Этапы 1-2: чтение файла, извлечение текста, чанкинг, векторизация, запись."""
    counters = {"indexed": 0, "skipped": 0, "failed": 0, "unchanged": 0}
    batch = manifest.next_batch(limit)

    if not batch:
        log("[разбор] очередь пуста")
        return counters

    log(f"[разбор] взято в работу документов: {len(batch)}")

    # Коннекторы переиспользуются: SMB-сессия устанавливается один раз на источник.
    connectors: dict = {}

    def connector_for(conn_id: str):
        if conn_id not in connectors:
            conn = registry.get(conn_id)
            if conn is None:
                raise SourceError(f"подключение «{conn_id}» удалено")
            connectors[conn_id] = build(
                conn["type"], conn["config"], registry.password_of(conn_id)
            )
        return connectors[conn_id]

    from .connectors import FileRef

    for row in batch:
        uri = row["path"]
        conn_id = row["connection_id"] or row["source"]
        # Имя берем из манифеста: у ссылок без расширения вывести его из URI
        # нельзя, а парсер выбирается именно по расширению.
        name = row["name"] or uri.rstrip("/").split("/")[-1]

        try:
            connector = connector_for(conn_id)
            ref = FileRef(uri=uri, name=name, size=row["size"] or 0,
                          mtime=row["mtime"] or 0, rel_path=name)
            data = connector.read(ref)
        except Exception as e:
            manifest.mark_failed(uri, f"read: {e}")
            counters["failed"] += 1
            log(f"  ошибка чтения: {name} — {e}")
            continue

        try:
            text = extract(data, os.path.splitext(name)[1])
        except NeedsOCR as e:
            # Скан остается в базе как известный, но неразобранный документ.
            manifest.mark_skipped(uri, f"needs_ocr: {e}")
            counters["skipped"] += 1
            continue
        except Unsupported as e:
            manifest.mark_skipped(uri, str(e))
            counters["skipped"] += 1
            continue
        except Exception as e:
            manifest.mark_failed(uri, f"extract: {e}")
            counters["failed"] += 1
            log(f"  ошибка извлечения: {name} — {e}")
            continue

        digest = content_hash(text)
        if digest == row["indexed_hash"]:
            # Файл переписали, но содержимое то же — вектора не пересчитываем.
            manifest.mark_unchanged_indexed(uri, digest)
            counters["unchanged"] += 1
            continue

        chunks = chunk(text, config.CHUNK_CHARS, config.CHUNK_OVERLAP)
        if not chunks:
            manifest.mark_skipped(uri, "пустой текст после извлечения")
            counters["skipped"] += 1
            continue

        try:
            vectors = embedder.embed(chunks, task="retrieval.passage")
        except BudgetExhausted as e:
            log(f"[бюджет] остановка: {e}. Остаток очереди переносится.")
            break
        except Exception as e:
            manifest.mark_failed(uri, f"embed: {e}")
            counters["failed"] += 1
            log(f"  ошибка векторизации: {name} — {e}")
            continue

        store.delete_document(uri)
        store.upsert_chunks(uri, chunks, vectors,
                            {"source": conn_id, "connection_id": conn_id})
        manifest.mark_indexed(uri, digest, len(chunks), len(text))
        counters["indexed"] += 1
        log(f"  проиндексирован: {name} ({len(chunks)} фрагм.)")

    return counters


def run(limit: int = None, log=print) -> dict:
    limit = limit or config.DAILY_DOCS
    manifest = Manifest(config.MANIFEST_PATH)
    registry = ConnectionRegistry(config.CONNECTIONS_PATH)
    store = Store()
    store.ensure_collection()

    bootstrap_env_sources(registry, log=log)

    run_id = manifest.start_run(note=f"limit={limit}")
    crawl_counters = crawl(manifest, registry, log=log)

    with Embedder(budget_tokens=config.RUN_TOKEN_BUDGET) as embedder:
        batch_counters = process_batch(manifest, registry, store, embedder, limit, log=log)
        spent = embedder.spent_tokens

    manifest.finish_run(
        run_id,
        discovered=crawl_counters["discovered"],
        indexed=batch_counters["indexed"],
        skipped=batch_counters["skipped"],
        failed=batch_counters["failed"],
        embed_tokens=spent,
    )

    result = {**crawl_counters, **batch_counters, "embed_tokens": spent}
    forecast = manifest.forecast(limit)
    manifest.close()
    registry.close()

    log("")
    log(f"[итог] проиндексировано {result['indexed']}, пропущено {result['skipped']}, "
        f"ошибок {result['failed']}, токенов потрачено {spent}")
    if forecast.get("days_left"):
        log(f"[прогноз] в очереди {forecast['pending']} документов — "
            f"около {forecast['days_left']} дней при {limit} в сутки "
            f"(~{forecast['approx_months_left']} мес.)")
    return result
