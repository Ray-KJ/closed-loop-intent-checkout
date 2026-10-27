"""Read-only live checks; run via make smoke inside the Core container."""

import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import psycopg


def get(url):
    with urlopen(url, timeout=10) as response:
        return response.read()


assert json.loads(get("http://127.0.0.1:8000/health")) == {
    "status": "ok", "database": "reachable"
}
with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=3) as connection:
    assert connection.execute(
        "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
    ).fetchone()
print("Core: database reachable; pgvector installed")

llm_url = os.environ["LLM_SERVICE_URL"]
llm_health = json.loads(get(llm_url + "/health"))
assert llm_health["status"] == "ok" and llm_health["service"] == "llm"
assert isinstance(llm_health["provider_configured"], bool)
assert llm_health["capabilities"] == ["parse", "judge"]
assert isinstance(llm_health["model"], str) and llm_health["model"]
if not llm_health["provider_configured"]:
    assert llm_health["model"] == "not_configured"
# Missing parse input is rejected before a model call; smoke never uses provider quota.
for path, expected_status in (("/parse", 422), ("/agent/step", 501), ("/judge", 422)):
    try:
        urlopen(Request(
            llm_url + path, data=b"{}", headers={"Content-Type": "application/json"}
        ), timeout=10)
    except HTTPError as error:
        assert error.code == expected_status
    else:
        raise AssertionError(f"Invalid or unimplemented LLM request succeeded at {path}")
print("LLM: live; parse/judge input validation active; agent still unavailable")

assert b'id="root"' in get("http://frontend:5173")
assert json.loads(get("http://frontend:5173/api/health"))["database"] == "reachable"
print("Frontend: reachable; /api proxy reaches Core")
