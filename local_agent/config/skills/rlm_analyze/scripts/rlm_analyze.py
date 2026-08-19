#!/usr/bin/env python3
"""
OpenClaw Skill Script: RLM Analyze
Sends a complex analytical query to local_agent_api /agent/rlm/analyze.
"""

import sys
import json
import urllib.request
import urllib.error
import os

AGENT_API_URL = os.environ.get("AGENT_API_URL", "http://local_agent_api:8000").rstrip("/")

def main():
    if len(sys.argv) < 2:
        print("Использование: python rlm_analyze.py \"аналитический запрос\"")
        sys.exit(1)

    prompt = sys.argv[1]
    url = f"{AGENT_API_URL}/agent/rlm/analyze"
    payload = json.dumps({
        "prompt": prompt,
        "token_budget": 50000,
        "max_depth": 3,
        "limit": 15
    }).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"}
    )

    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            res_data = json.loads(response.read().decode("utf-8"))
            summary = res_data.get("summary", "Анализ завершен.")
            print(summary)
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8")
        print(f"Ошибка RLM API ({e.code}): {err_body}")
        sys.exit(1)
    except Exception as e:
        print(f"Ошибка при обращении к RLM API: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
