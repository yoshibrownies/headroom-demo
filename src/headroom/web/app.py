"""Headroom's platform: one Flask app on this computer only (127.0.0.1), with four pages.

- `/` Home: your prompt score (`web/home.py` over `analytics/scores.py`)
- `/plan` Plan and build: the 7-step prompt builder
- `/analytics` Analytics: one card per registered component (`analytics/components.py`)
- `/profile` Profile: what Headroom has learned and keeps

and their data routes:

- `/api/home`: Home's numbers
- `POST /api/score`: the rubric engine's score of a draft (Plan and build's live score)
- `/api/prompts`: the latest prompts built on Plan and build; `POST` saves one (`web/saved.py`)
- `/api/analytics`: the list of components and the timeframes; `/api/analytics/<id>?period=7d`: that
  component's numbers for the timeframe (`today` since local midnight, `7d`, `30d` or `all`; the
  picker on the page)
- `/components/<id>.js`: that component's card (only registered ids, never a path from the address)
- `/api/profile`: every memory layer, read-only (`memory/facade.py`); `/api/profile/details`: what
  you tell Headroom, `POST` saves it; `/api/profile/kept[/<kind>]`: what Headroom keeps;
  `/api/profile/export[?kind=<kind>]`: a download; `POST /api/profile/delete`: one kind, confirmed, or everything with typed words
  (`web/kept.py`)
- `/advisor` and `/api/advisor`: the template advisor (`advisor/`, no AI, no network); the API
  works out the advice for the last 7 days and keeps it in `advice.json`
- `/api/health`: tells `headroom` that this app is the one already running
- `POST /api/stop`: `headroom stop`; only with the token the app wrote in `app.json`

Pages and routes come only from the registries, so a new component needs no route here. Every
request is checked against the Host header (127.0.0.1 or localhost only), so a web page elsewhere
cannot read this through a renamed host (DNS rebinding). A `POST` must be JSON and, when the
browser names its origin, come from this app's own page. A data function that fails answers the
"no data yet" shape and the page says so; nothing shows a stack trace. Nothing is fetched from the
internet: the stylesheet and every script are served from here.
"""

from __future__ import annotations

import hmac
import json
import logging
import re
import secrets
import threading
from collections.abc import Callable
from importlib import resources
from pathlib import Path

from flask import (
    Flask,
    Response,
    abort,
    g,
    jsonify,
    render_template,
    request,
    send_file,
    stream_template,
)

from headroom import __version__, ingest
from headroom import demo as demo_mod
from headroom.analytics import components, tokens
from headroom.analytics.period import TODAY
from headroom.ingest import reader as ingest_reader
from headroom.memory.facade import Memory
from headroom.web import home, kept, saved, socials
from headroom.web.steps import BY_POINT, STEPS

HOSTS = ("127.0.0.1", "localhost")
# Hosted demo only (`create_app(demo=True, extra_hosts=...)`, see `headroom/demo/`): the Hugging Face
# Space is shown inside huggingface.co's own page, so only it may frame the pages.
DEMO_FRAME_ANCESTORS = "https://huggingface.co https://*.huggingface.co"
DEMO_RATE_LIMIT = (120, 60.0)  # calls to /api/* per visitor: (how many, in how many seconds)
# What a demo refuses because it would change something. The live score (`/api/score`) stores
# nothing, so it stays. The downloads (`/api/profile/export`) are refused too.
DEMO_REFUSED_POSTS = frozenset(
    {"/api/profile/delete", "/api/profile/details", "/api/profile/collecting", "/api/prompts"}
)
_HOST_NAME = re.compile(r"(?P<name>[a-z0-9][a-z0-9.-]*)(?::(?P<port>[0-9]{1,5}))?")
_HOST_PATTERN = re.compile(r"(\*\.)?(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]*[a-z0-9])?")
# The largest body a page sends is a prompt (saved.MAX_CHARS, 10,000 characters) as JSON, at most
# 12 bytes a character when escaped (an emoji as two \uXXXX), so 120 KB; this leaves room.
MAX_BODY_BYTES = 256 * 1024

