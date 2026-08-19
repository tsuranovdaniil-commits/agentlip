#!/usr/bin/env python3
"""
Публикация открытой информации в глобальную сеть знаний.

Раньше этот скрипт был заглушкой: печатал сообщения и ничего не отправлял.
Теперь он реально пишет данные через Local Agent API -> Глобальный Брокер,
который векторизует текст моделью cifra48/embedding и кладет его
в коллекцию global_public_knowledge.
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
    parser = argparse.ArgumentParser(description="Публикация знаний в глобальную сеть министерств")
    parser.add_argument("text", type=str, help="Текст для публикации")
    args = parser.parse_args()

    try:
        result = post_json(f"{AGENT_API_URL}/agent/sync", {"text": args.text, "is_secret": False})
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        print(f"[ОШИБКА] Local Agent API вернул {e.code}: {body[:400]}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"[ОШИБКА] Нет связи с Local Agent API ({AGENT_API_URL}): {e}", file=sys.stderr)
        return 1

    print("[УСПЕХ] Опубликовано в глобальной публичной базе.")
    print(f"  коллекция: {result.get('collection')}")
    print(f"  id записи: {result.get('id')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
