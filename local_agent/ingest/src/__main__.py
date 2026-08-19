"""CLI модуля ингеста. Служба поднимается командой serve."""
import argparse
import json
import os
import sys

from . import config, connectors, pipeline
from .connections import ConnectionRegistry
from .embeddings import Embedder
from .manifest import Manifest
from .store import Store


def cmd_serve(args):
    import uvicorn

    uvicorn.run("ingest.api:app", host="0.0.0.0", port=args.port, log_level="info")
    return 0


def cmd_run(args):
    pipeline.run(limit=args.limit)
    return 0


def cmd_crawl(args):
    manifest = Manifest(config.MANIFEST_PATH)
    registry = ConnectionRegistry(config.CONNECTIONS_PATH)
    pipeline.bootstrap_env_sources(registry)
    pipeline.crawl(manifest, registry)
    print(json.dumps(manifest.forecast(config.DAILY_DOCS), ensure_ascii=False, indent=2))
    manifest.close()
    registry.close()
    return 0


def cmd_status(args):
    manifest = Manifest(config.MANIFEST_PATH)
    stats = manifest.stats()
    forecast = manifest.forecast(config.DAILY_DOCS)

    print("=== Охват корпуса ===")
    print(f"  документов известно: {stats['total_documents']}")
    print(f"  проиндексировано:    {stats['indexed']} ({stats['coverage_percent']}%)")
    print(f"  в очереди:           {stats['pending']}")
    print(f"  фрагментов в базе:   {stats['total_chunks']}")
    print(f"  по статусам:         {stats['by_status']}")
    if forecast.get("days_left"):
        print(f"\n  при {forecast['daily_docs']} док./сутки очередь разберется "
              f"за ~{forecast['days_left']} дн. (~{forecast['approx_months_left']} мес.)")

    print("\n=== Последние прогоны ===")
    for r in manifest.recent_runs():
        print(f"  #{r['id']} {r['started_at']} -> проиндексировано {r['indexed']}, "
              f"пропущено {r['skipped']}, ошибок {r['failed']}, токенов {r['embed_tokens']}")

    try:
        print(f"\n  точек в Qdrant: {Store().count()}")
    except Exception as e:
        print(f"\n  Qdrant недоступен: {e}")

    manifest.close()
    return 0


def cmd_search(args):
    """Проверочный поиск по локальной базе документов."""
    store = Store()
    with Embedder() as embedder:
        vector = embedder.embed([args.query], task="retrieval.query")[0]
    hits = store.search(vector, limit=args.limit)

    if not hits:
        print("Ничего не найдено.")
        return 0
    for i, h in enumerate(hits, 1):
        p = h.payload or {}
        print(f"{i}. [{round(h.score, 4)}] {p.get('path')} (фрагмент {p.get('chunk_index')})")
        print(f"   {(p.get('text') or '')[:200]}...")
    return 0


# --- подключения -----------------------------------------------------------

def cmd_conn_list(args):
    reg = ConnectionRegistry(config.CONNECTIONS_PATH)
    items = reg.list()
    reg.close()
    if not items:
        print("Подключений нет.")
        return 0
    for c in items:
        mark = "включено" if c["enabled"] else "выключено"
        print(f"[{c['status']:<7}] {c['id']:<28} {c['title']}")
        print(f"            тип={c['type']} {mark} файлов={c['files_seen']}")
        if c["last_error"]:
            print(f"            ошибка: {c['last_error']}")
    return 0


def cmd_conn_detect(args):
    print(json.dumps(connectors.detect(args.raw), ensure_ascii=False, indent=2))
    return 0


