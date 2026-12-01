import asyncio
import os
import threading
import time
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi import HTTPException
from fastapi.responses import FileResponse, Response

import diagnostics
import memory_guard
import pregen_pool
from database import init_db
from routers.auth_routes import router as auth_router
from routers.dictionary import router as dictionary_router
from routers.passage_routes import router as passage_router
from routers.performance_routes import router as performance_router
from routers.learn_routes import router as learn_router
from routers.tcf_exam_routes import router as tcf_exam_router
from routers.tcf_listening_routes import router as tcf_listening_router
from routers.tcf_speaking_routes import router as tcf_speaking_router
from routers.tcf_writing_routes import router as tcf_writing_router
from routers.pronunciation_routes import router as pronunciation_router
from routers.ai_chat_routes import router as ai_chat_router
from routers.tts_routes import router as tts_router
from learner import LearnerMiddleware
from routers.mcp_routes import McpOpenCorsMiddleware, router as mcp_router

load_dotenv()
memory_guard.tune_allocator()
DB_INIT_TIMEOUT = float(os.getenv("DB_INIT_TIMEOUT", "45"))

def _flag(name: str) -> bool:
  return os.getenv(name, "0").strip().lower() in ("1", "true", "yes", "on")


# The interactive docs and the schema list every route and field: off in production unless EXPOSE_API_DOCS=1.
_DOCS_ON = _flag("EXPOSE_API_DOCS")
app = FastAPI(
  title="TCF Canada API",
  version="0.1.0",
  docs_url="/docs" if _DOCS_ON else None,
  redoc_url="/redoc" if _DOCS_ON else None,
  openapi_url="/openapi.json" if _DOCS_ON else None,
)

AUDIO_DIR = Path(__file__).resolve().parent / "data" / "audio"
AUDIO_DIR.mkdir(parents=True, exist_ok=True)


@app.api_route("/audio/{file_name}", methods=["GET", "HEAD"])
def serve_audio(file_name: str, request: Request, download: int = 0) -> Response:
  """Serve a stored recording. If this instance's disk lost the file, the database copy is used.

  HEAD answers whether the file exists without reading it; `?download=1` makes the browser save it.
  """
  import audio_store
  missing = HTTPException(status_code=404, detail="This audio is no longer on the server. Please generate it again.")
  clean = audio_store.safe_name(file_name)
  if clean is None:
    raise missing
  if request.method == "HEAD":
    if not audio_store.available(clean):
      raise missing
    return Response(status_code=200, media_type=audio_store._mime_for(clean), headers={"Cache-Control": "no-store"})
  headers = {"Cache-Control": "public, max-age=86400"}
  if download:
    headers["Content-Disposition"] = f'attachment; filename="{clean}"'
  local = audio_store.ensure_local(clean)
  if local is not None:
    # Streamed from disk in small blocks (and seekable): a 20 MB recording costs almost no memory.
    return FileResponse(local[0], media_type=local[1], headers=headers)
  loaded = audio_store.load(clean)
  if loaded is None:
    raise missing
  data, mime = loaded
  return Response(content=data, media_type=mime, headers=headers)

configured_origins = [
  origin.strip()
  for origin in os.getenv(
    "FRONTEND_ORIGIN",
    "http://localhost:3000,http://localhost:3001,http://127.0.0.1:3000"
  ).split(",")
  if origin.strip()
]
frontend_origins = sorted(
  set(configured_origins).union({
    "https://tcf-trainer.onrender.com",
    "http://localhost:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3000",
  })
)
_ALLOWED_ORIGINS = set(frontend_origins)
_CORS_ALLOW_HEADERS = "Authorization, Content-Type, X-Learner-Id, Accept"


def _cors_headers(scope) -> list[tuple[bytes, bytes]]:
  """Headers for the browser. /mcp stays open; the site only trusts its own origin."""
  path = scope.get("path") or ""
  if path == "/mcp" or path.startswith("/mcp/"):
    return [
      (b"access-control-allow-origin", b"*"),
      (b"access-control-allow-methods", b"GET, POST, OPTIONS"),
      (b"access-control-allow-headers", b"Authorization, Content-Type, Accept, Mcp-Protocol-Version, Mcp-Session-Id, Last-Event-ID"),
      (b"access-control-max-age", b"86400"),
    ]
  headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
  origin = headers.get("origin", "")
  if origin not in _ALLOWED_ORIGINS:
    # Always vary on Origin: a no-Origin response (e.g. an <audio> load) must not be reused for a CORS request.
    return [(b"vary", b"Origin")]
  return [
    (b"access-control-allow-origin", origin.encode("latin-1")),
    (b"access-control-allow-credentials", b"true"),
    (b"access-control-allow-methods", b"GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS"),
    (b"access-control-allow-headers", _CORS_ALLOW_HEADERS.encode("latin-1")),
    (b"access-control-max-age", b"86400"),
    (b"vary", b"Origin"),
  ]


