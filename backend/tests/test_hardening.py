"""Round-2 hardening: closed docs and stats, real email addresses at signup, input caps, no blocking handlers."""
import inspect
import time

import pytest

from routers import mcp_routes


def test_docs_and_schema_are_closed_by_default(client):
  for path in ("/docs", "/redoc", "/openapi.json"):
    assert client.get(path).status_code == 404, path


def test_pregen_stats_needs_the_admin_token(client, monkeypatch):
  monkeypatch.delenv("EXPOSE_PREGEN_STATS", raising=False)
  monkeypatch.setenv("ADMIN_TOKEN", "s3cret-admin")
  assert client.get("/api/pregen/stats").status_code == 404
  assert client.get("/api/pregen/stats", headers={"X-Admin-Token": "wrong"}).status_code == 404
  ok = client.get("/api/pregen/stats", headers={"X-Admin-Token": "s3cret-admin"})
  assert ok.status_code == 200 and isinstance(ok.json(), dict)


def test_pregen_stats_stays_closed_when_no_admin_token_is_configured(client, monkeypatch):
  monkeypatch.delenv("EXPOSE_PREGEN_STATS", raising=False)
  monkeypatch.delenv("ADMIN_TOKEN", raising=False)
  assert client.get("/api/pregen/stats").status_code == 404
  assert client.get("/api/pregen/stats", headers={"X-Admin-Token": ""}).status_code == 404


def test_pregen_stats_can_be_opened_by_flag(client, monkeypatch):
  monkeypatch.setenv("EXPOSE_PREGEN_STATS", "1")
  assert client.get("/api/pregen/stats").status_code == 200


@pytest.mark.parametrize("email", ["not-an-email", "a@b", "two@@example.com", "spaces in@example.com", "@example.com"])
def test_signup_rejects_things_that_are_not_email_addresses(client, email):
  r = client.post("/signup", json={"email": email, "password": "password123"})
  assert r.status_code == 422


def test_signup_accepts_a_real_address_and_stores_it_lowercase(client):
  email = f"New.User{time.time_ns()}@Example.com"
  r = client.post("/signup", json={"email": email, "password": "password123", "name": "N"})
  assert r.status_code == 200
  assert r.json()["user"]["email"] == email.lower()


def test_login_still_accepts_older_accounts_with_unusual_addresses(client):
  # Accounts created before signup validated emails must not be locked out: this is a 401, not a 422.
  r = client.post("/login", json={"email": "olduser@localhost", "password": "password123"})
  assert r.status_code == 401
  assert client.post("/login", json={"email": "no-at-sign", "password": "password123"}).status_code == 422


@pytest.mark.parametrize("path,body", [
  ("/explain-text", {"text": "x" * 4001}),
  ("/explain-text/stream", {"text": "x" * 4001}),
  ("/learn/analyze", {"text": "x" * 30001}),
  ("/translate", {"text": "x" * 8001}),
  ("/translate/stream", {"text": "x" * 8001}),
  ("/word-meaning", {"word": "x" * 121}),
  ("/api/ai/chat", {"message": "x" * 8001}),
  ("/tcf/writing/assistant", {"message": "x" * 8001, "action": "grammar"}),
])
def test_oversized_inputs_are_refused_before_any_model_call(client, path, body):
  assert client.post(path, json=body).status_code == 422, path


def test_normal_sized_inputs_still_validate():
  from schemas import ExplainTextRequest, LearnAnalyzeRequest, TcfWritingAssistantRequest
  ExplainTextRequest(text="x" * 4000)
  LearnAnalyzeRequest(text="x" * 30000)
  TcfWritingAssistantRequest(message="x" * 8000, action="grammar")


def test_mcp_handlers_that_touch_the_database_do_not_run_on_the_event_loop():
  for handler in (mcp_routes.list_tokens, mcp_routes.create_token, mcp_routes.revoke_token, mcp_routes.mcp_info, mcp_routes.mcp_audio):
    assert not inspect.iscoroutinefunction(handler), handler.__name__
  source = inspect.getsource(mcp_routes._mcp_post)
  assert "run_in_threadpool(mcp_tokens.find_token" in source and "run_in_threadpool(mcp_tokens.touch" in source
