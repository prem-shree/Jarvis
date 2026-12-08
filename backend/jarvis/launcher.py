"""Open the JARVIS window once the server is up (``python -m jarvis.main --open``).

Edge or Chrome is started in app mode with a profile of its own under
``data/browser-profile``. That gives JARVIS its own window, keeps the
microphone permission you grant separate from your everyday browsing, and
lets the page play sound and start the (opt-in) wake-word listening without
a click first. It does NOT grant the microphone: the browser still asks the
first time, and shows its own recording indicator whenever the mic is open.
Without Edge or Chrome the default browser opens the address instead.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

log = logging.getLogger("jarvis.launcher")

APP_FLAGS = (
    "--no-first-run",
    "--no-default-browser-check",
    # Sound output only: lets replies play and the mic's audio graph run
    # without a click. Microphone access is still a separate permission.
    "--autoplay-policy=no-user-gesture-required",
)


def find_browser() -> str | None:
    if sys.platform == "win32":
        roots = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        rel = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"]
        for r in rel:
            for root in filter(None, roots):
                path = Path(root) / r
                if path.exists():
                    return str(path)
        return None
    if sys.platform == "darwin":
        for app in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"):
            if Path(app).exists():
                return app
        return None
    for name in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        if path := shutil.which(name):
            return path
    return None


def app_command(browser: str, url: str, profile: Path) -> list[str]:
    return [browser, f"--app={url}", f"--user-data-dir={profile}", *APP_FLAGS]


def wait_until_up(url: str, timeout: float = 60.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=2) as r:  # noqa: S310 (local URL)
                if r.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(0.3)
    return False


def open_window(url: str, profile: Path) -> str:
    """Start the window; returns how it was opened (for the log)."""
    browser = find_browser()
    if browser:
        profile.mkdir(parents=True, exist_ok=True)
        flags = {"creationflags": subprocess.DETACHED_PROCESS} if sys.platform == "win32" else {"start_new_session": True}
        subprocess.Popen(app_command(browser, url, profile), stdout=subprocess.DEVNULL,  # noqa: S603
                         stderr=subprocess.DEVNULL, **flags)
        return f"app window ({Path(browser).stem})"
    webbrowser.open(url)
    return "default browser"


def open_when_ready(url: str, profile: Path) -> None:
    def run() -> None:
        if not wait_until_up(url):
            log.warning("JARVIS didn't come up in time; open %s yourself.", url)
            return
        try:
            log.info("Opened JARVIS in the %s: %s", open_window(url, profile), url)
        except OSError as exc:
            log.warning("Couldn't open a browser (%s); open %s yourself.", exc, url)
    threading.Thread(target=run, name="open-window", daemon=True).start()
