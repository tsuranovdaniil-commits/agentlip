#!/usr/bin/env python3
"""
Запись документа в базу знаний министерства через Local Agent API.

Заменяет неработавший save_knowledge.json: OpenClaw не загружает голые
JSON-описания инструментов, навыком считается директория с SKILL.md.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

AGENT_API_URL = os.environ.get("AGENT_API_URL", "http://local_agent_api:8000").rstrip("/")


def post_json(url: str, payload: dict, timeout: int = 120) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Сохранение знаний в базу министерства")
    parser.add_argument("text", type=str, help="Текст документа или факта")
    parser.add_argument(
        "--secret",
        action="store_true",
        help="Сохранить в изолированную секретную коллекцию своего министерства",
    )
    args = parser.parse_args()

    try:
        result = post_json(
            f"{AGENT_API_URL}/agent/sync", {"text": args.text, "is_secret": args.secret}
        )
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        print(f"[ОШИБКА] Local Agent API вернул {e.code}: {body[:400]}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"[ОШИБКА] Нет связи с Local Agent API ({AGENT_API_URL}): {e}", file=sys.stderr)
        return 1

    scope = "СЕКРЕТНО (только свое министерство)" if args.secret else "ОТКРЫТО (вся сеть)"
    print(f"[УСПЕХ] Сохранено. Режим: {scope}")
    print(f"  коллекция: {result.get('collection')}")
    print(f"  id записи: {result.get('id')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
