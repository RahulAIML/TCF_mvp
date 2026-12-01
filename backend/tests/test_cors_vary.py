"""A no-Origin load (the <audio> player) must never be reused for a CORS request (HEAD download check)."""


def test_audio_without_origin_still_varies_on_origin(client):
  r = client.get("/audio/does-not-exist.mp3")
  assert "origin" in r.headers.get("vary", "").lower()


def test_unlisted_origin_gets_vary_but_no_acao(client):
  r = client.get("/api/health", headers={"Origin": "https://evil.example"})
  assert "access-control-allow-origin" not in r.headers
  assert "origin" in r.headers.get("vary", "").lower()


def test_allowed_origin_may_use_head(client):
  origin = "https://tcf-trainer.onrender.com"
  pre = client.options("/audio/x.mp3", headers={"Origin": origin, "Access-Control-Request-Method": "HEAD"})
  assert "HEAD" in pre.headers["access-control-allow-methods"]
