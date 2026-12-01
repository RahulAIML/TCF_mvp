import time

import diagnostics


def test_snapshot_is_well_formed_even_without_memory_data(monkeypatch):
    monkeypatch.setattr(diagnostics, "_proc_kb", lambda field: None)
    snap = diagnostics.snapshot()
    assert isinstance(snap["uptime_seconds"], int) and snap["uptime_seconds"] >= 0
    assert snap["memory_mb"] is None and snap["memory_peak_mb"] is None
    assert snap["threads"] >= 1


def test_memory_is_reported_in_megabytes(monkeypatch):
    monkeypatch.setattr(diagnostics, "_proc_kb", lambda field: 262144 if field == "VmRSS" else 307200)
    snap = diagnostics.snapshot()
    assert snap["memory_mb"] == 256.0 and snap["memory_peak_mb"] == 300.0


def test_uptime_goes_back_to_zero_after_a_restart(monkeypatch):
    monkeypatch.setattr(diagnostics, "START_TIME", time.time() - 3600)
    assert diagnostics.snapshot()["uptime_seconds"] >= 3600
    monkeypatch.setattr(diagnostics, "START_TIME", time.time())
    assert diagnostics.snapshot()["uptime_seconds"] <= 1


def test_log_line_names_the_process_facts(monkeypatch):
    monkeypatch.setattr(diagnostics, "_proc_kb", lambda field: 204800)
    text = diagnostics.line()
    assert "rss=200.0MB" in text and "uptime=" in text and "threads=" in text


def test_startup_line_names_the_commit(capsys):
    diagnostics.log_startup("abc1234")
    assert "commit=abc1234" in capsys.readouterr().out


def test_endpoints_keep_their_fields_and_add_the_process_facts(client):
    for path in ("/api/version", "/api/health", "/healthz"):
        body = client.get(path).json()
        assert body["service"] == "tcf-backend" and "commit" in body
        assert {"uptime_seconds", "memory_mb", "memory_peak_mb", "threads"} <= set(body)
    assert client.get("/api/health").json()["status"] == "ok"
