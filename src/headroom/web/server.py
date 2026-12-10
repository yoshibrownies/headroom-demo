"""Runs the platform app (`web/app.py`) on this computer only, and opens it.

- `serve()`: the app in this process on 127.0.0.1, until Ctrl+C (`headroom serve`,
  `headroom analytics`). While it runs, `<data folder>/app.json` names its port.
- `open_platform()`: what `headroom` does, and what clicking the **Headroom** title in the mod
  runs. If the app is already running it opens Home there; if not, it starts the app as its own
  background process (`platform.start_background`), waits for it, opens Home and returns, so the
  mod's call ends in a few seconds. A background app stops itself after `IDLE_MINUTES` without a
  request.
- `stop_platform()`: what `headroom stop` does. It asks the running app to stop, with the token
  the app wrote in `app.json` (readable by this user only), and waits for it to go. If it does
  not, it ends the process by its id (`platform.stop_process`, the OS's own way).
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import sys
import threading
import time
import urllib.request
from pathlib import Path

from werkzeug.serving import make_server

from headroom import platform
from headroom.web.app import component_json, component_script, create_app

__all__ = ["component_json", "component_script", "open_platform", "serve", "stop_platform"]

APP_FILE = "app.json"
IDLE_MINUTES = 120
START_WAIT_SECONDS = 15
STOP_WAIT_SECONDS = 10


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A local answer that sends us elsewhere is not followed, so the stop token never travels."""

    def redirect_request(self, *args, **kwargs):  # noqa: ANN002, ANN003
        return None


# Calls to the app on 127.0.0.1 never go through a proxy: urllib would otherwise send them, and
# the stop token, to HTTP_PROXY or the system proxy, which has no loopback exception.
_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _data() -> Path:
    from headroom import ingest

    return ingest.data_dir()


def _record(data: Path) -> dict | None:
    """What `app.json` says about the running app (port, pid, token), or None."""
    try:
        body = json.loads((data / APP_FILE).read_text())
        int(body["port"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return body if isinstance(body, dict) else None


def _write_record(path: Path, body: dict) -> None:
    """`app.json`, readable and writable by this user only (it holds the stop token)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(body, f)
    os.chmod(path, 0o600)  # an older app.json kept its old mode through O_TRUNC


def running_url(data: Path | None = None) -> str | None:
    """The address of the Headroom app already running on this computer, or None."""
    record = _record(data or _data())
    if record is None:
        return None
    port = int(record["port"])
    url = f"http://127.0.0.1:{port}/"
    try:
        with _LOCAL.open(url + "api/health", timeout=2) as answer:  # noqa: S310 (local)
            if json.loads(answer.read()).get("app") == "headroom":
                return url
    except (OSError, ValueError):
        return None
    return None


def serve(
    port: int = 0,
    open_browser: bool = True,
    start: str = "",
    idle_minutes: float | None = None,
    data: Path | None = None,
) -> None:
    """Runs the app on a free port (or `port`) and opens it, at analytics component `start` if
    given; Ctrl+C stops it. With `idle_minutes`, it also stops after that long without a request."""
    given_data = data
    data = data or _data()
    token = secrets.token_urlsafe(32)
    stopping: list = []
    app = create_app(data=given_data, stop_token=token, on_stop=lambda: stopping and stopping[0]())
    last = [time.monotonic()]

    @app.before_request
    def _seen() -> None:
        last[0] = time.monotonic()

    # One line per request would fill app.log; errors still show.
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    server = make_server("127.0.0.1", port, app, threaded=True)
    stopping.append(server.shutdown)
    port = server.server_port
    page = f"analytics#{start}" if start else ""
    url = f"http://127.0.0.1:{port}/{page}"
    # app.json names the one app `headroom` reuses. A second app (say `headroom analytics` while
    # one runs in the background) leaves the first one's record alone.
    record = data / APP_FILE
    try:
        if running_url(data) is None:
            data.mkdir(parents=True, exist_ok=True)
            _write_record(record, {"port": port, "pid": os.getpid(), "token": token})
        else:
            record = None
    except OSError:
        record = None
    # flush: when stdout is not a terminal (started in the background) the address would
    # otherwise wait in the buffer and never show.
    print(f"Headroom: {url}  (Ctrl+C to stop)", flush=True)
    if idle_minutes:

        def _watch() -> None:
            while True:
                time.sleep(30)
                if time.monotonic() - last[0] > idle_minutes * 60:
                    server.shutdown()
                    return

        threading.Thread(target=_watch, daemon=True).start()
    if open_browser:
        platform.open_url(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if record is not None:
            try:
                if json.loads(record.read_text()).get("pid") == os.getpid():
                    record.unlink()
            except (OSError, ValueError):
                pass


def open_platform(data: Path | None = None, open_browser: bool = True) -> str | None:
    """Opens Home in the running app, starting the app in the background first if none is
    running. Returns its address, or None if it could not start."""
    data = data or _data()
    url = running_url(data)
    if url is None:
        data.mkdir(parents=True, exist_ok=True)
        argv = [sys.executable, "-m", "headroom", "serve", "--no-browser", "--idle-minutes", str(IDLE_MINUTES)]
        if not platform.start_background(argv, data / "app.log"):
            return None
        deadline = time.monotonic() + START_WAIT_SECONDS
        while url is None and time.monotonic() < deadline:
            time.sleep(0.2)
            url = running_url(data)
        if url is None:
            return None
    if open_browser:
        platform.open_url(url)
    return url


def stop_platform(data: Path | None = None) -> str:
    """Stops the app that `headroom` started. "stopped", "none" (no app was running; a record
    left by an app that has gone is removed), or "failed" (it is still running)."""
    data = data or _data()
    record = _record(data)
    if record is None or running_url(data) is None:
        (data / APP_FILE).unlink(missing_ok=True)
        return "none"
    url = f"http://127.0.0.1:{int(record['port'])}/api/stop"
    asked = urllib.request.Request(  # noqa: S310 (local)
        url, method="POST", data=b"", headers={"X-Headroom-Token": str(record.get("token", ""))}
    )
    try:
        with _LOCAL.open(asked, timeout=5):  # noqa: S310 (local)
            pass
    except OSError:
        pass  # an older app with no stop route, or one that is stuck: ended by its id below
    if _gone(data):
        return "stopped"
    pid = record.get("pid")
    if isinstance(pid, int) and pid != os.getpid() and platform.stop_process(pid) and _gone(data):
        _forget(data, pid)
        return "stopped"
    return "failed"


def _gone(data: Path) -> bool:
    deadline = time.monotonic() + STOP_WAIT_SECONDS
    while time.monotonic() < deadline:
        if running_url(data) is None:
            return True
        time.sleep(0.2)
    return running_url(data) is None


def _forget(data: Path, pid: int) -> None:
    """Removes `app.json` if it still names `pid` (an app ended by its id cannot remove it)."""
    record = _record(data)
    if record is not None and record.get("pid") == pid:
        (data / APP_FILE).unlink(missing_ok=True)