def cmd_conn_add(args):
    parsed = connectors.detect(args.raw)
    if not parsed.get("type"):
        print(f"[ОШИБКА] {parsed.get('need')}", file=sys.stderr)
        return 1

    cfg = dict(parsed["config"])
    if args.username:
        cfg["username"] = args.username
    if args.domain:
        cfg["domain"] = args.domain

    # Пароль не передается аргументом: он был бы виден в списке процессов.
    password = os.environ.get("INGEST_CONN_PASSWORD", "")
    if args.password_stdin:
        # Снимаем оба вида перевода строки: из Windows приходит CRLF, и
        # незамеченный \r превращается в часть пароля.
        password = sys.stdin.readline().rstrip("\r\n")

    reg = ConnectionRegistry(config.CONNECTIONS_PATH)
    conn_id = reg.add(title=args.title or parsed.get("human", args.raw),
                      type_=parsed["type"], config=cfg, password=password,
                      priority=args.priority)
    try:
        connector = connectors.build(parsed["type"], cfg, password)
        info = connector.test()
        reg.update_status(conn_id, "ok")
        print(f"[УСПЕХ] подключение «{conn_id}» заведено и проверено.")
        if info.get("sample"):
            print(f"  видно в папке: {', '.join(info['sample'])}")
    except Exception as e:
        reg.update_status(conn_id, "error", str(e))
        print(f"[ВНИМАНИЕ] подключение «{conn_id}» сохранено, но проверка не прошла:")
        print(f"  {e}")
    finally:
        reg.close()
    return 0


def cmd_conn_test(args):
    reg = ConnectionRegistry(config.CONNECTIONS_PATH)
    conn = reg.get(args.id)
    if conn is None:
        print(f"[ОШИБКА] подключение «{args.id}» не найдено", file=sys.stderr)
        reg.close()
        return 1
    try:
        connector = connectors.build(conn["type"], conn["config"], reg.password_of(args.id))
        info = connector.test()
        reg.update_status(args.id, "ok")
        print(f"[OK] доступ есть. Видно: {', '.join(info.get('sample', [])) or '(пусто)'}")
        code = 0
    except Exception as e:
        reg.update_status(args.id, "error", str(e))
        print(f"[ОШИБКА] {e}")
        code = 1
    reg.close()
    return code


def cmd_conn_remove(args):
    reg = ConnectionRegistry(config.CONNECTIONS_PATH)
    removed = reg.remove(args.id)
    reg.close()
    print("удалено" if removed else f"подключение «{args.id}» не найдено")
    return 0 if removed else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ingest", description="Изучение источников министерства")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="поднять HTTP-службу управления источниками")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.set_defaults(func=cmd_serve)

    p_run = sub.add_parser("run", help="обход источников и разбор дневной порции")
    p_run.add_argument("--limit", type=int, default=None,
                       help=f"сколько документов взять за прогон (по умолчанию {config.DAILY_DOCS})")
    p_run.set_defaults(func=cmd_run)

    p_crawl = sub.add_parser("crawl", help="только обход источников, без разбора")
    p_crawl.set_defaults(func=cmd_crawl)

    p_status = sub.add_parser("status", help="охват корпуса и история прогонов")
    p_status.set_defaults(func=cmd_status)

    p_search = sub.add_parser("search", help="проверочный поиск по локальной базе")
    p_search.add_argument("query", type=str)
    p_search.add_argument("--limit", type=int, default=5)
    p_search.set_defaults(func=cmd_search)

    p_conn = sub.add_parser("connections", help="управление подключенными источниками")
    conn_sub = p_conn.add_subparsers(dest="conn_command", required=True)

    c_list = conn_sub.add_parser("list", help="список подключений")
    c_list.set_defaults(func=cmd_conn_list)

    c_detect = conn_sub.add_parser("detect", help="разобрать адрес, названный пользователем")
    c_detect.add_argument("raw", type=str)
    c_detect.set_defaults(func=cmd_conn_detect)

    c_add = conn_sub.add_parser("add", help="завести источник")
    c_add.add_argument("raw", type=str, help=r"путь: \\сервер\ресурс или /mnt/папка")
    c_add.add_argument("--title", type=str, default="")
    c_add.add_argument("--username", type=str, default="")
    c_add.add_argument("--domain", type=str, default="")
    c_add.add_argument("--priority", type=int, default=0)
    c_add.add_argument("--password-stdin", action="store_true",
                       help="прочитать пароль из stdin (не виден в списке процессов)")
    c_add.set_defaults(func=cmd_conn_add)

    c_test = conn_sub.add_parser("test", help="проверить доступ")
    c_test.add_argument("id", type=str)
    c_test.set_defaults(func=cmd_conn_test)

    c_remove = conn_sub.add_parser("remove", help="удалить подключение")
    c_remove.add_argument("id", type=str)
    c_remove.set_defaults(func=cmd_conn_remove)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