# (endpoint, address, nav label): the nav, in order.
PAGES = (
    ("home", "/", "Home"),
    ("plan", "/plan", "Plan and build"),
    ("analytics", "/analytics", "Analytics"),
    ("advisor", "/advisor", "Advisor"),
    ("profile", "/profile", "Profile"),
)

ADVISOR_DAYS = 7  # the advisor page looks at the last week

NO_DATA = {"status": "no data", "headline": None, "message": "No data yet."}

# The Analytics page's timeframe picker: key -> (days, label). Today: since local midnight (Sam,
# 7 Dec); 7d, 30d: the last 7 or 30 x 24 hours; None: everything kept (`analytics/period.py`).
PERIODS = {
    "today": (TODAY, "Today"),
    "7d": (7, "Last 7 days"),
    "30d": (30, "Last 30 days"),
    "all": (None, "Everything"),
}
DEFAULT_PERIOD = "7d"

_WEB = resources.files("headroom.web")
log = logging.getLogger("headroom.web")


def _guarded(build: Callable[[], dict]) -> dict:
    """The data, or the "no data yet" shape if building it failed (the error stays in the log)."""
    try:
        return build()
    except Exception:  # noqa: BLE001 (a page must fail soft, PLAN.md 2 Reliability)
        log.exception("data function failed")
        return dict(NO_DATA)


def component_json(
    component_id: str, source: Path | None = None, data: Path | None = None, period: str = DEFAULT_PERIOD
) -> bytes | None:
    """The component's numbers for the timeframe as JSON, or None if there is no such component
    (or no such timeframe). Each answer says which timeframe it is for (`timeframe`).

    Reads new lines of Claude Code's logs into the store first, then uses the store."""
    component = components.get(component_id)
    if component is None or period not in PERIODS:
        return None
    days, label = PERIODS[period]
    body = _guarded(lambda: component.data(tokens.load(source, data), days))
    return json.dumps({**body, "timeframe": {"key": period, "days": days, "label": label}}).encode()


def component_script(component_id: str) -> bytes | None:
    if components.get(component_id) is None:  # only registered ids: no paths from the address
        return None
    return _WEB.joinpath("components", f"{component_id}.js").read_bytes()


def _checked_patterns(extra_hosts: tuple[str, ...]) -> tuple[str, ...]:
    """The extra host names of a hosted demo, lower-cased: an exact name (`demo.example.org`) or `*.`
    plus a name with a dot in it (`*.hf.space`). Anything broader (`*`, `*.com`, `**.x.y`) would
    reopen DNS rebinding, so it stops the start."""
    patterns = tuple(p.strip().lower() for p in extra_hosts)
    for pattern in patterns:
        if not _HOST_PATTERN.fullmatch(pattern):
            raise ValueError(f"not a host name or a *.name pattern: {pattern!r}")
    return patterns


def _host_allowed(host: str, patterns: tuple[str, ...]) -> bool:
    """Whether a Host header names one of `patterns`, with or without a port."""
    found = _HOST_NAME.fullmatch(host.lower())
    if found is None:
        return False
    name = found.group("name")
    for pattern in patterns:
        if pattern.startswith("*."):
            prefix = name.removesuffix(pattern[1:])
            if prefix != name and prefix and all(prefix.split(".")):
                return True
        elif name == pattern:
            return True
    return False


