#!/usr/bin/env python3
"""Создание и запуск RPA-сценариев для ведомственных систем."""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

BROWSER_API_URL = os.environ.get("BROWSER_API_URL", "http://local_browser:8000").rstrip("/")

# Пояснения к действиям — их агент пересказывает пользователю обычными словами.
ACTION_HUMAN = {
    "goto": "открыть страницу",
    "fill": "заполнить поле",
    "select": "выбрать значение",
    "click": "нажать",
    "submit": "ОТПРАВИТЬ ФОРМУ",
    "upload": "приложить файл",
    "wait_for": "дождаться элемента",
    "wait_ms": "подождать",
    "extract": "забрать значение",
    "screenshot": "сделать снимок",
    "wait_for_user": "дождаться пользователя",
    "confirm": "спросить подтверждение",
    "press": "нажать клавишу",
}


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


def describe_steps(steps: list) -> None:
    for i, step in enumerate(steps, 1):
        action = step.get("action")
        human = ACTION_HUMAN.get(action, action)
        desc = step.get("description") or ""
        target = step.get("url") or step.get("selector") or step.get("name") or ""
        value = step.get("value")
        line = f"  {i}. {human}"
        if desc:
            line += f" — {desc}"
        elif target:
            line += f" — {target}"
        if value is not None:
            line += f"   значение: {value}"
        print(line)


def cmd_list(args):
    result, err = call("GET", "/scripts")
    if err:
        return fail(err)
    items = result.get("scripts", [])
    if not items:
        print("Сценариев пока нет.")
        return 0
    for s in items:
        print(f"• {s['title']}   [{s['id']}]")
        if s.get("system"):
            print(f"  система: {s['system']}")
        print(f"  шагов: {s['steps_count']}   запусков: {s['runs']}"
              f"   последний: {s.get('last_run_at') or 'не запускался'}")
    return 0


def cmd_show(args):
    result, err = call("GET", f"/scripts/{args.id}")
    if err:
        return fail(err)
    print(f"Сценарий: {result['title']}")
    if result.get("system"):
        print(f"Система:  {result['system']}")
    if result.get("description"):
        print(f"Описание: {result['description']}")
    if result.get("params"):
        print(f"Требует данных: {', '.join(result['params'])}")
    print("\nЧто он делает:")
    describe_steps(result["steps"])
    return 0


def cmd_save(args):
    try:
        steps = json.loads(args.steps)
    except json.JSONDecodeError as e:
        return fail(f"шаги должны быть корректным JSON-списком: {e}")

    params = [p.strip() for p in (args.params or "").split(",") if p.strip()]
    result, err = call("POST", "/scripts", {
        "title": args.title, "steps": steps, "system": args.system,
        "description": args.description, "params": params, "script_id": args.id,
    })
    if err:
        return fail(err)
    script = result["script"]
    print(f"Сценарий сохранен: {script['title']}   [{script['id']}]")
    print("\nЧто он будет делать:")
    describe_steps(script["steps"])
    if script.get("params"):
        print(f"\nПри запуске потребуется указать: {', '.join(script['params'])}")
    print("\nПОКАЖИ ЭТО ПОЛЬЗОВАТЕЛЮ и получи согласие до первого запуска.")
    return 0


def cmd_run(args):
    values = {}
    for pair in args.set or []:
        if "=" not in pair:
            return fail(f"параметр «{pair}» должен быть в виде ключ=значение")
        key, _, value = pair.partition("=")
        values[key.strip()] = value

    result, err = call("POST", f"/scripts/{args.id}/run", {
        "params": values, "profile": args.profile,
        "require_confirmation": not args.no_confirm,
    })
    if err:
        return fail(err)
    print("Сценарий запущен.")
    print(f"\nССЫЛКА ДЛЯ НАБЛЮДЕНИЯ (передай пользователю):\n  {result.get('novnc_url')}")
    if args.no_confirm:
        print("\nВНИМАНИЕ: запуск без остановок на подтверждение.")
    else:
        print("\nПеред каждым изменением данных выполнение остановится и будет ждать.")
    print("Смотреть ход: rpa.py state")
    return 0


def cmd_state(args):
    result, err = call("GET", "/run")
    if err:
        return fail(err)

    state = result.get("state")
    if state == "idle":
        print("Сейчас ничего не выполняется.")
        return 0

    print(f"Сценарий: {result.get('title')}")
    print(f"Состояние: {state}   шаг {result.get('step')} из {result.get('steps_total')}")

    if state == "waiting":
        print(f"\n>>> ОСТАНОВКА. Требуется решение пользователя:")
        print(f"    {result.get('waiting_message')}")
        print("\n    Спроси пользователя и затем:")
        print("      rpa.py continue           — если согласен")
        print("      rpa.py continue --reject  — если нет")

    for entry in result.get("log", [])[-10:]:
        mark = "OK  " if entry["status"] == "ok" else "СБОЙ"
        print(f"  [{mark}] {entry.get('detail') or entry.get('description') or entry['action']}")

    extracted = result.get("extracted") or {}
    if extracted:
        print("\n--- извлеченные сведения ---")
        print(json.dumps(extracted, ensure_ascii=False, indent=2)[:2000])

    res = result.get("result") or {}
    if res.get("error"):
        print(f"\nОшибка: {res['error']}")
        if res.get("error_screenshot"):
            print(f"Снимок в момент сбоя: {BROWSER_API_URL}/screenshots/{res['error_screenshot']}")
    return 0


def cmd_continue(args):
    result, err = call("POST", "/run/resume", {"approved": not args.reject})
    if err:
        return fail(err)
    print("Отклонено, выполнение остановлено." if args.reject else "Продолжаю.")
    return 0


def cmd_remove(args):
    result, err = call("DELETE", f"/scripts/{args.id}")
    if err:
        return fail(err)
    print(f"Сценарий «{args.id}» удален.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rpa", description="RPA-сценарии для ведомственных систем")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("list", help="список сценариев")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("show", help="что делает сценарий")
    p.add_argument("id")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("save", help="создать или обновить сценарий")
    p.add_argument("--title", required=True)
    p.add_argument("--steps", required=True, help="JSON-список шагов")
    p.add_argument("--system", default="", help="название системы: ГИС ЖКХ и т.п.")
    p.add_argument("--description", default="")
    p.add_argument("--params", default="", help="через запятую: имена подстановок")
    p.add_argument("--id", default=None, help="обновить существующий сценарий")
    p.set_defaults(func=cmd_save)

    p = sub.add_parser("run", help="запустить сценарий")
    p.add_argument("id")
    p.add_argument("--set", action="append", help="ключ=значение (можно несколько раз)")
    p.add_argument("--profile", default="default")
    p.add_argument("--no-confirm", action="store_true",
                   help="без остановок — только с явного разрешения пользователя")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("state", help="ход выполнения")
    p.set_defaults(func=cmd_state)

    p = sub.add_parser("continue", help="продолжить после остановки")
    p.add_argument("--reject", action="store_true")
    p.set_defaults(func=cmd_continue)

    p = sub.add_parser("remove", help="удалить сценарий")
    p.add_argument("id")
    p.set_defaults(func=cmd_remove)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
