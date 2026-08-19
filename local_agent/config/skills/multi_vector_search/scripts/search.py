#!/usr/bin/env python3
"""
Федеративный поиск через Local Agent API.

Агент не ходит в Qdrant напрямую: Local Agent API сам подставляет
MINISTRY_ID и обращается к Глобальному Брокеру, который ищет
одновременно в публичной базе и в секретной коллекции министерства.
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


def print_hits(title: str, hits: list) -> None:
    print(f"\n=== {title} ===")
    if not hits:
        print("  (ничего не найдено)")
        return
    for i, hit in enumerate(hits, 1):
        owner = hit.get("owner") or "неизвестно"
        print(f"  {i}. [релевантность {hit.get('score')}] источник: {owner}")
        print(f"     {hit.get('text')}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Федеративный поиск по сети знаний министерств")
    parser.add_argument("query", type=str, help="Поисковый запрос")
    args = parser.parse_args()

    try:
        result = post_json(f"{AGENT_API_URL}/agent/search", {"query": args.query})
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        print(f"[ОШИБКА] Local Agent API вернул {e.code}: {body[:400]}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"[ОШИБКА] Нет связи с Local Agent API ({AGENT_API_URL}): {e}", file=sys.stderr)
        return 1

    print(f"Запрос: {args.query}")
    print_hits("Публичная база (все министерства)", result.get("public_knowledge", []))
    print_hits("Своя секретная база", result.get("own_secret_knowledge", []))
    return 0


if __name__ == "__main__":
    sys.exit(main())
