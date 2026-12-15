"""فحص اتصال الذكاء الاصطناعي. شغّله:  python check_ai.py  (مش بيطبع المفتاح)."""
from pathlib import Path

import httpx

import ai

folder = Path(__file__).parent
env_file = folder / ".env"
print("Folder:", folder)

if not env_file.exists():
    wrong = [p.name for p in folder.glob("*env*")]
    print("PROBLEM: no .env file in this folder. Files with 'env' in the name:", wrong or "none")
    raise SystemExit

env = {}
for line in env_file.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip("\"'")

key = env.get("LLM_API_KEY", "")
base = env.get("LLM_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta/openai/"
model = env.get("LLM_MODEL") or "gemini-3.8-flash"

if not key or not key.isascii() or " " in key:
    print("PROBLEM: LLM_API_KEY is empty or still has the placeholder text. Paste your real key in .env")
    raise SystemExit

print(f"Key found ({len(key)} characters). Model: {model}")
try:
    ai.ask(key, base, model, [{"role": "user", "content": "Say OK"}])
    print("SUCCESS: AI works. Now restart the server: python main.py")
except httpx.HTTPStatusError as error:
    print("PROBLEM: HTTP", error.response.status_code)
    print(error.response.text.replace(key, "***")[:600])
    try:
        print("Models for your key:", ai.list_models(key, base))
    except httpx.HTTPError:
        pass
except httpx.HTTPError as error:
    print("PROBLEM: could not connect (internet / VPN / firewall):", type(error).__name__, str(error).replace(key, "***"))
