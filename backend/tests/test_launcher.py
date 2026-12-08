"""--open: the JARVIS window, and the UI's origin on a custom port."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from jarvis import launcher
from jarvis.main import create_app


def test_app_window_flags_never_grant_the_microphone(tmp_path):
    cmd = launcher.app_command("/usr/bin/chromium", "http://127.0.0.1:8765", tmp_path / "profile")
    assert cmd[1] == "--app=http://127.0.0.1:8765"
    assert f"--user-data-dir={tmp_path / 'profile'}" in cmd
    assert "--autoplay-policy=no-user-gesture-required" in cmd
    joined = " ".join(cmd)
    for flag in ("use-fake-ui-for-media-stream", "use-fake-device", "unsafely-treat", "disable-web-security"):
        assert flag not in joined


def test_without_edge_or_chrome_the_default_browser_opens(monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(launcher, "find_browser", lambda: None)
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    assert launcher.open_window("http://127.0.0.1:8765", tmp_path) == "default browser"
    assert opened == ["http://127.0.0.1:8765"]


def test_app_window_is_started_detached(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(launcher, "find_browser", lambda: "/opt/edge/msedge")
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    how = launcher.open_window("http://127.0.0.1:8765", tmp_path / "p")
    assert how == "app window (msedge)" and started[0][0] == "/opt/edge/msedge"
    assert (tmp_path / "p").is_dir()


def test_wait_until_up_polls_health():
    class Health(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/api/health" else 404)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert launcher.wait_until_up(f"http://127.0.0.1:{srv.server_port}", timeout=5)
    finally:
        srv.shutdown()
    assert not launcher.wait_until_up("http://127.0.0.1:9", timeout=0.5)


@pytest.mark.parametrize("port", [8765, 9123])
def test_the_ui_served_on_any_port_may_connect(settings, fake_client, port):
    settings = settings.model_copy(update={"port": port})
    with TestClient(create_app(settings, llm_client=fake_client)) as client:
        with client.websocket_connect("/ws", headers={"origin": f"http://127.0.0.1:{port}"}) as ws:
            assert ws.receive_json()["type"] == "hello"
        with pytest.raises(Exception):
            with client.websocket_connect("/ws", headers={"origin": "http://evil.example"}) as ws:
                ws.receive_json()


def test_run_accepts_open_flag(monkeypatch):
    import uvicorn

    from jarvis import main

    calls = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.setdefault("run", kw))
    monkeypatch.setattr(launcher, "open_when_ready", lambda url, profile: calls.setdefault("open", (url, profile)))
    monkeypatch.setattr(launcher, "wait_until_up", lambda url, timeout: False)
    main.run(["--open"])
    assert calls["open"][0].startswith("http://127.0.0.1:") and calls["open"][1].name == "browser-profile"
    calls.clear()
    main.run([])
    assert "open" not in calls and "run" in calls


def test_open_when_already_running_only_reopens_the_window(monkeypatch):
    import uvicorn

    from jarvis import main

    opened = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("started a second server"))
    monkeypatch.setattr(launcher, "wait_until_up", lambda url, timeout: True)
    monkeypatch.setattr(launcher, "open_window", lambda url, profile: opened.append(url) or "app window (msedge)")
    main.run(["--open"])
    assert opened and opened[0].startswith("http://127.0.0.1:")
