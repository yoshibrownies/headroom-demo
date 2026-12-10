"""Made-up Claude Code logs for demo mode: several projects and chats over the last three weeks.

Everything is invented: project names, files, prompts, token numbers. Nothing is copied from a real
chat. The records have the shape of `tests/fixtures/claude_logs/` (see its README), so Headroom's own
log reader and rubric read them like real logs. A fixed seed makes the same demo every time; only the
dates move, because they are counted back from `now` (so "this week" is never empty).

Prompt quality improves a little over the three weeks, as a user who listens to Headroom's holds
would: more weak prompts early, more strong ones lately.
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

SEED = 2026
DAYS = 21
VERSION = "2.1.310"
MODELS = (("claude-sonnet-5-5", 70), ("claude-opus-5-5", 20), ("claude-haiku-5-5", 10))
EFFORT = {"claude-sonnet-5-5": "medium", "claude-opus-5-5": "high", "claude-haiku-5-5": "low"}


@dataclass(frozen=True)
class Project:
    name: str
    files: tuple[str, ...]  # stub files made in the work folder, so a prompt naming one scores "Where"
    start_tokens: int  # what a chat here costs before the first prompt (CLAUDE.md, tools)
    jobs: tuple[tuple[str, str, str, str, str], ...]  # feature, benefit, today's problem, example, done-when
    titles: tuple[str, ...]


PROJECTS = (
    Project(
        "bakery-shop", ("src/orders.py", "src/stock.py", "templates/menu.html", "tests/test_orders.py"), 9_000,
        (
            ("a search box on the orders list", "staff can find a customer's order in seconds",
             "the list shows every order and gets slow after a busy weekend",
             "the filter on the stock page", "typing part of a name narrows the list and the tests pass"),
            ("a low-stock warning on the stock page", "the baker reorders flour before it runs out",
             "nothing tells anyone that a shelf is nearly empty", "the red badge on the menu page",
             "an item under its minimum shows a red badge and the tests cover it"),
            ("a printable daily order slip", "the kitchen has one sheet per morning",
             "the team copies orders into a spreadsheet by hand", "the invoice print view",
             "one click prints today's orders grouped by pickup time"),
        ),
        ("Search the orders list", "Low-stock warning", "Daily order slip"),
    ),
    Project(
        "trail-notes", ("app/notes.py", "app/search.py", "static/map.js", "tests/test_notes.py"), 14_000,
        (
            ("tags on each note", "hikers can group notes by trail",
             "notes sit in one long list with no way to group them", "the label chips in the sidebar",
             "a note can have up to five tags and the list filters by tag"),
            ("a map pin for every note", "a note shows where it was written",
             "the map is empty because notes store no position", "the pin cluster in the trip photos page",
             "saving a note with a position drops a pin and the tests pass"),
            ("offline saving of drafts", "a note is not lost when the signal drops",
             "a lost connection throws the draft away", "the autosave in the settings form",
             "a draft survives closing the browser and is sent when the signal returns"),
        ),
        ("Tags for notes", "Map pins", "Offline drafts"),
    ),
    Project(
        "budget-buddy", ("src/ledger.py", "src/report.py", "src/import_csv.py", "tests/test_ledger.py"), 28_000,
        (
            ("a CSV import for bank exports", "a month of spending loads in one step",
             "every entry is typed in by hand", "the export button on the report page",
             "a file with date, amount and note columns adds one row per line and skips bad lines"),
            ("a monthly summary chart", "people see which category grows",
             "the report page only prints a table of numbers", "the bar chart in the yearly report",
             "the chart shows each category for the month and the tests check the totals"),
            ("a budget limit per category", "overspending shows up before the month ends",
             "there is no way to set a limit and no warning", "the savings goal bar",
             "going over a limit turns the row red and the tests cover the edge case"),
        ),
        ("CSV import", "Monthly chart", "Category limits"),
    ),
    Project(
        "plant-care-api", ("api/plants.py", "api/reminders.py", "api/auth.py", "tests/test_api.py"), 11_000,
        (
            ("a watering reminder endpoint", "the mobile app can ask which plants need water today",
             "reminders are stored but nothing returns them", "the list endpoint in plants.py",
             "GET /reminders/today returns plants due today and the tests cover an empty day"),
            ("a rate limit on the login route", "guessing passwords gets slow",
             "the login route accepts unlimited tries", "the limit on the search route",
             "five bad tries in a minute return 429 and a test proves it"),
            ("pagination on the plant list", "a big garden loads quickly",
             "the list endpoint returns every plant at once", "the page parameter on reminders",
             "page and size parameters work and the response names the next page"),
        ),
        ("Watering reminders", "Login rate limit", "Plant list pages"),
    ),
    Project(
        "club-signup", ("src/members.py", "src/events.py", "templates/signup.html", "tests/test_members.py"), 7_000,
        (
            ("a waiting list for full events", "nobody is turned away without a place in line",
             "the sign-up form just says the event is full", "the reminder emails page",
             "a full event offers a waiting list and the first person in line gets the next free spot"),
            ("a duplicate check on the sign-up form", "the same person is not added twice",
             "two people with the same email can join", "the check on the newsletter form",
             "a repeated email shows a friendly message and the tests cover it"),
            ("a members export for the treasurer", "dues can be checked in a spreadsheet",
             "the treasurer asks for a list by message every month", "the CSV link on the events page",
             "one button downloads names and paid status as a CSV file"),
        ),
        ("Waiting list", "Duplicate check", "Members export"),
    ),
)

WEAK = (
    "fix the bug", "make it better", "add a new page", "it is broken, can you look", "improve the design",
    "add some tests", "clean this up", "update the stuff", "make it faster", "can you fix it",
)
REPLIES = ("yes, go ahead", "continue", "looks good, run the tests", "approve", "ok, commit it", "yes", "no, try again")
ANSWERS = ("Done. I changed the file and ran the tests, they pass.", "I updated it. Want me to run the whole suite?",
           "That is in place now. Which of the two layouts do you prefer?", "Fixed. The change is small and covered by a test.",
           "I added it and checked the page by hand.")

_STRONG = (
    "Add {feature} to `{f1}` so that {benefit}. Right now {problem}. It should work like {example}. "
    "Done when {done}. Don't touch `{f2}`, keep it under 60 lines and add no new packages. "
    "First write a short plan of the steps, then wait for my OK before editing."
)
_STRONG_B = (
    "Goal: {benefit}. Please add {feature} in `{f1}`. Context: {problem}. Use {example} as the model. "
    "Finished product: {done}. Constraints: leave `{f2}` as it is and use no new libraries. "
    "Plan it first: list the steps and wait for my OK."
)
_MEDIUM = (
    "Add {feature} to `{f1}` so that {benefit}.",
    "Please add {feature} in `{f1}`. {problem}.",
    "Update `{f1}` and `{f2}` to add {feature}, so that {benefit}.",
)
_FOLLOW = (
    "also handle the empty case in `{f1}`", "now do the same for `{f2}`", "rename it so it matches the other pages",
    "the test in `{f2}` fails, can you look at the error", "good, but make the message shorter",
)


def _weighted(rng: random.Random, options) -> str:
    return rng.choices([o for o, _ in options], [w for _, w in options])[0]


def _prompt(rng: random.Random, project: Project, job, age: float, first: bool) -> str:
    """One typed prompt; weaker early in the three weeks, stronger lately."""
    feature, benefit, problem, example, done = job
    f1, f2 = rng.sample(project.files, 2)
    fields = dict(feature=feature, benefit=benefit, problem=problem, example=example, done=done, f1=f1, f2=f2)
    late = 1 - age  # 0 three weeks ago, 1 today
    weights = (0.40 - 0.25 * late, 0.40 - 0.05 * late, 0.20 + 0.30 * late) if first else (0.35, 0.40, 0.25)
    kind = rng.choices(("weak", "medium", "strong"), weights)[0]
    if kind == "weak":
        return rng.choice(WEAK)
    if kind == "medium":
        return rng.choice(_MEDIUM).format(**fields)
    return rng.choice((_STRONG, _STRONG_B)).format(**fields)


def _stamp(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _folder_name(cwd: str) -> str:
    """Claude Code's folder for a project: every character that is not a letter or digit becomes a dash."""
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def _dump(records: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, separators=(",", ":")) for r in records) + "\n", encoding="utf-8")


