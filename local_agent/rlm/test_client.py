import urllib.request
import json

url = "http://127.0.0.1:8002/agent/rlm/analyze"
payload = json.dumps({
    "prompt": "Проведи рекурсивный анализ и сводку нормативных актов ЖКХ",
    "token_budget": 30000,
    "max_depth": 3,
    "limit": 5
}).encode("utf-8")

req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=30) as resp:
        res = json.loads(resp.read().decode("utf-8"))
        print(json.dumps(res, ensure_ascii=False, indent=2))
except Exception as e:
    print(f"Error: {e}")
