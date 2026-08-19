#!/usr/bin/env python3
"""
Управление источниками документов через службу изучения.

Пароль читается только из stdin: аргумент командной строки виден в списке
процессов и попадает в журналы, а учетные данные к ведомственным ресурсам
попадать туда не должны.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

INGEST_API_URL = os.environ.get("INGEST_API_URL", "http://local_ingest:8000").rstrip("/")


def request(method: str, path: str, payload: dict = None, timeout: int = 180) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        f"{INGEST_API_URL}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}


def fail(message: str) -> int:
    print(f"[ОШИБКА] {message}", file=sys.stderr)
    return 1


def call(method: str, path: str, payload: dict = None):
    try:
        return request(method, path, payload), None
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            detail = json.loads(raw).get("detail", raw)
        except json.JSONDecodeError:
            detail = raw
        return None, str(detail)[:400]
    except Exception as e:
        return None, f"нет связи со службой изучения ({INGEST_API_URL}): {e}"


def cmd_detect(args):
    result, err = call("POST", "/connections/detect", {"raw": args.raw})
    if err:
        return fail(err)

    if not result.get("type"):
        print("Не удалось определить источник.")
        print(result.get("need", ""))
        return 0

    print(f"Тип источника: {result['type']}")
    print(f"Это {result.get('human', '')}")
    if result.get("needs_credentials"):
        print("Потребуются логин и пароль учетной записи с доступом на чтение.")
    else:
        print("Учетные данные не требуются.")
    return 0


def cmd_add(args):
    password = ""
    if args.password_stdin:
        # Снимаем оба вида перевода строки: из Windows приходит CRLF, и
        # незамеченный \r превращается в часть пароля.
        password = sys.stdin.readline().rstrip("\r\n")

    payload = {
        "title": args.title,
        "raw": args.raw,
        "username": args.username,
        "password": password,
        "domain": args.domain,
        "priority": args.priority,
    }
    result, err = call("POST", "/connections", payload)
    if err:
        return fail(err)

    conn = result["connection"]
    test = result["test"]

    if test.get("ok"):
        print(f"[УСПЕХ] Источник «{conn['title']}» подключен.")
        print(f"  идентификатор: {conn['id']}")
        sample = test.get("sample") or []
        if sample:
            print(f"  в папке видно: {', '.join(sample)}")
        else:
            print("  папка доступна, но пуста")
    else:
        print(f"[НЕ ПОДКЛЮЧИЛОСЬ] Источник «{conn['title']}» сохранен, но доступа пока нет.")
        print(f"  идентификатор: {conn['id']}")
        print(f"  причина: {test.get('error')}")
        print("  Когда доступ появится, проверьте снова: source.py test " + conn["id"])
    return 0


def cmd_list(args):
    result, err = call("GET", "/connections")
    if err:
        return fail(err)

    items = result.get("connections", [])
    if not items:
        print("Пока не подключено ни одного источника.")
        return 0

    for c in items:
        state = "работает" if c["status"] == "ok" else c["status"]
        onoff = "" if c["enabled"] else " (выключен)"
        print(f"• {c['title']}{onoff}")
        print(f"  идентификатор: {c['id']}   состояние: {state}   файлов: {c['files_seen']}")
        if c.get("last_error"):
            print(f"  проблема: {c['last_error']}")
    return 0


def cmd_test(args):
    result, err = call("POST", f"/connections/{args.id}/test")
    if err:
        return fail(err)
    test = result["test"]
    if test.get("ok"):
        sample = ", ".join(test.get("sample") or []) or "(папка пуста)"
        print(f"[OK] Доступ есть. В папке видно: {sample}")
        return 0
    print(f"[НЕТ ДОСТУПА] {test.get('error')}")
    return 0


def cmd_remove(args):
    result, err = call("DELETE", f"/connections/{args.id}")
    if err:
        return fail(err)
    print(f"Источник «{args.id}» отключен. Ранее разобранные документы остаются в базе.")
    return 0


def cmd_status(args):
    result, err = call("GET", "/status")
    if err:
        return fail(err)

    cov = result.get("coverage", {})
    fc = result.get("forecast", {})
    print("=== Состояние разбора ===")
    print(f"  документов известно: {cov.get('total_documents', 0)}")
    print(f"  разобрано:           {cov.get('indexed', 0)} ({cov.get('coverage_percent', 0)}%)")
    print(f"  в очереди:           {cov.get('pending', 0)}")
    if fc.get("days_left"):
        print(f"  при {fc['daily_docs']} док./сутки очередь разберется за "
              f"~{fc['days_left']} дн. (~{fc['approx_months_left']} мес.)")
    if result.get("running"):
        print("  сейчас идет разбор")
    return 0


def cmd_run(args):
    result, err = call("POST", "/run", {"limit": args.limit})
    if err:
        return fail(err)
    print(f"Разбор запущен, порция: {result.get('limit')} документов.")
    print("Ход работы можно посмотреть командой status.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="source", description="Источники документов")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("detect", help="разобрать адрес, названный пользователем")
    p.add_argument("raw", type=str)
    p.set_defaults(func=cmd_detect)

    p = sub.add_parser("add", help="подключить источник")
    p.add_argument("raw", type=str, help=r"адрес: \\сервер\ресурс или /mnt/папка")
    p.add_argument("--title", type=str, default="", help="как назвать источник для пользователя")
    p.add_argument("--username", type=str, default="")
    p.add_argument("--domain", type=str, default="")
    p.add_argument("--priority", type=int, default=0)
    p.add_argument("--password-stdin", action="store_true",
                   help="прочитать пароль из stdin (обязательно для сетевых папок)")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("list", help="список подключенных источников")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("test", help="перепроверить доступ")
    p.add_argument("id", type=str)
    p.set_defaults(func=cmd_test)

    p = sub.add_parser("remove", help="отключить источник")
    p.add_argument("id", type=str)
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("status", help="сколько разобрано и сколько осталось")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("run", help="запустить разбор порции документов")
    p.add_argument("--limit", type=int, default=None)
    p.set_defaults(func=cmd_run)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
