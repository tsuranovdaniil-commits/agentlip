#!/usr/bin/env python3
"""Поиск по локальной базе документов министерства через Local Agent API."""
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
    parser = argparse.ArgumentParser(description="Поиск по документам министерства")
    parser.add_argument("query", type=str, help="Поисковый запрос")
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()

    try:
        result = post_json(
            f"{AGENT_API_URL}/agent/docs/search",
            {"query": args.query, "limit": args.limit},
        )
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        print(f"[ОШИБКА] Local Agent API вернул {e.code}: {body[:400]}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"[ОШИБКА] Нет связи с Local Agent API ({AGENT_API_URL}): {e}", file=sys.stderr)
        return 1

    hits = result.get("results", [])
    if not hits:
        note = result.get("note", "")
        print(f"Ничего не найдено. {note}".strip())
        print("Документ может быть еще не разобран модулем изучения.")
        return 0

    print(f"Запрос: {args.query}\n")
    for i, h in enumerate(hits, 1):
        print(f"{i}. [релевантность {h.get('score')}] источник: {h.get('path')}")
        print(f"   {h.get('text')}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