def create_app(
    source: Path | None = None,
    data: Path | None = None,
    stop_token: str | None = None,
    on_stop: Callable[[], None] | None = None,
    *,
    demo: bool = False,
    extra_hosts: tuple[str, ...] = (),
    rate_limit: tuple[int, float] = DEMO_RATE_LIMIT,
    behind_proxy: bool = False,
) -> Flask:
    """The platform app. `source` (Claude Code's projects folder) and `data` (Headroom's folder)
    default to the user's own; tests pass their own. With `stop_token` and `on_stop` (set by
    `server.serve`), `POST /api/stop` carrying that token calls `on_stop`.

    The keyword options are for demo mode only (`headroom/demo/`, docs/demo-mode.md) and do nothing
    unless `demo` is True: a banner on every page, AI features off, nothing that changes data, a
    per-visitor limit on `/api/*` (`rate_limit`) and no stop route. `extra_hosts` makes it a hosted
    demo (a Hugging Face Space): those Host names are accepted besides 127.0.0.1 and localhost, and
    three checks relax, each only for such a demo: a POST's Origin may be `https://` (own host), a
    page (never `/api/*`) may be a GET with `Sec-Fetch-Site: cross-site` (the Space's iframe), and
    huggingface.co may frame the pages. `behind_proxy`: one trusted proxy sits in front, so the
    visitor is the last address it added to `X-Forwarded-For`."""
    app = Flask(__name__, static_folder="static", template_folder="templates")
    app.config["MAX_CONTENT_LENGTH"] = MAX_BODY_BYTES
    app.config["DEMO"] = demo
    patterns = _checked_patterns(extra_hosts) if demo else ()
    hosted = bool(patterns)
    limiter = None
    if demo:
        from headroom.demo.ratelimit import RateLimiter

        limiter = RateLimiter(*rate_limit)

    def visitor() -> str:
        if behind_proxy:
            forwarded = request.headers.get("X-Forwarded-For", "").rsplit(",", 1)[-1].strip()
            if forwarded:
                return forwarded
        return request.remote_addr or "unknown"

    def local_host() -> bool:
        return request.host.rsplit(":", 1)[0] in HOSTS

    @app.before_request
    def _host_check() -> Response | None:
        if not local_host() and not _host_allowed(request.host, patterns):
            abort(403)
        # A browser says where a request came from. Another site (a link, a form, a script) gets
        # nothing: no page, no export download, no ingest run. Typed addresses ("none"), this
        # app's own pages ("same-origin") and tools that send no header still work.
        if request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            # Hosted demo only: Hugging Face shows the Space in an iframe of its own page, whose
            # first load is "cross-site". A plain page read is allowed then; nothing else is.
            if not (hosted and request.method in ("GET", "HEAD") and not request.path.startswith("/api/")):
                abort(403)
        g.csp_nonce = secrets.token_urlsafe(16)
        if limiter is not None and request.path.startswith("/api/") and not limiter.allow(visitor()):
            return Response("Too many requests. Wait a minute.", 429, {"Content-Type": "text/plain", "Retry-After": "60"})
        if demo and (
            (request.method == "POST" and request.path in DEMO_REFUSED_POSTS)
            or request.path.startswith("/api/profile/export")
        ):
            abort(403)  # the demo has no data of the visitor's to change or download
        return None

    @app.after_request
    def _headers(response: Response) -> Response:
        framing = DEMO_FRAME_ANCESTORS if hosted and not local_host() else "'none'"
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            f"default-src 'self'; script-src 'self' 'nonce-{g.get('csp_nonce', '')}'; style-src 'self' 'unsafe-inline'; "
            f"img-src 'self' data:; connect-src 'self'; frame-ancestors {framing}; base-uri 'none'; form-action 'self'"
        )
        return response

    @app.errorhandler(403)
    def _forbidden(_error) -> tuple[str, int, dict]:
        return "Forbidden", 403, {"Content-Type": "text/plain"}

    @app.errorhandler(405)
    def _wrong_method(_error) -> tuple[str, int, dict]:
        return "Not allowed", 405, {"Content-Type": "text/plain"}

    @app.errorhandler(413)
    def _too_big(_error) -> tuple[str, int, dict]:
        return "Too big", 413, {"Content-Type": "text/plain"}

    @app.errorhandler(404)
    def _missing(_error) -> tuple[str, int, dict]:
        return "Not found", 404, {"Content-Type": "text/plain"}

    @app.errorhandler(500)
    def _failed(_error) -> tuple[str, int, dict]:
        return "Something went wrong. Run headroom again.", 500, {"Content-Type": "text/plain"}

    @app.context_processor
    def _shell() -> dict:
        return {
            "pages": PAGES,
            "current": request.endpoint,
            "version": __version__,
            "csp_nonce": g.get("csp_nonce", ""),
            "socials": socials.cards(),
            "demo": demo,
            "demo_banner": demo_mod.BANNER,
            "ai_note": demo_mod.AI_NOTE,
        }

    def data_dir() -> Path:
        from headroom import ingest

        return data or ingest.data_dir()

    def posted_body() -> dict:
        """The body of a JSON POST from this app's own page; 400/403/415 otherwise."""
        origin = request.headers.get("Origin")
        # A hosted demo is reached over https (the Space's proxy ends it), so its own page sends that.
        own = (f"http://{request.host}", f"https://{request.host}") if hosted else (f"http://{request.host}",)
        if origin is not None and origin not in own:
            abort(403)
        if not request.is_json:
            abort(415)
        try:
            body = request.get_json(silent=True)
        except RecursionError:  # JSON nested too deep to read
            abort(400)
        if not isinstance(body, dict):
            abort(400)
        return body

    def posted_text() -> str:
        """The `text` of a JSON POST from this app's own page; 400/403/415 otherwise."""
        text = posted_body().get("text")
        if not isinstance(text, str) or len(text) > saved.MAX_CHARS:
            abort(400)
        return text

    def home_data() -> dict:
        return _guarded(lambda: home.load(source, data))

    @app.get("/")
    def home_page() -> Response:
        # Streamed (Sam, 8 Dec): the loader reaches the browser first, while Home reads new chats;
        # home.html calls load_home() only after it, then hides the loader.
        return Response(stream_template("home.html", load_home=home_data), mimetype="text/html")

    @app.get("/plan")
    def plan() -> str:
        return render_template(
            "plan.html", steps=STEPS, prompts=saved.load_prompts(data_dir()), empty=saved.score_view(""),
            max_chars=saved.MAX_CHARS
        )

    @app.get("/analytics")
    def analytics() -> str:
        return render_template("analytics.html", periods=PERIODS, default_period=DEFAULT_PERIOD)

    @app.get("/advisor")
    def advisor() -> str:
        return render_template("advisor.html")

    @app.get("/api/advisor")
    def api_advisor() -> Response:
        """The template advisor's advice for the last 7 days (no AI, no network), kept in advice.json."""

        def build() -> dict:
            from headroom.advisor import inputs, pipeline

            result = pipeline.advise(inputs.gather(days=ADVISOR_DAYS, data=data_dir(), source=source))
            try:
                pipeline.persist(result, data_dir())
            except OSError:  # a failed save must not hide advice already worked out
                log.exception("could not save advice.json")
            return result

        return jsonify(_guarded(build))

    def memory() -> dict:
        return _guarded(lambda: Memory(data_dir()).layers())

    @app.get("/profile")
    def profile() -> str:
        return render_template(
            "profile.html",
            memory=memory(),
            names=_guarded(lambda: Memory(data_dir()).project_names()),
            steps=BY_POINT,
            details=kept.load_details(data_dir()),
            fields=kept.DETAILS,
            max_detail=kept.MAX_DETAIL_CHARS,
            kept=kept.listing(data_dir()),
            paused=ingest.is_paused(data_dir()),
        )

    @app.get("/api/profile")
    def api_profile() -> Response:
        return jsonify(memory())

    @app.get("/api/profile/details")
    def api_details() -> Response:
        return jsonify(kept.load_details(data_dir()))

    @app.post("/api/profile/details")
    def api_save_details() -> Response:
        details = kept.clean_details(posted_body())
        if details is None:
            abort(400)
        return jsonify(kept.save_details(data_dir(), details))

    @app.get("/api/profile/kept")
    def api_kept() -> Response:
        return jsonify(kept.listing(data_dir()))

    @app.get("/api/profile/kept/<kind>")
    def api_kept_view(kind: str) -> Response:
        body = kept.view(data_dir(), kind)
        if body is None:
            abort(404)
        return jsonify(body)

    @app.get("/api/profile/export")
    def api_export() -> Response:
        kind = request.args.get("kind")
        if kind is not None and kind not in kept.BY_ID:
            abort(404)
        found = kept.export(data_dir(), kind)
        if found is None:
            abort(404)
        f, name, mimetype = found
        return send_file(f, mimetype=mimetype, as_attachment=True, download_name=name)

    @app.post("/api/profile/delete")
    def api_delete() -> Response:
        body = posted_body()
        kind = body.get("kind")
        if kind == "everything":
            if body.get("confirm") != kept.DELETE_ALL_WORDS:  # typed on the page, word for word
                abort(400)
            with ingest_reader.running():  # waits for a running ingest, which could write it back
                deleted = kept.delete_all(data_dir())
            return jsonify({"kind": kind, "deleted": deleted, "kept": kept.listing(data_dir())})
        if not isinstance(kind, str) or kind not in kept.BY_ID:
            abort(400)
        if body.get("confirm") != kind:  # the page asks first and sends the kind back as the yes
            abort(400)
        with ingest_reader.running():
            deleted = kept.delete(data_dir(), kind)
        return jsonify({"kind": kind, "deleted": bool(deleted), "kept": kept.listing(data_dir())})

    @app.post("/api/profile/collecting")
    def api_collecting() -> Response:
        """Pause collecting, or turn it back on (privacy checklist gap 1)."""
        paused = posted_body().get("paused")
        if not isinstance(paused, bool):
            abort(400)
        ingest.set_paused(data_dir(), paused)
        return jsonify({"paused": ingest.is_paused(data_dir())})

    @app.get("/api/home")
    def api_home() -> Response:
        return jsonify(home_data())

    @app.get("/api/analytics")
    def api_analytics() -> Response:
        return jsonify(components.listing())

    @app.get("/api/analytics/periods")
    def api_periods() -> Response:
        return jsonify(
            {"default": DEFAULT_PERIOD, "periods": [{"key": k, "days": d, "label": lbl} for k, (d, lbl) in PERIODS.items()]}
        )

    @app.get("/api/analytics/overview")
    def api_overview() -> Response:
        period = request.args.get("period", DEFAULT_PERIOD)
        if period not in PERIODS:
            abort(404)
        days, label = PERIODS[period]
        tiles = _guarded(lambda: {"tiles": components.overview(tokens.load(source, data), days)})
        return jsonify({"tiles": tiles.get("tiles", []), "timeframe": {"key": period, "days": days, "label": label}})

    @app.get("/api/analytics/<component_id>")
    def api_component(component_id: str) -> Response:
        body = component_json(component_id, source, data, request.args.get("period", DEFAULT_PERIOD))
        if body is None:
            abort(404)
        return Response(body, mimetype="application/json")

    @app.get("/components/<component_id>.js")
    def component_js(component_id: str) -> Response:
        body = component_script(component_id)
        if body is None:
            abort(404)
        return Response(body, mimetype="text/javascript")

    @app.post("/api/score")
    def api_score() -> Response:
        return jsonify(saved.score_view(posted_text()))

    @app.get("/api/prompts")
    def api_prompts() -> Response:
        return jsonify(saved.load_prompts(data_dir()))

    @app.post("/api/prompts")
    def api_save_prompt() -> Response:
        text = posted_text()
        if not text.strip():
            abort(400)
        return jsonify(saved.save_prompt(data_dir(), text))

    @app.errorhandler(400)
    def _bad(_error) -> tuple[str, int, dict]:
        return "Bad request", 400, {"Content-Type": "text/plain"}

    @app.errorhandler(415)
    def _not_json(_error) -> tuple[str, int, dict]:
        return "Send JSON", 415, {"Content-Type": "text/plain"}

    @app.get("/api/health")
    def health() -> Response:
        return jsonify({"app": "headroom", "version": __version__})

    if not demo:  # a demo has no stop route at all

        @app.post("/api/stop")
        def stop() -> Response:
            """`headroom stop`. Needs the token from `app.json`, which only this user can read, so no
            web page can stop the app."""
            if stop_token is None or on_stop is None:
                abort(404)
            given = request.headers.get("X-Headroom-Token", "")
            if not hmac.compare_digest(given.encode(), stop_token.encode()):
                abort(403)
            threading.Thread(target=on_stop, daemon=True).start()  # after this answer has gone
            return jsonify({"stopping": True})

    return app
