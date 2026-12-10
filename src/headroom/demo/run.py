"""`headroom demo` (and `HEADROOM_DEMO=1`): builds the throwaway demo folder and serves Headroom's app on it.

By default it is as local as the real app: 127.0.0.1, a free port, the browser opens. A hosted demo (the
Hugging Face Space) names its own address on purpose: `--host 0.0.0.0 --port 7860 --allow-host *.hf.space
--behind-proxy`. Those options exist only here, never on `headroom serve`.

The demo folder lives in the system's temporary folder and is removed when the demo stops. While it runs,
`HEADROOM_DATA`, `HEADROOM_SOURCE` and `CLAUDE_CONFIG_DIR` point into it (`build.environment`).
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path

from werkzeug.serving import BaseWSGIServer, make_server

from headroom import platform
from headroom.demo import build
from headroom.web.app import create_app

DEFAULT_HOST = "127.0.0.1"
ENV_HOST, ENV_PORT, ENV_HOSTS, ENV_PROXY = (
    "HEADROOM_DEMO_HOST", "HEADROOM_DEMO_PORT", "HEADROOM_DEMO_ALLOW_HOSTS", "HEADROOM_DEMO_PROXY",
)


@dataclass(frozen=True)
class Options:
    host: str = DEFAULT_HOST
    port: int = 0  # 0: a free port
    allow_hosts: tuple[str, ...] = ()  # extra Host names, only for a hosted demo
    behind_proxy: bool = False  # one trusted proxy in front (the Space's), for the per-visitor limit
    open_browser: bool = True


@dataclass
class Running:
    server: BaseWSGIServer
    url: str
    root: Path
    _stack: ExitStack = field(repr=False)
    _serving: threading.Event = field(default_factory=threading.Event, repr=False)

    def serve(self) -> None:
        """Answers requests until `stop()` (from another thread) or Ctrl+C."""
        self._serving.set()
        self.server.serve_forever()

    def stop(self) -> None:
        """Closes the server, puts the environment back and deletes the throwaway folder."""
        if self._serving.is_set():
            self.server.shutdown()  # waits for the loop to end; only safe once serve() has started
        self.server.server_close()
        self._stack.close()


def split_hosts(text: str) -> tuple[str, ...]:
    return tuple(h.strip() for h in text.split(",") if h.strip())


def start(options: Options, root: Path | None = None) -> Running:
    """Builds the demo and binds the server (does not serve yet: call `running.server.serve_forever()`)."""
    stack = ExitStack()
    own_root = root is None
    root = Path(tempfile.mkdtemp(prefix="headroom-demo-")) if own_root else Path(root)
    if not own_root and root.exists() and any(root.iterdir()):
        raise ValueError(f"{root} is not empty; the demo deletes its folder when it stops")
    stack.callback(shutil.rmtree, root, True)
    try:
        demo = build.build(root)
        stack.enter_context(build.environment(demo))
        app = create_app(
            demo.source, demo.data, demo=True, extra_hosts=options.allow_hosts, behind_proxy=options.behind_proxy
        )
        logging.getLogger("werkzeug").setLevel(logging.WARNING)
        server = make_server(options.host, options.port, app, threaded=True)
    except BaseException:
        stack.close()
        raise
    shown = "127.0.0.1" if options.host in ("0.0.0.0", "::") else options.host  # noqa: S104 (a name to print)
    return Running(server, f"http://{shown}:{server.server_port}/", root, stack)


def run(options: Options) -> int:
    """`headroom demo`: serves until Ctrl+C, then cleans up."""
    running = start(options)
    print(f"Headroom demo (made-up data only): {running.url}  (Ctrl+C to stop)", flush=True)
    if options.open_browser:
        platform.open_url(running.url)
    try:
        running.serve()
    except KeyboardInterrupt:
        pass
    finally:
        running._serving.clear()  # the loop has ended; shutdown() would wait for it forever
        running.stop()
    return 0


def options_from(args, environ: dict[str, str] | None = None) -> Options | str:
    """The options from the command line, then the environment, then the defaults; or an error message."""
    env = os.environ if environ is None else environ
    host = args.host or env.get(ENV_HOST) or DEFAULT_HOST
    raw_port = args.port if args.port is not None else env.get(ENV_PORT, "0")
    try:
        port = int(raw_port)
    except ValueError:
        return f"headroom demo: the port must be a number, not {raw_port!r}"
    if not 0 <= port <= 65535:
        return "headroom demo: the port must be between 0 and 65535"
    hosts = tuple(args.allow_host or ()) or split_hosts(env.get(ENV_HOSTS, ""))
    proxy = args.behind_proxy or env.get(ENV_PROXY, "").strip().lower() in ("1", "true", "yes", "on")
    return Options(host, port, hosts, proxy, not args.no_browser)
