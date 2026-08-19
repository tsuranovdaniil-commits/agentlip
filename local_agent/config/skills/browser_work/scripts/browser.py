#!/usr/bin/env python3
"""Работа в браузере через службу автоматизации."""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

BROWSER_API_URL = os.environ.get("BROWSER_API_URL", "http://local_browser:8000").rstrip("/")


def request(method: str, path: str, payload: dict = None, timeout: int = 180):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        f"{BROWSER_API_URL}{path}", data=data,
        headers={"Content-Type": "application/json"}, method=method,
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}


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
        return None, f"нет связи со службой браузера ({BROWSER_API_URL}): {e}"


def fail(message: str) -> int:
    print(f"[ОШИБКА] {message}", file=sys.stderr)
    return 1


def cmd_open(args):
    result, err = call("POST", "/open", {"url": args.url, "profile": args.profile})
    if err:
        return fail(err)
    info = result.get("browser", {})
    print("Браузер открыт.")
    if info.get("url"):
        print(f"  страница: {info.get('title')} — {info.get('url')}")
    print(f"\nССЫЛКА ДЛЯ НАБЛЮДЕНИЯ (передай пользователю):\n  {result.get('novnc_url')}")
    print("\nЕсли нужен вход — пусть пользователь введет логин и пароль сам в этом окне.")
    return 0


def cmd_page(args):
    result, err = call("GET", "/page")
    if err:
        return fail(err)
    if not result.get("open"):
        print("Браузер не открыт. Сначала: browser.py open <адрес>")
        return 0
    print(f"Адрес:    {result.get('url')}")
    print(f"Заголовок: {result.get('title')}")
    print("\n--- видимый текст страницы ---")
    print(result.get("text_preview", "")[: args.chars])
    return 0


def cmd_shot(args):
    result, err = call("POST", "/screenshot")
    if err:
        return fail(err)
    print(f"Снимок сделан: {result.get('screenshot')}")
    print(f"  посмотреть: {BROWSER_API_URL}{result.get('url')}")
    return 0


def cmd_steps(args):
    try:
        steps = json.loads(args.steps)
    except json.JSONDecodeError as e:
        return fail(f"шаги должны быть корректным JSON-списком: {e}")
    if not isinstance(steps, list):
        return fail("шаги должны быть списком")

    result, err = call("POST", "/run/steps", {
        "steps": steps, "profile": args.profile,
        "require_confirmation": not args.no_confirm,
    })
    if err:
        return fail(err)
    print("Запущено. Наблюдать:", result.get("novnc_url"))
    print("Состояние: browser.py state")
    return 0


def cmd_state(args):
    result, err = call("GET", "/run")
    if err:
        return fail(err)

    state = result.get("state")
    if state == "idle":
        print("Сейчас ничего не выполняется.")
        return 0

    print(f"Состояние: {state}   шаг {result.get('step')} из {result.get('steps_total')}")
    if state == "waiting":
        print(f"\nТРЕБУЕТСЯ ДЕЙСТВИЕ ПОЛЬЗОВАТЕЛЯ:\n  {result.get('waiting_message')}")
        print("\nПосле того как пользователь подтвердит: browser.py continue")

    for entry in result.get("log", [])[-8:]:
        mark = "OK " if entry["status"] == "ok" else "СБОЙ"
        print(f"  [{mark}] {entry['action']}: {entry.get('detail') or entry.get('description')}")

    extracted = result.get("extracted") or {}
    if extracted:
        print("\n--- извлеченные сведения ---")
        print(json.dumps(extracted, ensure_ascii=False, indent=2)[:3000])

    res = result.get("result") or {}
    if res.get("error"):
        print(f"\nОшибка: {res['error']}")
    return 0


def cmd_continue(args):
    result, err = call("POST", "/run/resume", {"approved": not args.reject})
    if err:
        return fail(err)
    print("Продолжено." if not args.reject else "Отклонено, прогон остановлен.")
    return 0


def cmd_abort(args):
    result, err = call("POST", "/run/abort")
    if err:
        return fail(err)
    print("Останавливаю.")
    return 0


def cmd_close(args):
    result, err = call("POST", "/close")
    if err:
        return fail(err)
    print("Браузер закрыт.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="browser", description="Работа в системах через браузер")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("open", help="открыть систему в браузере")
    p.add_argument("url", nargs="?", default="")
    p.add_argument("--profile", default="default")
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("page", help="что сейчас на странице")
    p.add_argument("--chars", type=int, default=3000)
    p.set_defaults(func=cmd_page)

    p = sub.add_parser("shot", help="снимок экрана")
    p.set_defaults(func=cmd_shot)

    p = sub.add_parser("steps", help="выполнить шаги (JSON-список)")
    p.add_argument("steps", type=str)
    p.add_argument("--profile", default="default")
    p.add_argument("--no-confirm", action="store_true",
                   help="без остановок перед действиями (только для чтения!)")
    p.set_defaults(func=cmd_steps)

    p = sub.add_parser("state", help="ход выполнения")
    p.set_defaults(func=cmd_state)

    p = sub.add_parser("continue", help="продолжить после остановки")
    p.add_argument("--reject", action="store_true", help="отклонить и остановить")
    p.set_defaults(func=cmd_continue)

    p = sub.add_parser("abort", help="остановить выполнение")
    p.set_defaults(func=cmd_abort)

    p = sub.add_parser("close", help="закрыть браузер")
    p.set_defaults(func=cmd_close)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