class EnsureCorsMiddleware:
  """Outermost middleware. Every response, including errors, carries CORS, and OPTIONS never reaches the app."""

  def __init__(self, app):
    self.app = app

  async def __call__(self, scope, receive, send):
    if scope.get("type") != "http":
      await self.app(scope, receive, send)
      return
    extra = _cors_headers(scope)
    if scope.get("method") == "OPTIONS":
      await send({"type": "http.response.start", "status": 204, "headers": extra})
      await send({"type": "http.response.body", "body": b""})
      return

    async def send_with_cors(message):
      if message["type"] == "http.response.start" and extra:
        existing = list(message.get("headers") or [])
        names = {name.lower() for name, _value in existing}
        message["headers"] = existing + [item for item in extra if item[0] not in names]
      await send(message)

    try:
      await self.app(scope, receive, send_with_cors)
    except Exception:
      import logging
      logging.getLogger("tcf").exception("Unhandled error")
      body = b'{"detail":"The service is temporarily unavailable. Please try again."}'
      headers = [(b"content-type", b"application/json")] + extra
      await send({"type": "http.response.start", "status": 500, "headers": headers})
      await send({"type": "http.response.body", "body": body})


# Learner first (innermost), then the MCP exception, then CORS so it wraps errors and preflight.
app.add_middleware(LearnerMiddleware)
app.add_middleware(McpOpenCorsMiddleware)
app.add_middleware(
  CORSMiddleware,
  allow_origins=frontend_origins,
  allow_credentials=True,
  allow_methods=["*"],
  allow_headers=["Authorization", "Content-Type", "X-Learner-Id", "Accept"],
)
app.add_middleware(EnsureCorsMiddleware)

app.include_router(dictionary_router)
app.include_router(passage_router)
app.include_router(performance_router)
app.include_router(auth_router)
app.include_router(learn_router)
app.include_router(tcf_exam_router)
app.include_router(tcf_listening_router)
app.include_router(tcf_writing_router)
app.include_router(tcf_speaking_router)
app.include_router(pronunciation_router)
app.include_router(ai_chat_router)
app.include_router(tts_router)
app.include_router(mcp_router)


def _warm_in_background() -> None:
  """Fill pools after the process is already accepting health checks, so warmup cannot fail the deploy."""
  time.sleep(float(os.getenv("PREGEN_WARM_DELAY_SECONDS", "3")))
  try:
    pregen_pool.warm_all()
  except Exception:
    import logging
    logging.getLogger("tcf").exception("Background pool warm-up failed")


@app.on_event("startup")
async def on_startup() -> None:
  # init_db talks to Postgres. Do it off the event loop, and never let it keep the port closed: if it is still
  # running after DB_INIT_TIMEOUT seconds, start serving anyway and let it finish in the background.
  loop = asyncio.get_running_loop()
  began = time.time()
  print("[boot] database setup starting", flush=True)
  init = loop.run_in_executor(None, init_db)

  def _report(done: "asyncio.Future") -> None:
    error = done.exception() if not done.cancelled() else None
    if error is not None:
      print(f"[db] init_db failed: {error!r}", flush=True)
    else:
      print(f"[boot] database setup finished in {time.time() - began:.1f}s", flush=True)

  init.add_done_callback(_report)
  try:
    await asyncio.wait_for(asyncio.shield(init), timeout=DB_INIT_TIMEOUT)
  except asyncio.TimeoutError:
    print(f"[db] init_db has not finished after {DB_INIT_TIMEOUT:.0f}s; serving anyway", flush=True)
  except Exception:  # noqa: BLE001 - already reported above; the health endpoints must still answer
    pass
  # Do not generate questions on the startup thread. A burst of model and ffmpeg work at boot
  # has been restarting the instance (instant 502s from the proxy).
  threading.Thread(target=_warm_in_background, name="pregen-warm", daemon=True).start()
  diagnostics.log_startup(_deploy_commit())
  diagnostics.start_memory_logger()
  memory_guard.start_watchdog()
  import audio_store
  audio_store.sweep_partials()
  # Stored questions made before the quality guards existed are marked used so nobody is served them.
  import pool_retire
  pool_retire.run_in_background()


@app.get("/api/pregen/stats")
def pregen_stats(request: Request) -> dict:
  """Pool sizes. Closed unless EXPOSE_PREGEN_STATS=1 or the request carries the ADMIN_TOKEN (X-Admin-Token)."""
  import hmac
  admin = os.getenv("ADMIN_TOKEN", "")
  supplied = request.headers.get("x-admin-token", "")
  allowed = _flag("EXPOSE_PREGEN_STATS") or bool(admin and hmac.compare_digest(admin.encode(), supplied.encode()))
  if not allowed:
    raise HTTPException(status_code=404, detail="Not found")
  return pregen_pool.all_stats()


def _deploy_commit() -> str:
  """Render sets RENDER_GIT_COMMIT. Local and other hosts fall back to dev."""
  return os.getenv("RENDER_GIT_COMMIT") or os.getenv("GIT_COMMIT") or "dev"


@app.get("/")
async def root() -> dict[str, str]:
  return {"status": "ok", "service": "tcf-backend", "commit": _deploy_commit()}


@app.get("/api/version")
async def version() -> dict:
  """No database and no provider. This must answer even when generation threads are all busy.

  uptime_seconds going back to a small number means the server restarted.
  """
  return {"service": "tcf-backend", "commit": _deploy_commit(), **diagnostics.snapshot()}


@app.get("/api/health")
@app.get("/healthz")
async def health() -> dict:
  """Liveness only. A provider call here can stall the only worker, so this handler never makes one."""
  return {"status": "ok", "service": "tcf-backend", "commit": _deploy_commit(), **diagnostics.snapshot()}