def _plan_chats(rng: random.Random, now: datetime, days: int) -> list[tuple[int, Project]]:
    """(age in days, project) per chat, oldest first; at least one chat on each of the last five days."""
    chats: list[tuple[int, Project]] = []
    for age in range(days, -1, -1):
        weekday = (now - timedelta(days=age)).weekday()
        count = rng.choice((0, 1, 1, 2)) if weekday < 5 else rng.choice((0, 0, 1))
        count = max(count, 1) if age <= 4 else count
        for _ in range(count):
            chats.append((age, PROJECTS[rng.randrange(len(PROJECTS))]))
    # every project at least twice, whatever the dice said
    for project in PROJECTS:
        while sum(p is project for _, p in chats) < 2:
            chats.append((rng.randrange(1, days), project))
    chats.sort(key=lambda c: -c[0])
    return chats


def write_logs(projects_dir: Path, work_dir: Path, now: datetime | None = None, days: int = DAYS, seed: int = SEED) -> list[dict]:
    """Writes the made-up logs under `projects_dir` (Claude Code's `projects` folder shape) and a stub
    work folder per project under `work_dir` (so the rubric finds the files a prompt names).
    Returns one summary per chat."""
    now = (now or datetime.now(UTC)).astimezone(UTC).replace(microsecond=0)
    rng = random.Random(seed)
    for project in PROJECTS:
        for rel in project.files:
            stub = work_dir / project.name / rel
            stub.parent.mkdir(parents=True, exist_ok=True)
            stub.write_text(f"# made-up file for the Headroom demo: {rel}\n", encoding="utf-8")

    plan = _plan_chats(rng, now, days)
    long_chats = {len(plan) // 3, 2 * len(plan) // 3}  # two chats that run on for a long time
    limit_chats = {len(plan) // 4, len(plan) // 2, len(plan) - 4}
    summaries: list[dict] = []

    for number, (age, project) in enumerate(plan, start=1):
        session = f"demo-{project.name}-{number:02d}"
        cwd = str(work_dir / project.name)
        job = project.jobs[rng.randrange(len(project.jobs))]
        title = project.titles[project.jobs.index(job)]
        model = _weighted(rng, MODELS)
        long = number - 1 in long_chats
        count = rng.randint(18, 22) if long else rng.randint(4, 10)

        # Offsets in seconds from the chat's start: one entry per prompt.
        offsets, t, idle_at = [], 0, {rng.randrange(2, count)} if long or rng.random() < 0.2 else set()
        for index in range(count):
            offsets.append(t)
            t += rng.randint(150, 840) + (rng.randint(3000, 6000) if index in idle_at else 0)
        span = offsets[-1] + 120
        day_start = (now - timedelta(days=age)).replace(hour=0, minute=0, second=0)
        start = day_start + timedelta(hours=rng.randint(7, 20), minutes=rng.randint(0, 59))
        start = min(start, now - timedelta(seconds=span + 90))

        records: list[dict] = []
        agent_records: list[dict] = []
        previous = None
        ctx = project.start_tokens
        last_t = None
        has_helper = count >= 6 and rng.random() < 0.45
        limit_at = count // 2 if number - 1 in limit_chats else None
        dying = False

        def base(kind: str, uuid: str, parent: str | None, when: datetime, **extra) -> dict:
            return {"type": kind, "uuid": uuid, "parentUuid": parent, "sessionId": session, "timestamp": _stamp(when),
                    "isSidechain": False, **extra}

        for index, offset in enumerate(offsets):
            when = start + timedelta(seconds=offset)
            age_fraction = 1 - ((now - when).total_seconds() / (days * 86400))
            first = index == 0
            if first or rng.random() < 0.42:
                text = _prompt(rng, project, job, max(0.0, min(1.0, age_fraction)), first)
            elif rng.random() < 0.55:
                text = rng.choice(REPLIES)
            else:
                f1, f2 = rng.sample(project.files, 2)
                text = rng.choice(_FOLLOW).format(f1=f1, f2=f2)
            if index == 11 and long:
                text = "<command-name>/compact</command-name>\n<command-message>compact</command-message>\n<command-args></command-args>"
            extra = {"cwd": cwd, "entrypoint": "cli", "version": VERSION, "gitBranch": "main"} if first else {}
            uuid = f"{session}-u{index + 1}"
            records.append(base("user", uuid, previous, when, userType="external", promptSource="typed",
                                origin={"kind": "human"}, turnOrigin="human", message={"role": "user", "content": text}, **extra))
            previous = uuid
            if text.startswith("<command-name>"):
                ctx = project.start_tokens + 4_000  # /compact shrinks the chat
                continue

            gap = (when - last_t).total_seconds() if last_t else 0
            expired = first or gap > 3_600  # an idle hour: the cache is gone and the chat is re-read from scratch
            for k in range(rng.randint(1, 3)):
                at = when + timedelta(seconds=4 + 9 * k)
                if k == 0:
                    grown = rng.randint(2_500, 9_000)
                    read, wrote = (0, ctx + grown) if expired else (ctx, grown)  # an expired cache is written again in full
                else:
                    grown = rng.randint(200, 1_500)
                    read, wrote = ctx, grown
                ctx += grown
                answer = rng.choice(ANSWERS) if k == 0 else "Working on it."
                rid = f"msg_{session}_{index + 1}_{k + 1}"
                records.append(base(
                    "assistant", f"{session}-a{index + 1}-{k + 1}", previous, at, effort=EFFORT[model],
                    message={"id": rid, "role": "assistant", "model": model, "content": [{"type": "text", "text": answer}],
                             "usage": {"input_tokens": rng.randint(5, 60), "output_tokens": rng.randint(120, 1_600),
                                       "cache_read_input_tokens": read, "cache_creation_input_tokens": wrote}}))
                previous = f"{session}-a{index + 1}-{k + 1}"
            last_t = when

            if has_helper and index == 2:
                aid = f"{session}-h"
                agent_records.append({"type": "user", "uuid": f"{aid}-u1", "parentUuid": None, "sessionId": session,
                                      "timestamp": _stamp(when + timedelta(seconds=15)), "isSidechain": True,
                                      "userType": "external", "message": {"role": "user", "content": "Search the project for where this is used."}})
                for h in range(rng.randint(1, 3)):
                    agent_records.append({
                        "type": "assistant", "uuid": f"{aid}-a{h + 1}", "parentUuid": f"{aid}-u1", "sessionId": session,
                        "timestamp": _stamp(when + timedelta(seconds=20 + 6 * h)), "isSidechain": True,
                        "message": {"id": f"msg_{aid}_{h + 1}", "role": "assistant", "model": "claude-haiku-5-5",
                                    "content": [{"type": "text", "text": "Found it in two files."}],
                                    "usage": {"input_tokens": rng.randint(300, 900), "output_tokens": rng.randint(30, 200),
                                              "cache_read_input_tokens": rng.randint(2_000, 9_000), "cache_creation_input_tokens": 0}}})

            if limit_at is not None and index == limit_at and not dying:
                dying = True
                weekly = number % 2 == 0
                kind_name = "seven_day" if weekly else "five_hour"
                resets = int((when + timedelta(hours=3 if not weekly else 30)).timestamp())
                hit = when + timedelta(seconds=40)
                records.append(base("user", f"{session}-limit-note", previous, hit, isMeta=True, userType="external",
                                    message={"role": "user", "content": "[Usage limit reached; a short grace allowance remains.]"}))
                shown = "weekly" if weekly else "5-hour"
                records.append(base(
                    "assistant", f"{session}-limit", previous, hit + timedelta(seconds=1), isApiErrorMessage=True,
                    error="rate_limit", apiErrorStatus=429,
                    message={"id": f"synthetic-{session}-limit", "role": "assistant", "model": "<synthetic>",
                             "content": [{"type": "text", "text": f"You've hit your {shown} limit · resets later"}]},
                    quotaLimits={"status": "rejected", "rateLimitType": kind_name, "resetsAt": resets, "isUsingOverage": False}))

        records.append({"type": "ai-title", "aiTitle": title, "sessionId": session})
        _dump(records, projects_dir / _folder_name(cwd) / f"{session}.jsonl")
        if agent_records:
            _dump(agent_records, projects_dir / _folder_name(cwd) / session / "subagents" / f"agent-{rng.randrange(16**6):06x}.jsonl")
        summaries.append({"session": session, "project": project.name, "prompts": count, "start": _stamp(start), "model": model})
    return summaries
