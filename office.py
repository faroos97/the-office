#!/usr/bin/env python3
"""The Office: a live dashboard for your running Claude Code sessions.

One screen that shows every Claude Code session you have open, ranked by how much it
needs YOU right now:

    blocked (needs a decision)  ->  waiting (finished, wants your reply)
        ->  working  ->  idle

Each desk is headlined by Claude Code's own rolling session title. Click a desk to read
that agent's conversation. Agents can see each other, read each other's conversation,
leave each other messages, and start new agents (agent.py), so they coordinate without
you relaying between terminals.

Zero dependencies (Python 3.8+ standard library only). Listens on 127.0.0.1 only.
Fed by Claude Code hooks that POST here on every session event (see README.md).

    python office.py                  # serve on http://127.0.0.1:8741
    python office.py --port 9000      # or OFFICE_PORT=9000
    python office.py --allow-spawn    # also allow starting new agents

Then open http://127.0.0.1:8741 and add the hook (README) so sessions report in.
"""
import argparse
import datetime
import hmac
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import brain
import models
import transcripts
import tree

HOST = "127.0.0.1"           # localhost only, always
DEFAULT_PORT = 8741
DB_PATH = os.environ.get("OFFICE_DB") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "office.db")

TASK_MAX = 48                # headline length cap
STALE_WORKING_SECS = 120     # a silent 'working' desk ages to idle after this
GHOST_SECS = 60 * 60         # a desk silent this long is reaped entirely
RECENT_CAP = 12              # activity lines kept per desk for the detail view

# ---------------------------------------------------------------- presence model
_RANK = {"blocked": 0, "waiting": 1, "working": 2, "idle": 3, "done": 4, "offline": 5}

# Claude Code hook event -> (state, needs_you). Notification is the "needs you" event
# (permission / idle prompt); Stop means the turn finished and it wants your reply.
_EVENT_MAP = {
    "SessionStart":     ("working", False),
    "UserPromptSubmit": ("working", False),
    "PreToolUse":       ("working", False),
    "PostToolUse":      ("working", False),
    "Notification":     ("blocked", True),
    "Stop":             ("waiting", True),
    "SubagentStop":     ("working", False),
    "SessionEnd":       ("offline", False),
}
# Events at which we refresh the headline from Claude Code's own title (not PostToolUse,
# which fires constantly and would re-read the transcript for no gain).
_TITLE_REFRESH_EVENTS = ("SessionStart", "UserPromptSubmit", "Stop",
                         "SubagentStop", "Notification")

# ---------------------------------------------------------------- title cleaning
# Leading conversational filler to peel off a raw prompt so a fallback headline reads
# like a task ("Fix the login bug") not the raw ramble ("ok so um can you fix..."). EN
# + FR (extend for your language). Only used until Claude Code has titled the session.
_LEAD_FILLER = [
    "to be honest", "i want you to", "i need you to", "i'd like you to",
    "can you please", "could you please", "i want to", "i need to", "we need to",
    "we should", "what's up", "can you", "could you", "let's", "lets", "please",
    "hello", "hi", "okay", "ok", "so", "um", "uh", "hmm", "yeah", "yes", "well",
    "hey", "look", "alright", "honestly", "basically", "actually", "just", "like",
    "maybe", "now", "then", "and", "but", "i want", "i need",
    "est-ce que tu peux", "je veux que tu", "il faut que tu", "il faut", "peux-tu",
    "s'il te plait", "du coup", "en fait", "ou sinon", "wesh", "bon", "bah", "ben",
    "alors", "sinon", "genre", "voila", "euh", "heu", "donc", "franchement",
]
_TRAIL_FILLER = {"yes", "please", "pls", "thanks", "ok", "okay", "yeah", "too",
                 "now", "know", "you", "really", "quoi", "hein", "euh", "heu",
                 "voila", "stp", "svp"}
_INTERJECTIONS = re.compile(r"\b(?:u+m+|u+h+|e+u+h|h+e+u|h+m+|erm|ah|eh)\b\s*,?\s*",
                            re.IGNORECASE)


def titleize(prompt):
    """Best-effort short headline from a raw (often voice-to-text) prompt. No LLM."""
    if not prompt:
        return None
    text = ""
    for line in str(prompt).splitlines():
        line = " ".join(line.split())
        if line:
            text = line
            break
    if not text:
        return None
    text = _INTERJECTIONS.sub(" ", text)
    text = re.sub(r"\s+,", ",", re.sub(r",\s*,", ",", text))
    text = " ".join(text.split())
    # collapse consecutive duplicate words (stutter)
    out, prev = [], None
    for w in text.split():
        k = w.lower().strip(",.;:!?-")
        if k and k == prev:
            continue
        out.append(w)
        prev = k
    text = " ".join(out)
    # peel leading filler
    changed = True
    while changed:
        changed = False
        low = text.lower()
        for f in _LEAD_FILLER:
            if low == f:
                continue
            m = re.match(r"^" + re.escape(f) + r"\b[\s,.:;!?-]*", low)
            if m and len(text) > m.end():
                text = text[m.end():]
                changed = True
                break
    m = re.search(r"[.!?]", text)
    if m and m.start() >= 6:
        text = text[:m.start()]
    if len(text) > TASK_MAX:
        c = text.rfind(",", 0, TASK_MAX)
        if c >= 12:
            text = text[:c]
    words = text.strip(" ,.;:!?-").split()
    while words and words[-1].lower().strip(",.;:!?-") in _TRAIL_FILLER:
        words.pop()
    text = " ".join(words).strip(" ,.;:!?-")
    if not text:
        return None
    if len(text) > TASK_MAX:
        text = text[:TASK_MAX].rstrip() + "…"
    return text[0].upper() + text[1:]


def title_from_transcript(path):
    """The name of the session, for the board's headline: the one it was given
    (custom-title, what Claude Code shows), else Claude Code's own rolling title
    (ai-title). Read from the end of the file, never the whole file: a hook is waiting."""
    try:
        t = transcripts.title(path) or ""
    except Exception as e:        # a damaged transcript must not lose the hook event
        _damaged("title", "", e)
        return None
    return (t[:TASK_MAX] + ("…" if len(t) > TASK_MAX else "")) or None


# ---------------------------------------------------------------- store (sqlite)
_DDL = """
CREATE TABLE IF NOT EXISTS agents (
  session_id TEXT PRIMARY KEY,
  name TEXT, task TEXT, cwd TEXT,
  state TEXT NOT NULL DEFAULT 'working',
  activity TEXT, last_tool TEXT, model TEXT,
  needs_you INTEGER NOT NULL DEFAULT 0,
  recent TEXT,
  started_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_agents_updated ON agents(updated_at);

-- Messages between agents. Addressed to a session id. 'delivered' once the recipient's
-- hook (end of turn, or next prompt) or its `agent.py inbox` has pulled it.
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  from_session TEXT, from_name TEXT,
  to_session TEXT, to_name TEXT,
  text TEXT NOT NULL,
  ts TEXT DEFAULT (datetime('now')),
  delivered INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_msg_pending ON messages(delivered);

-- The task list: work queued for the task runner (runner.py). A task is ready when it
-- is pending, has attempts left, and every task it depends on is done.
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  body TEXT,                              -- the instruction handed to the worker
  dir TEXT,                               -- folder the work belongs to
  kind TEXT DEFAULT 'default',            -- free label the worker may use (e.g. a model class)
  check_name TEXT,                        -- a check from config.json the runner runs afterwards
  deps TEXT DEFAULT '[]',                 -- JSON list of task ids that must be done first
  status TEXT NOT NULL DEFAULT 'pending', -- pending|running|done|blocked|failed|cancelled
  attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 2,
  owner TEXT, created_by TEXT,
  summary TEXT,                           -- one paragraph: what happened
  result TEXT,                            -- JSON receipt from the worker
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now')),
  started_at TEXT, finished_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_tasks_status ON tasks(status);

-- Agents started by spawn_agent, waiting to be matched with the session that appears
-- in their folder (so the model log knows which model and type each session was given).
CREATE TABLE IF NOT EXISTS spawns (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cwd TEXT, task TEXT, type TEXT, model TEXT, why TEXT,
  ts TEXT DEFAULT (datetime('now')), session_id TEXT, name TEXT
);

-- Small key/value facts about the office itself (who the floor manager is).
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def _db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_DDL)
    # columns added after the first release: back-fill them on an existing office.db
    have = {r["name"] for r in conn.execute("PRAGMA table_info(agents)")}
    if "transcript_path" not in have:
        conn.execute("ALTER TABLE agents ADD COLUMN transcript_path TEXT")
    if "roster_sig" not in have:
        conn.execute("ALTER TABLE agents ADD COLUMN roster_sig TEXT")
    if "rules_sig" not in have:
        conn.execute("ALTER TABLE agents ADD COLUMN rules_sig TEXT")
    if "pid" not in have:
        conn.execute("ALTER TABLE agents ADD COLUMN pid INTEGER")
    if "state_since" not in have:
        conn.execute("ALTER TABLE agents ADD COLUMN state_since TEXT")
    if "name" not in {r["name"] for r in conn.execute("PRAGMA table_info(spawns)")}:
        conn.execute("ALTER TABLE spawns ADD COLUMN name TEXT")
    for col, typ in (("route_type", "TEXT"), ("route_model", "TEXT"),
                     ("verdict", "TEXT"), ("logged", "INTEGER DEFAULT 0")):
        if col not in have:
            conn.execute("ALTER TABLE agents ADD COLUMN %s %s" % (col, typ))
    if "check_name" not in {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}:
        conn.execute("ALTER TABLE tasks ADD COLUMN check_name TEXT")
    return conn


def _friendly_name(payload):
    name = (payload.get("name") or "").strip()
    if name:
        return name[:40]
    cwd = (payload.get("cwd") or "").strip().replace("\\", "/").rstrip("/")
    if cwd:
        base = cwd.rsplit("/", 1)[-1]
        if base:
            return base[:40]
    return None


def _push_recent(existing, line):
    if not line:
        return existing
    try:
        items = json.loads(existing) if existing else []
        if not isinstance(items, list):
            items = []
    except (ValueError, TypeError):
        items = []
    items.insert(0, line)
    return json.dumps(items[:RECENT_CAP], ensure_ascii=False)


VERDICTS = ("good_job", "fixed", "redone")


def _log_agent(row, verdict=None):
    """Write the one model-log line for this desk (see models.py): date, title, type,
    model, verdict, tokens. Skips the task runner's own desks."""
    if (row.get("session_id") or "").startswith("task-"):
        return
    try:
        tokens = models.transcript_tokens(row.get("transcript_path"))
    except Exception as e:        # damaged: the line is written without its tokens
        _damaged("tokens", row.get("session_id"), e)
        tokens = None
    try:
        models.append_log({
            "session": row.get("session_id"),
            "title": row.get("task") or row.get("name") or "(untitled)",
            "type": row.get("route_type") or "unrouted",
            "model": row.get("route_model") or row.get("model") or "unknown",
            "verdict": verdict or row.get("verdict") or "unrated",
            "tokens": tokens})
    except OSError:
        pass


def _finish(conn, row, why):
    """A desk is done (session ended, process gone, or silent too long): log it once,
    then remove it. Caller holds the transaction."""
    if not row.get("logged"):
        _log_agent(row)
    conn.execute("DELETE FROM agents WHERE session_id=?", (row["session_id"],))


def _claim_spawn(conn, session_id, cwd):
    """Match a brand-new session to the agent that spawn_agent started in its folder in
    the last 15 minutes. Returns (type, model) or (None, None)."""
    if not cwd:
        return None, None
    for r in conn.execute("SELECT * FROM spawns WHERE session_id IS NULL AND"
                          " (julianday('now')-julianday(ts))*86400 < 900 ORDER BY id"):
        if _norm_dir(r["cwd"]) == _norm_dir(cwd):
            conn.execute("UPDATE spawns SET session_id=? WHERE id=?", (session_id, r["id"]))
            return r["type"], r["model"]
    return None, None


def _is_idle_notice(payload):
    """A Notification that only says the session is idle at its prompt."""
    kind = (payload.get("notification_type") or "").strip().lower()
    if kind:
        return kind == "idle_prompt"
    return (payload.get("message") or "").strip().lower().startswith(
        "claude is waiting for your input")


def _usable(payload):
    """The fields of a hook event the database can hold: texts (without half characters)
    and a process id. Anything else is left out."""
    if not isinstance(payload, dict):
        return {}
    out = {k: transcripts.plain(v) for k, v in payload.items() if isinstance(v, str)}
    try:
        pid = int(payload.get("pid") or 0)
    except (TypeError, ValueError, OverflowError):
        pid = 0
    out.pop("pid", None)
    return dict(out, pid=pid) if 0 < pid < 2 ** 31 else out


def report(payload):
    """Ingest one Claude Code hook event and upsert the session's desk."""
    payload = _usable(payload)
    session_id = (payload.get("session_id") or "").strip()
    if not session_id:
        return {"ok": False, "error": "missing session_id"}
    event = payload.get("hook_event_name") or payload.get("event") or ""

    conn = _db()
    try:
        if event == "SessionEnd":
            with conn:
                row = conn.execute("SELECT * FROM agents WHERE session_id=?",
                                   (session_id,)).fetchone()
                if row:
                    _finish(conn, dict(row), "session ended")
            return {"ok": True, "removed": session_id}

        state, needs_you = _EVENT_MAP.get(event, ("working", False))
        if event == "Notification" and _is_idle_notice(payload):
            # Claude Code sends "waiting for your input" about a minute after a turn
            # ended. That is an agent idle at its prompt (waiting), not one stuck on a
            # permission (blocked); painting it red hid the real blocks.
            state, needs_you = "waiting", True
        tool = payload.get("tool_name")

        task = None
        if event in _TITLE_REFRESH_EVENTS:
            task = title_from_transcript(payload.get("transcript_path"))
        if not task and (payload.get("task") or
                         event in ("UserPromptSubmit", "SessionStart")):
            task = payload.get("task") or titleize(payload.get("prompt"))

        if event == "Notification" and state == "waiting":
            activity = "finished, waiting for you"
        elif event == "Notification":
            activity = (payload.get("message") or "needs your attention").strip()[:160]
        elif event == "Stop":
            activity = "finished, waiting for you"
        elif tool:
            activity = "using %s" % tool
        elif event == "SessionStart":
            activity = "session started"
        elif event == "UserPromptSubmit":
            activity = "new request"
        else:
            activity = None

        if payload.get("activity"):
            # a reporter that is not a Claude Code hook (the task runner) says in its
            # own words what its worker is doing
            activity = " ".join(str(payload["activity"]).split())[:160]

        recent_line = None
        if activity:
            recent_line = "%s  %s" % (
                datetime.datetime.now().strftime("%H:%M:%S"), activity)

        fields = {"name": _friendly_name(payload), "task": task,
                  "cwd": payload.get("cwd"), "state": state,
                  "needs_you": 1 if needs_you else 0, "activity": activity,
                  "last_tool": tool, "model": payload.get("model"),
                  "transcript_path": payload.get("transcript_path")}
        try:
            fields["pid"] = int(payload["pid"]) if payload.get("pid") else None
        except (TypeError, ValueError):
            pass
        fields = {k: v for k, v in fields.items() if v is not None}

        with conn:
            row = conn.execute("SELECT * FROM agents WHERE session_id=?",
                               (session_id,)).fetchone()
            if row is None:
                fields["route_type"], fields["route_model"] = _claim_spawn(
                    conn, session_id, payload.get("cwd"))
                fields = {k: v for k, v in fields.items() if v is not None}
            elif event == "SessionStart" and row["state"] in ("blocked", "waiting"):
                # It is also sent after a compaction or a resume: nobody answered, so an
                # agent that was waiting still is. A permission prompt does not outlive
                # its process; what is left of it is an agent waiting at its prompt.
                new_process = (row["pid"] and fields.get("pid")
                               and row["pid"] != fields["pid"])
                if row["state"] == "blocked" and new_process:
                    state, needs_you = "waiting", True
                    activity = fields["activity"] = "finished, waiting for you"
                else:
                    state, needs_you = row["state"], bool(row["needs_you"])
                    fields.pop("activity", None)
                fields["state"], fields["needs_you"] = state, 1 if needs_you else 0
            if payload.get("verdict") in VERDICTS:
                # the operator said good job (or the like): the work was accepted, so the
                # model log line is written now, with the tokens spent so far
                fields["verdict"] = payload["verdict"]
                merged = dict(dict(row) if row else {"session_id": session_id}, **fields)
                if row is None or not row["logged"]:
                    _log_agent(merged, payload["verdict"])
                    fields["logged"] = 1
                else:
                    models.set_verdict(session_id, payload["verdict"])
            if row is None or row["state"] != state:
                fields["state_since"] = datetime.datetime.now(datetime.timezone.utc).strftime(
                    "%Y-%m-%d %H:%M:%S")
            if recent_line is not None:
                fields["recent"] = _push_recent(row["recent"] if row else None,
                                                recent_line)
            if row is None:
                cols = ["session_id"] + list(fields)
                conn.execute("INSERT INTO agents (%s) VALUES (%s)" % (
                    ",".join(cols), ",".join("?" * len(cols))),
                    tuple([session_id] + [fields[k] for k in fields]))
            else:
                sets = ", ".join("%s=?" % k for k in fields)
                sets = (sets + ", " if sets else "") + "updated_at=datetime('now')"
                conn.execute("UPDATE agents SET %s WHERE session_id=?" % sets,
                             tuple(fields[k] for k in fields) + (session_id,))
        return {"ok": True}
    finally:
        conn.close()


_PROCESS_NAME = "claude"     # what the agent's process is called (its image name)


def _pid_alive(pid):
    """Is the Claude Code process `pid` still running? True when unsure: a wrong 'dead'
    would take a live agent off the board. A pid that now belongs to some other program
    (Windows and Linux reuse pids) counts as dead."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return True
    if pid <= 0:
        return True
    if sys.platform.startswith("win"):
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return ctypes.get_last_error() == 5    # 5 = access denied: it exists
            try:
                code = wintypes.DWORD()
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return True
                if code.value != 259:                  # STILL_ACTIVE
                    return False
                buf = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(len(buf))
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    return _PROCESS_NAME in os.path.basename(buf.value).lower()
                return True
            finally:
                k32.CloseHandle(h)
        except Exception:
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return _PROCESS_NAME.encode() in f.read().lower()
    except OSError:
        return True            # no /proc (macOS): alive is all we know


def _epoch(stamp, fallback=0.0):
    """SQLite's "YYYY-MM-DD HH:MM:SS" (UTC) as epoch seconds."""
    try:
        return datetime.datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=datetime.timezone.utc).timestamp()
    except (TypeError, ValueError):
        return fallback


def _departments():
    return tree.load_departments(os.environ.get("OFFICE_DEPARTMENTS") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "departments.json"))


def _true_title(row, facts, spawn_name):
    """The name shown for a session: custom-title, ai-title, the name it was started
    with, what a hook or a reporter called it, else what it was last asked."""
    return (facts["custom_title"] or facts["ai_title"] or spawn_name or row.get("task")
            or titleize(_last_user_line(row.get("transcript_path"))) or None)


_told = set()                # what was logged already: the board is asked every 2 s


def _damaged(where, session_id, error):
    """Log that one session could not be read: the kind of error and the line of code,
    never what the session says. Once per kind and session."""
    frame = traceback.extract_tb(error.__traceback__)[-1:]
    at = "%s:%d" % (os.path.basename(frame[0].filename), frame[0].lineno) if frame else "?"
    line = "%s: session %s: %s at %s" % (
        where, re.sub(r"[^A-Za-z0-9-]", "?", str(session_id))[:8], type(error).__name__, at)
    if line not in _told and len(_told) < 1000:
        _told.add(line)
        print(line, file=sys.stderr, flush=True)


def _place(a, row, spawn_name, org, now, facts):
    """What the tree says about one desk."""
    seen = _epoch(row.get("updated_at"), now)
    v = tree.view({"state": row.get("state") or "working", "activity": row.get("activity"),
                   "seen": seen, "since": _epoch(row.get("state_since"), seen)}, facts, now)
    title = _true_title(row, facts, spawn_name)
    return dict(task=title, title=title, status=v["status"], question=v["question"],
                options=v["options"], note=v["note"], text=v["text"], source=v["source"],
                wait_secs=max(0, int(now - v["since"])), rank=None,
                reply_url=transcripts.reply_url(facts["bridge"], a["session_id"]),
                department=tree.department_of(title, a["session_id"], a["cwd"],
                                              org["departments"]))


def _add_tree(agents, rows, spawn_names):
    """Give every desk its real name, how it stands (see tree.py), its department, its
    rank and its reply link. A session whose data is damaged keeps what the hooks say of
    it, and only that one. Returns the tree the page draws."""
    org = _departments()
    now = time.time()
    for a in agents:
        sid = a["session_id"]
        row = rows[sid]
        try:
            a.update(_place(a, row, spawn_names.get(sid), org, now,
                            transcripts.facts(row.get("transcript_path"))))
            continue
        except Exception as e:
            _damaged("board", sid, e)
        try:
            a.update(_place(a, dict(row, transcript_path=None), spawn_names.get(sid), org,
                            now, transcripts.facts(None)))
        except Exception as e:
            _damaged("board", sid, e)
            a.update(title=a["task"], status="repos", question=None, options=[], note=None,
                     source="hook", wait_secs=0, rank=None, reply_url=None,
                     department=tree.NO_TEAM)
        a["text"] = tree.UNREADABLE
    for i, a in enumerate(tree.urgency_order(agents)):
        a["rank"] = i + 1
    return tree.public(org)


def board():
    """The whole office, aged and ranked (loudest first). A desk whose session process
    is gone (its window was closed or killed, so no SessionEnd was ever sent) is removed
    here, not an hour later."""
    conn = _db()
    try:
        with conn:
            # silence alone does not remove a desk whose process is known and alive: an
            # idle agent at its prompt sends nothing for hours
            for r in conn.execute("SELECT * FROM agents WHERE pid IS NULL AND"
                                  " (julianday('now')-julianday(updated_at))*86400 > ?",
                                  (GHOST_SECS,)).fetchall():
                _finish(conn, dict(r), "silent too long")
            for r in conn.execute("SELECT * FROM agents WHERE pid IS NOT NULL").fetchall():
                if not _pid_alive(r["pid"]):
                    _finish(conn, dict(r), "process gone")
        rows = conn.execute(
            "SELECT *, CAST((julianday('now')-julianday(updated_at))*86400 AS INTEGER)"
            " AS age_secs, CAST((julianday('now')-julianday(COALESCE(state_since,"
            "updated_at)))*86400 AS INTEGER) AS since_secs FROM agents"
            " ORDER BY updated_at DESC").fetchall()
        spawn_names = {r["session_id"]: r["name"] for r in conn.execute(
            "SELECT session_id, name FROM spawns WHERE session_id IS NOT NULL"
            " AND name IS NOT NULL ORDER BY id")}
    finally:
        conn.close()

    agents = []
    rows = [dict(r) for r in rows]
    for r in rows:
        r = dict(r)
        age = r.get("age_secs") or 0
        state = r.get("state") or "working"
        if state == "working" and age > STALE_WORKING_SECS:
            state, r["needs_you"] = "idle", 0
        try:
            recent = json.loads(r.get("recent") or "[]")
        except (ValueError, TypeError, RecursionError):
            recent = []
        agents.append({
            "session_id": r["session_id"], "name": r.get("name") or "session",
            "task": r.get("task"), "cwd": r.get("cwd"), "state": state,
            "activity": r.get("activity"), "last_tool": r.get("last_tool"),
            "model": r.get("model"), "needs_you": bool(r.get("needs_you")),
            "recent": recent, "age_secs": int(age),
            "state_secs": int(r.get("since_secs") or age), "pid": r.get("pid"),
        })
    agents.sort(key=lambda a: (_RANK.get(a["state"], 9), a["age_secs"]))
    org = _add_tree(agents, {r["session_id"]: r for r in rows}, spawn_names)
    needs = [a for a in agents if a["state"] in ("blocked", "waiting")]
    work = [a for a in agents if a["state"] == "working"]
    idle = [a for a in agents if a["state"] in ("idle", "done", "offline")]
    # attach pending inbox counts so the board can badge desks with unread notes
    conn = _db()
    try:
        pend = conn.execute(
            "SELECT to_session, to_name, COUNT(*) c FROM messages"
            " WHERE delivered=0 GROUP BY to_session, to_name").fetchall()
        boss = _manager_sid(conn)
    finally:
        conn.close()
    for a in agents:
        a["is_manager"] = a["session_id"] == boss
    by_sid, by_name = {}, {}
    for r in pend:
        if r["to_session"]:
            by_sid[r["to_session"]] = by_sid.get(r["to_session"], 0) + r["c"]
        if r["to_name"]:
            by_name[r["to_name"]] = by_name.get(r["to_name"], 0) + r["c"]
    for a in agents:
        a["inbox"] = by_sid.get(a["session_id"], 0) + by_name.get(a["name"], 0)

    return {"agents": agents,
            "buckets": {"needs_you": needs, "working": work, "idle": idle},
            "counts": {"total": len(agents), "needs_you": len(needs),
                       "working": len(work), "idle": len(idle),
                       "asking": sum(1 for a in agents if a["rank"]),
                       "travaille": sum(1 for a in agents if a["status"] == "travaille"),
                       "repos": sum(1 for a in agents if a["status"] == "repos")},
            "tree": org,
            "manager": boss, "manager_dir": _config().get("manager_dir") or "",
            "can_spawn": os.environ.get("OFFICE_ALLOW_SPAWN") == "1"}


# ---------------------------------------------------------------- finding an agent
def _resolve(conn, target):
    """Find one agent from a loose reference: exact session id, an id prefix (6+ chars),
    its folder name, or a fragment of its title. Most recently active wins."""
    target = (target or "").strip()
    if not target:
        return None
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM agents ORDER BY updated_at DESC")]
    low = target.lower()
    for r in rows:
        if r["session_id"] == target:
            return r
    if len(target) >= 6:
        for r in rows:
            if r["session_id"].startswith(target):
                return r
    for r in rows:
        if (r.get("name") or "").lower() == low:
            return r
    for r in rows:
        if low in (r.get("task") or "").lower():
            return r
    return None


def _label(row):
    """How an agent is named to the others: its title, with its folder."""
    if not row:
        return None
    title, name = row.get("task"), row.get("name")
    if title and name:
        return "%s (%s)" % (title, name)
    return title or name or row.get("session_id", "")[:8]


# ---------------------------------------------------------------- conversations
CONVO_TAIL_BYTES = 2000000   # only the end of a transcript is read (they get large)
CONVO_MAX_MSGS = 60
CONVO_MSG_CHARS = 6000


def _tail_lines(path, nbytes):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        start = max(0, f.tell() - nbytes)
        f.seek(start)
        data = f.read()
    lines = data.decode("utf-8", "replace").split("\n")
    return lines[1:] if start > 0 else lines   # drop the partial first line


_ODD_ENTRY = (ValueError, RecursionError, TypeError, AttributeError)


def _entry_to_message(o):
    """One transcript JSONL entry -> {role, text, tools} or None. Keeps what a human
    would call the conversation: what the user typed, what the agent said, and which
    tools it used. Drops tool results, system reminders, sub-agent chatter."""
    role = o.get("type")
    if role not in ("user", "assistant") or o.get("isSidechain") or o.get("isMeta"):
        return None
    content = (o.get("message") or {}).get("content")
    texts, tools = [], []
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    if not isinstance(content, list):
        return None
    for p in content:
        if not isinstance(p, dict):
            continue
        if p.get("type") == "text":
            t = (p.get("text") or "").strip()
            # harness-generated blocks (<system-reminder>, <local-command-...>) aren't
            # part of the conversation a person would recognise
            if t and not t.startswith("<"):
                texts.append(t)
        elif p.get("type") == "tool_use":
            tools.append(p.get("name") or "tool")
    text = "\n\n".join(texts)
    if not text and not tools:
        return None
    if role == "user" and not text:
        return None
    return {"role": role, "text": text, "tools": tools, "ts": o.get("timestamp")}


def conversation(target, limit=CONVO_MAX_MSGS):
    """The recent conversation of one agent, read from its Claude Code transcript.
    Only the transcript path the session's own hook reported is ever opened."""
    conn = _db()
    try:
        row = _resolve(conn, target)
    finally:
        conn.close()
    if not row:
        return {"ok": False, "error": "no agent matches %r" % target}
    path = row.get("transcript_path")
    head = {"ok": True, "session_id": row["session_id"], "name": row.get("name"),
            "title": transcripts.title(row.get("transcript_path")) or row.get("task"),
            "state": row.get("state"), "cwd": row.get("cwd"), "messages": []}
    if not path or not os.path.exists(path):
        head["note"] = "no transcript yet for this session"
        return head
    try:
        lines = _tail_lines(path, CONVO_TAIL_BYTES)
    except OSError:
        head["note"] = "transcript unreadable"
        return head
    msgs = []
    for ln in lines:
        if not ln.strip():
            continue
        try:
            m = _entry_to_message(json.loads(ln))
        except _ODD_ENTRY:
            continue
        if not m:
            continue
        # Claude Code writes each assistant content block as its own entry: fold
        # consecutive assistant entries into one message
        if msgs and m["role"] == "assistant" and msgs[-1]["role"] == "assistant":
            last = msgs[-1]
            if m["text"]:
                last["text"] = (last["text"] + "\n\n" + m["text"]).strip()
            last["tools"].extend(m["tools"])
            continue
        msgs.append(m)
    for m in msgs:
        # a long working turn folds into one big message: keep its END, which is what
        # the agent is saying now, not how it started
        if len(m["text"]) > CONVO_MSG_CHARS:
            m["text"] = "…" + m["text"][-CONVO_MSG_CHARS:]
    head["messages"] = msgs[-int(limit):]
    return head


def models_report(payload=None):
    """The model log, grouped by type and model, with promote / demote suggestions."""
    return models.report(models.read_log())


def models_mark(payload):
    """Say how an agent's work turned out: good_job, fixed or redone. `target` is a loose
    agent reference (see _resolve) or, for an agent that has closed, the start of its
    session id or a part of its title."""
    verdict = (payload.get("verdict") or "").strip()
    target = (payload.get("target") or "").strip()
    if verdict not in VERDICTS or not target:
        return {"ok": False, "error": "usage: models mark <agent> good_job|fixed|redone"}
    conn = _db()
    try:
        row = _resolve(conn, target)
        if row:
            with conn:
                conn.execute("UPDATE agents SET verdict=? WHERE session_id=?",
                             (verdict, row["session_id"]))
                if row.get("logged"):
                    models.set_verdict(row["session_id"], verdict)
                else:
                    _log_agent(dict(row, verdict=verdict), verdict)
                    conn.execute("UPDATE agents SET logged=1 WHERE session_id=?",
                                 (row["session_id"],))
            return {"ok": True, "agent": _label(row), "verdict": verdict}
    finally:
        conn.close()
    if models.set_verdict(target, verdict):
        return {"ok": True, "agent": target, "verdict": verdict}
    return {"ok": False, "error": "no agent or logged run matches %r" % target}


def status():
    """One call for the floor manager: every agent's state, title, what it last asked
    (when blocked: the permission or question it is stuck on), how long it has been in
    that state, and the last message it wrote. Loudest first, like the board."""
    out = []
    for a in board()["agents"]:
        if a["session_id"].startswith("task-"):
            continue
        last = ""
        try:
            for m in reversed(conversation(a["session_id"], 8).get("messages") or []):
                if m["role"] == "assistant" and (m.get("text") or "").strip():
                    last = m["text"].strip()
                    break
        except Exception:
            pass
        asked = a["activity"] if a["state"] in ("blocked", "waiting") else ""
        out.append({
            "session_id": a["session_id"], "name": a["name"], "title": a["task"],
            "state": a["state"], "last_ask": asked, "activity": a["activity"],
            "in_state_secs": a["state_secs"], "silent_secs": a["age_secs"],
            "blocked_secs": a["state_secs"] if a["state"] == "blocked" else 0,
            "cwd": a["cwd"], "pid": a["pid"], "model": a["model"],
            "is_manager": a["is_manager"], "inbox": a["inbox"],
            "last_message": last[:1500]})
    return {"agents": out, "count": len(out),
            "blocked": sum(1 for x in out if x["state"] == "blocked")}


# ---------------------------------------------------------------- team awareness
_STATE_WORDS = {
    "working": "working now",
    "blocked": "mid-turn, waiting on the user for a permission",
    "waiting": "idle at its prompt",
    "idle": "idle",
}


def _others(conn, me):
    """Every agent except `me`, with the same staleness rule as the board."""
    rows = conn.execute(
        "SELECT *, CAST((julianday('now')-julianday(updated_at))*86400 AS INTEGER)"
        " AS age_secs FROM agents WHERE session_id != ? ORDER BY updated_at DESC",
        (me or "",)).fetchall()
    out = []
    for r in rows:
        r = dict(r)
        if (r.get("state") or "working") == "working" and \
                (r.get("age_secs") or 0) > STALE_WORKING_SECS:
            r["state"] = "idle"
        out.append(r)
    return out


def _manager_sid(conn):
    """Session id of the floor manager, if one registered and is still on the board."""
    row = conn.execute("SELECT value FROM meta WHERE key='manager'").fetchone()
    if not row or not row["value"]:
        return None
    alive = conn.execute("SELECT 1 FROM agents WHERE session_id=?",
                         (row["value"],)).fetchone()
    return row["value"] if alive else None


def manager(payload):
    """The floor manager registers itself here (`agent.py manager start`), so the board
    can mark its desk and the other agents know who hands out the work."""
    action = payload.get("action") or "status"
    sid = (payload.get("session_id") or "").strip()
    conn = _db()
    try:
        current = _manager_sid(conn)
        if action == "start":
            if not sid:
                return {"ok": False, "error": "no session id (CLAUDE_CODE_SESSION_ID)"}
            if current and current != sid:
                other = _resolve(conn, current)
                return {"ok": False, "error": "there is already a floor manager: %s. "
                        "Work with it, or have the operator stop it first." % _label(other)}
            with conn:
                conn.execute("INSERT INTO meta (key, value) VALUES ('manager', ?)"
                             " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (sid,))
            return {"ok": True, "manager": sid}
        if action == "stop":
            if current and sid and current != sid:
                return {"ok": False, "error": "you are not the floor manager"}
            with conn:
                conn.execute("DELETE FROM meta WHERE key='manager'")
            return {"ok": True, "manager": None}
        return {"ok": True, "manager": current,
                "label": _label(_resolve(conn, current)) if current else None}
    finally:
        conn.close()


def _last_user_line(path, max_chars=140):
    """The start of the most recent thing the user asked that session: what it is
    really on, in the user's own words."""
    if not path or not os.path.exists(path):
        return None
    try:
        lines = _tail_lines(path, 400000)
    except OSError:
        return None
    for ln in reversed(lines):
        if '"user"' not in ln:
            continue
        try:
            m = _entry_to_message(json.loads(ln))
        except _ODD_ENTRY:
            continue
        if m and m["role"] == "user" and m["text"]:
            one = " ".join(m["text"].split())
            return one[:max_chars] + ("…" if len(one) > max_chars else "")
    return None


def team(payload):
    """What one agent should know about the others, as text for its context.

    Sent in full when `force` is set (session start). Otherwise only when the team
    changed since this agent last saw it (someone arrived, left, or moved to a new
    subject), so a session is not re-told the same roster on every prompt.

    `rules_sig` is the hook's fingerprint of the team rules file (team.md). The reply
    says `rules_changed` when it differs from the one this session last read, so the
    hook can hand a running session the new rules instead of waiting for a restart."""
    me = (payload.get("session_id") or "").strip()
    rules_sig = payload.get("rules_sig")
    conn = _db()
    try:
        others = _others(conn, me)
        boss = _manager_sid(conn)
        sig = "|".join(sorted("%s:%s" % (r["session_id"][:8], r.get("task") or "")
                              for r in others)) + "|mgr:" + (boss or "")[:8]
        mine = conn.execute("SELECT roster_sig, rules_sig FROM agents WHERE session_id=?",
                            (me,)).fetchone()
        rules_changed = False
        if rules_sig is not None and mine is not None and mine["rules_sig"] != rules_sig:
            rules_changed = True
            with conn:
                conn.execute("UPDATE agents SET rules_sig=? WHERE session_id=?",
                             (rules_sig, me))
        if not payload.get("force") and mine is not None and mine["roster_sig"] == sig:
            return {"text": "", "changed": False, "count": len(others),
                    "rules_changed": rules_changed}
        if mine is not None:
            with conn:
                conn.execute("UPDATE agents SET roster_sig=? WHERE session_id=?",
                             (sig, me))
    finally:
        conn.close()
    if not others:
        return {"text": "[The Office] No other agents are running right now.",
                "changed": True, "count": 0, "rules_changed": rules_changed}
    lines = ["[The Office] Your teammates right now (other Claude Code agents working "
             "for the same person):"]
    for r in others:
        line = "- [%s] %s | %s" % (r.get("name") or "?", r.get("task") or "(untitled)",
                                   _STATE_WORDS.get(r["state"], r["state"]))
        if r["session_id"] == boss:
            line += " | FLOOR MANAGER"
        asked = _last_user_line(r.get("transcript_path"))
        if asked:
            line += ' | last asked: "%s"' % asked
        lines.append(line)
    if boss and boss != me:
        lines.append(
            "There is a floor manager (marked above). It hands out the work and keeps "
            "the task list. Tell it when you finish something it gave you or when you "
            "are blocked on something outside your area; if it assigned you a task, "
            "close it with `task done` or `task blocked`.")
    return {"text": "\n".join(lines), "changed": True, "count": len(others),
            "rules_changed": rules_changed}


# ---------------------------------------------------------------- messaging
def send_message(payload):
    """One agent leaves a message for another. `to` is a loose reference (folder name,
    title fragment, session id); `to_session` / `to_name` also work. `to` = "all"
    leaves the same message for every other agent on the board. The sender is
    identified by `from_session`, or by `from_cwd` (the directory it runs in)."""
    text = (payload.get("text") or "").strip()
    if not text:
        return {"ok": False, "error": "empty message"}
    conn = _db()
    try:
        sender = None
        if payload.get("from_session"):
            sender = _resolve(conn, payload["from_session"])
        elif payload.get("from_cwd"):
            want = payload["from_cwd"].replace("\\", "/").rstrip("/").lower()
            for r in conn.execute("SELECT * FROM agents ORDER BY updated_at DESC"):
                if (r["cwd"] or "").replace("\\", "/").rstrip("/").lower() == want:
                    sender = dict(r)
                    break
        from_name = _label(sender) or payload.get("from_name") or "another agent"

        to_session, to_name = payload.get("to_session"), payload.get("to_name")
        if (payload.get("to") or "").strip().lower() == "all" and not to_session:
            targets = _others(conn, sender["session_id"] if sender else None)
            if not targets:
                return {"ok": False, "error": "no other agent is on the board right now"}
            # addressed by session only: a to_name would also match every other desk in
            # the same folder and deliver the message several times over
            with conn:
                for r in targets:
                    conn.execute(
                        "INSERT INTO messages (from_session, from_name, to_session,"
                        " to_name, text) VALUES (?,?,?,NULL,?)",
                        (sender["session_id"] if sender else None, from_name,
                         r["session_id"], text[:4000]))
            return {"ok": True, "broadcast": True, "count": len(targets),
                    "recipients": [{"label": _label(r), "state": r["state"],
                                    "mid_turn": r["state"] in ("working", "blocked")}
                                   for r in targets]}
        if payload.get("to") and not to_session:
            target = _resolve(conn, payload["to"])
            if not target:
                return {"ok": False, "error": "no agent matches %r" % payload["to"]}
            to_session = target["session_id"]
        if not to_session and not to_name:
            return {"ok": False, "error": "need `to` (or to_session / to_name)"}
        if sender and to_session == sender["session_id"]:
            return {"ok": False, "error": "that is your own session"}
        with conn:
            conn.execute(
                "INSERT INTO messages (from_session, from_name, to_session, to_name,"
                " text) VALUES (?,?,?,?,?)",
                (sender["session_id"] if sender else None, from_name,
                 to_session, to_name, text[:4000]))
        # Tell the sender the truth about when this will be read. Only an agent that is
        # mid-turn has a hook still to fire; one sitting at its prompt reads nothing
        # until the user types there.
        recipient = None
        for r in _others(conn, None):
            if r["session_id"] == to_session:
                recipient = {"label": _label(r), "state": r["state"],
                             "mid_turn": r["state"] in ("working", "blocked"),
                             "cwd": r.get("cwd")}
                break
        return {"ok": True, "to": to_session or to_name, "recipient": recipient}
    finally:
        conn.close()


def pending_messages(session_id, name=None, ack=True):
    """Return (and by default mark delivered) the undelivered notes addressed to this
    session — by exact id OR by its name. Called by the recipient's hook, which prints
    them to stdout so Claude Code injects them into the session's context."""
    if not session_id and not name:
        return []
    conn = _db()
    try:
        rows = conn.execute(
            "SELECT * FROM messages WHERE delivered=0 AND (to_session=? OR"
            " (to_name IS NOT NULL AND to_name=?)) ORDER BY id",
            (session_id, name)).fetchall()
        msgs = [dict(r) for r in rows]
        if ack and msgs:
            with conn:
                conn.execute(
                    "UPDATE messages SET delivered=1 WHERE id IN (%s)"
                    % ",".join("?" * len(msgs)), tuple(m["id"] for m in msgs))
        return msgs
    finally:
        conn.close()


# ---------------------------------------------------------------- task list
# pending = waiting for the runner; assigned = given to a live agent, which closes it
TASK_STATUSES = ("pending", "assigned", "running", "done", "blocked", "failed",
                 "cancelled")
TASK_STALE_SECS = 300    # a 'running' task whose runner went silent this long is retried


def _config():
    """Optional config.json next to this file: {"worker_cmd": [...], "kinds": [...]}.
    Read on demand so an edit applies without a restart."""
    path = os.environ.get("OFFICE_CONFIG") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "config.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
        if not isinstance(cfg, dict):
            raise ValueError("it must be a JSON object")
        return cfg
    except (OSError, ValueError) as e:
        # A config that exists but cannot be read must not be ignored: the runner would
        # quietly fall back to the default worker, which is not what was configured.
        return {"_error": "config.json is not valid (%s). Fix it or remove it." % e}


PARALLEL_MAX = 8


def _parallel(cfg):
    """How many tasks the runner works on at once: config.json "parallel", default 1."""
    try:
        return max(1, min(int(cfg.get("parallel") or 1), PARALLEL_MAX))
    except (TypeError, ValueError):
        return 1


def _checks(cfg):
    """The named checks of config.json: {"tests": "python -m unittest", ...}. A task may
    name one; the runner executes it after the worker. Only the operator's config says
    which commands exist, so a task (or the agent that queued it) can pick a check but
    never supply a command."""
    checks = cfg.get("checks")
    return checks if isinstance(checks, dict) else {}


def _norm_dir(path):
    return os.path.normcase(os.path.abspath(path)).rstrip("\\/") if path else ""


def _dirs_overlap(a, b):
    """Two tasks may not run at the same time when one could write into the other's
    folder: the same folder, or one inside the other. Tasks without a folder all run in
    the runner's own folder, so they overlap each other."""
    a, b = _norm_dir(a), _norm_dir(b)
    if not a or not b:
        return a == b
    return a == b or a.startswith(b + os.sep) or b.startswith(a + os.sep)


def _task_id(value):
    """Accept 12, "12" or "T-12"."""
    try:
        return int(str(value).strip().upper().replace("T-", ""))
    except (TypeError, ValueError):
        return None


def _task_shape(r):
    r = dict(r)
    for key, empty in (("deps", []), ("result", None)):
        try:
            r[key] = json.loads(r[key]) if r.get(key) else empty
        except (ValueError, TypeError):
            r[key] = empty
    r["ref"] = "T-%d" % r["id"]
    return r


def tasks_list(payload=None):
    """Every open task, plus the ones that finished in the last week."""
    conn = _db()
    try:
        rows = conn.execute(
            "SELECT *, CAST((julianday('now')-julianday(updated_at))*86400 AS INTEGER)"
            " AS age_secs FROM tasks WHERE status IN ('pending','assigned','running',"
            "'blocked','failed') OR julianday('now')-julianday(updated_at) < 7 ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    tasks = [_task_shape(r) for r in rows]
    counts = {s: 0 for s in TASK_STATUSES}
    for t in tasks:
        counts[t["status"]] = counts.get(t["status"], 0) + 1
    runner = _RUNNER.get("proc")
    cfg = _config()
    return {"tasks": tasks, "counts": counts,
            "runner_active": bool(runner and runner.poll() is None),
            "can_run": os.environ.get("OFFICE_ALLOW_SPAWN") == "1",
            "kinds": cfg.get("kinds") or [],
            "checks": sorted(_checks(cfg)),
            "parallel": _parallel(cfg),
            "config_error": cfg.get("_error")}


def task_add(payload):
    title = " ".join((payload.get("title") or "").split())
    if not title:
        return {"ok": False, "error": "a task needs a title"}
    deps = []
    for d in payload.get("deps") or []:
        tid = _task_id(d)
        if tid is None:
            return {"ok": False, "error": "bad dependency: %r" % d}
        deps.append(tid)
    try:
        max_attempts = max(1, min(int(payload.get("max_attempts") or 2), 5))
    except (TypeError, ValueError):
        max_attempts = 2
    body = (payload.get("body") or "").strip()[:8000]
    creator = (payload.get("created_by") or "operator")[:80]
    check = (payload.get("check") or "").strip() or None
    if check and check not in _checks(_config()):
        have = ", ".join(sorted(_checks(_config()))) or "none are defined"
        return {"ok": False, "error": "no check named %r in config.json (%s)"
                % (check, have)}
    if check and payload.get("to"):
        return {"ok": False, "error": "a check is run by the task runner; a task given "
                "to a live agent is checked by that agent"}
    conn = _db()
    try:
        # `to` gives the task to a live agent instead of the runner: it is told about it
        # and closes it itself with `agent.py task done`.
        agent = None
        if payload.get("to"):
            agent = _resolve(conn, payload["to"])
            if not agent:
                return {"ok": False, "error": "no agent matches %r" % payload["to"]}
        with conn:
            cur = conn.execute(
                "INSERT INTO tasks (title, body, dir, kind, check_name, deps, max_attempts,"
                " created_by, status, owner) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (title[:200], body,
                 (payload.get("dir") or "").strip() or (agent or {}).get("cwd"),
                 (payload.get("kind") or "default").strip()[:40] or "default",
                 check, json.dumps(deps), max_attempts, creator,
                 "assigned" if agent else "pending",
                 agent["session_id"] if agent else None))
            tid = cur.lastrowid
            recipient = None
            if agent:
                sender = _resolve(conn, creator) if creator != "operator" else None
                conn.execute(
                    "INSERT INTO messages (from_session, from_name, to_session, text)"
                    " VALUES (?,?,?,?)",
                    (sender["session_id"] if sender else None,
                     _label(sender) or "the operator", agent["session_id"],
                     "Task T-%d is assigned to you: %s%s\nWhen it is finished run "
                     "`task done T-%d <what you did and where>`. If you cannot finish "
                     "it run `task blocked T-%d <why>`."
                     % (tid, title, ("\n" + body) if body else "", tid, tid)))
                state = "working"
                for r in _others(conn, None):
                    if r["session_id"] == agent["session_id"]:
                        state = r["state"]
                recipient = {"label": _label(agent), "state": state,
                             "mid_turn": state in ("working", "blocked")}
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        return {"ok": True, "task": _task_shape(row), "recipient": recipient}
    finally:
        conn.close()


def task_claim(payload):
    """Hand the next ready task to a runner, atomically: no two runners get the same
    one. Along the way the queue settles itself, so it cannot spin on work that can
    never run: a task out of attempts fails, a task whose dependency did not finish is
    blocked, and a task left 'running' by a runner that went silent is put back.

    Several runners (or one runner with several workers) may claim at once. A task is
    held back while another task is running in a folder that overlaps its own, so two
    workers never write into the same folder at the same time. With no task to give,
    the answer says what is still going on ({running, pending}) so a worker can tell
    "wait, something will free up" from "nothing left for me"."""
    owner = (payload.get("owner") or "runner")[:80]
    conn = _db()
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE tasks SET status='pending', owner=NULL, updated_at=datetime('now'),"
            " summary='the runner stopped responding; queued again'"
            " WHERE status='running'"
            " AND (julianday('now')-julianday(updated_at))*86400 > ?",
            (TASK_STALE_SECS,))
        status = {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM tasks")}
        busy = [r["dir"] for r in conn.execute("SELECT dir FROM tasks WHERE status='running'")]
        claimed = None
        for r in conn.execute("SELECT * FROM tasks WHERE status='pending' ORDER BY id").fetchall():
            t = _task_shape(r)
            if t["attempts"] >= t["max_attempts"]:
                conn.execute("UPDATE tasks SET status='failed', finished_at=datetime('now'),"
                             " updated_at=datetime('now'), summary=? WHERE id=?",
                             ("out of attempts (%d)" % t["max_attempts"], t["id"]))
                status[t["id"]] = "failed"
                continue
            dep_states = [status.get(d) for d in t["deps"]]
            if any(s in ("failed", "blocked", "cancelled", None) for s in dep_states):
                conn.execute("UPDATE tasks SET status='blocked', finished_at=datetime('now'),"
                             " updated_at=datetime('now'), summary=? WHERE id=?",
                             ("a task it depends on did not finish", t["id"]))
                status[t["id"]] = "blocked"
                continue
            if all(s == "done" for s in dep_states):
                if any(_dirs_overlap(t["dir"], d) for d in busy):
                    continue  # its folder is being worked on; it stays pending for now
                conn.execute("UPDATE tasks SET status='running', owner=?, attempts=attempts+1,"
                             " started_at=datetime('now'), updated_at=datetime('now'),"
                             " finished_at=NULL WHERE id=?", (owner, t["id"]))
                claimed = t["id"]
                status[t["id"]] = "running"
                break
        conn.execute("COMMIT")
        if claimed is None:
            states = list(status.values())
            return {"ok": True, "task": None, "running": states.count("running"),
                    "pending": states.count("pending")}
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (claimed,)).fetchone()
        return {"ok": True, "task": _task_shape(row)}
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()


def task_update(payload):
    """Record what happened to a task. {id, status?, summary?, result?, touch?, retry?}
    `touch` is the runner's heartbeat. `retry` puts a task back in the queue with a
    fresh attempt budget (the board's Retry button)."""
    tid = _task_id(payload.get("id"))
    if tid is None:
        return {"ok": False, "error": "missing task id"}
    conn = _db()
    try:
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        if row is None:
            return {"ok": False, "error": "no task T-%d" % tid}
        sets, vals = ["updated_at=datetime('now')"], []
        if payload.get("body_append"):
            # a retry usually comes with a better instruction
            sets.append("body=?")
            vals.append(((row["body"] or "") + "\n\n" +
                         str(payload["body_append"]).strip())[:8000].strip())
        if payload.get("retry"):
            sets += ["status='pending'", "attempts=0", "owner=NULL", "finished_at=NULL"]
        elif payload.get("status"):
            st = payload["status"]
            if st not in TASK_STATUSES:
                return {"ok": False, "error": "status must be one of %s"
                        % ", ".join(TASK_STATUSES)}
            sets.append("status=?")
            vals.append(st)
            if st in ("done", "blocked", "failed", "cancelled"):
                sets.append("finished_at=datetime('now')")
            if st == "pending":
                sets.append("owner=NULL")
                if payload.get("refund_attempt"):
                    # "not now" (quota wait, engine busy) is not a failed attempt
                    sets.append("attempts=MAX(attempts-1, 0)")
        if payload.get("summary") is not None:
            sets.append("summary=?")
            vals.append(str(payload["summary"])[:2000])
        if payload.get("result") is not None:
            sets.append("result=?")
            vals.append(json.dumps(payload["result"], ensure_ascii=False)[:20000])
        with conn:
            conn.execute("UPDATE tasks SET %s WHERE id=?" % ", ".join(sets),
                         tuple(vals) + (tid,))
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        return {"ok": True, "task": _task_shape(row)}
    finally:
        conn.close()


_RUNNER = {"proc": None}


def tasks_run(payload):
    """Start the task runner (runner.py) in the background if it is not already going.
    It works through the ready tasks and exits. Under the same switch as new agents,
    because it starts Claude sessions."""
    if os.environ.get("OFFICE_ALLOW_SPAWN") != "1":
        return {"ok": False, "error": "running tasks is off. Start office.py with "
                "--allow-spawn to turn it on."}
    cfg = _config()
    if cfg.get("_error"):
        return {"ok": False, "error": cfg["_error"]}
    proc = _RUNNER.get("proc")
    if proc and proc.poll() is None:
        return {"ok": True, "already_running": True}
    here = os.path.dirname(os.path.abspath(__file__))
    env = {k: v for k, v in os.environ.items() if k not in _SESSION_ENV}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        _RUNNER["proc"] = subprocess.Popen(
            [sys.executable, os.path.join(here, "runner.py"),
             "--parallel", str(_parallel(cfg))], cwd=here, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=flags)
    except OSError as e:
        return {"ok": False, "error": "could not start the runner: %s" % e}
    return {"ok": True, "already_running": False}


# ---------------------------------------------------------------- new agent
_SESSION_ENV = {
    "CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_BRIDGE_SESSION_ID", "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_SESSION_ATTENDED",
    "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH", "CLAUDE_PID", "CLAUDE_JOB_DIR",
    "CLAUDE_EFFORT", "AI_AGENT",
}


def _claude_bin():
    """The claude executable: OFFICE_CLAUDE_BIN, else whatever is on PATH, else the
    default install location (office.py may run from a context with a shorter PATH)."""
    explicit = os.environ.get("OFFICE_CLAUDE_BIN")
    if explicit:
        return explicit
    found = shutil.which("claude")
    if found:
        return found
    for name in ("claude.exe", "claude"):
        p = os.path.join(os.path.expanduser("~"), ".local", "bin", name)
        if os.path.isfile(p):
            return p
    return "claude"


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _runs_hook(folder):
    """True when the Claude Code settings in `folder`/.claude run this office's hook.py,
    so a session started in that folder reports here and is briefed about its team."""
    here = os.path.dirname(os.path.abspath(__file__))
    mark = (os.path.basename(here) + "/hook.py").lower()
    for name in ("settings.json", "settings.local.json"):
        try:
            with open(os.path.join(folder, ".claude", name), encoding="utf-8-sig") as f:
                hooks = json.load(f).get("hooks")
        except (OSError, ValueError, AttributeError):
            continue
        if any(mark in s.replace("\\", "/").lower() for s in _strings(hooks)):
            return True
    return False


def _team_folder(cwd):
    """The folder to start a session in so that it is on the team: `cwd` itself when
    sessions started there run the hook (or when the hook is in the user's own settings,
    which cover every folder), else the nearest folder above it that does. None when no
    folder on the way up does.

    Claude Code treats the folder a session starts in as its project: approvals and
    project settings are kept per folder. A session started in a sub-folder that has
    never been used can sit at a first-run question (trust, a new MCP server) on the
    operator's screen, and if that folder's settings do not name the hook it never
    shows up here. Starting where the hook already is avoids both."""
    if _runs_hook(os.path.expanduser("~")):
        return cwd
    folder = os.path.abspath(cwd)
    while True:
        if _runs_hook(folder):
            return folder
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent


def _route_model(extra, area, task, rules=True, override=None):
    """(model, type, why) a new agent starts on. An explicit override wins; then, unless
    `rules` is off (the manager), the first row of config.json "model_rules" that matches
    the folder and task; else the model named in the config's own args, else the default
    in models.py. Never empty: an agent is not left to inherit the operator's model."""
    if override:
        return override, "override", "chosen by the operator"
    own = models.model_from_args(extra)
    if not rules:
        return (own or models.DEFAULT_MODEL), "manager", "set by manager_args"
    return models.route(_config().get("model_rules"), area, task, own)


def _agent_flags(extra, area, task, rules=True, override=None, name=None):
    """The claude flags for a new agent: config's agent_args (or manager_args) with
    --model ALWAYS present and explicit (see _route_model), and the operator's own
    permission mode, so that a session nobody is watching does not stop at a permission
    prompt. The mode is named in config ("permission_mode", normally "auto"); it only
    selects how the operator's existing permission rules are applied, and is skipped
    when the args already name one."""
    flags = [str(a) for a in extra]
    model = _route_model(extra, area, task, rules, override)[0]
    if "--model" in flags:
        i = flags.index("--model")
        del flags[i:i + 2]
    flags += ["--model", model]
    if name and "--name" not in flags and "-n" not in flags:
        flags += ["--name", name]
    # Optional: force an effort for every agent. Unset by default (Yass 2026-11-14:
    # agents use Claude's own default effort, never a forced level).
    effort = _config().get("agent_effort")
    if effort and "--effort" not in flags:
        flags += ["--effort", str(effort)]
    mode = _config().get("permission_mode")
    if mode and "--permission-mode" not in flags and not any(
            f.startswith("--dangerously") or f == "--allow-dangerously-skip-permissions"
            for f in flags):
        flags += ["--permission-mode", str(mode)]
    return flags


def _live_names(conn, exclude=None):
    """Names a person could be looking at right now: the titles on the board and the names
    of agents just started that have not reported yet."""
    taken = [r["task"] for r in conn.execute("SELECT task, session_id FROM agents")
             if r["session_id"] != exclude]
    taken += [r["name"] for r in conn.execute(
        "SELECT name FROM spawns WHERE name IS NOT NULL AND (session_id IN"
        " (SELECT session_id FROM agents WHERE session_id != ?) OR (session_id IS NULL"
        " AND (julianday('now')-julianday(ts))*86400 < 900))", (exclude or "",))]
    return taken


_SAFE_ARG = re.compile(r"^[\w.\-\[\]:/\\]+$")


# cmd.exe caps an expanded command line at 8191 characters; the task rides in it, so
# keep the task under that with room for the claude flags.
PROMPT_MAX = 7000


def _win_command(args, name, task):
    """The command line that opens a window titled `name` running `args` (then `task` as
    the last argument). The window runs `title NAME` itself: with only `start "NAME"` the
    terminal shows "NAME - <the whole command line>". The task is handed over in the
    environment variable OFFICE_TASK and expanded late (cmd /v:on, !OFFICE_TASK!), so
    that an & | ^ or ! in a task is never read as shell syntax. Everything else on the
    line is a flag value this module built: model, session id, name (no shell characters),
    permission mode."""
    parts = ['"%s"' % args[0]]
    for a in args[1:]:
        a = str(a).replace('"', "'")
        parts.append(a if _SAFE_ARG.match(a) else '"%s"' % a)
    if task:
        parts.append('"!OFFICE_TASK!"')
    inner = "title %s & %s" % (name, " ".join(parts))
    return 'cmd /c start "%s" cmd /v:on /s /k "%s"' % (name, inner)


def _launch(args, cwd, name, task=None):
    """Open a terminal window titled `name` running claude `args` (and `task`, if any, as
    its prompt). claude is told not to overwrite the title with its own, so the window,
    the taskbar and claude's /resume picker all show the same words."""
    env = {k: v for k, v in os.environ.items() if k not in _SESSION_ENV}
    env["CLAUDE_CODE_DISABLE_TERMINAL_TITLE"] = "1"
    task = " ".join(str(task or "").split()).replace('"', "'")
    if sys.platform.startswith("win"):
        env["OFFICE_TASK"] = task
        subprocess.Popen(_win_command(args, name, task), cwd=cwd, env=env)
    elif sys.platform == "darwin":
        line = "cd %s && %s" % (shlex.quote(cwd),
                                " ".join(shlex.quote(a) for a in args + ([task] if task else [])))
        subprocess.Popen(["osascript", "-e",
                          'tell application "Terminal" to do script "%s"'
                          % line.replace("\\", "\\\\").replace('"', '\\"')], env=env)
    else:
        term = os.environ.get("OFFICE_TERMINAL", "x-terminal-emulator")
        subprocess.Popen([term, "-e"] + args + ([task] if task else []), cwd=cwd, env=env)


def _transcript_cwd(session_id):
    """(folder, transcript path) of a Claude Code session that is no longer on the board,
    found by id under ~/.claude/projects. (None, None) when there is no such transcript."""
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", session_id or ""):
        return None, None
    root = os.path.join(os.path.expanduser("~"), ".claude", "projects")
    try:
        for d in os.listdir(root):
            path = os.path.join(root, d, session_id + ".jsonl")
            if os.path.isfile(path):
                with open(path, encoding="utf-8", errors="replace") as f:
                    for _ in range(80):
                        ln = f.readline()
                        if not ln:
                            break
                        try:
                            cwd = json.loads(ln).get("cwd")
                        except ValueError:
                            continue
                        if cwd:
                            return cwd, path
                return None, path
    except OSError:
        pass
    return None, None


def resume_agent(payload):
    """Open a new window that resumes an earlier session, named and on a model chosen here
    (never the account default). `target` is a session id (a full id also works for an
    agent that has closed), an agent's folder name, or a part of its title. Closes nothing:
    if the old window is still open the answer says so."""
    if os.environ.get("OFFICE_ALLOW_SPAWN") != "1":
        return {"ok": False, "error": "creating agents is off. Start office.py with "
                "OFFICE_ALLOW_SPAWN=1 to turn it on."}
    cfg = _config()
    if cfg.get("_error"):
        return {"ok": False, "error": cfg["_error"]}
    target = (payload.get("target") or "").strip()
    if not target:
        return {"ok": False, "error": "usage: resume <session-id|agent name> [--model M] "
                "[--name N] [message]"}
    override = (payload.get("model") or "").strip() or None
    if override and not models.valid_model(override):
        return {"ok": False, "error": "not a model name: %r" % override}
    conn = _db()
    try:
        row = _resolve(conn, target)
        sid, cwd, title, still_open = None, None, None, False
        if row:
            sid, cwd, title = row["session_id"], row.get("cwd"), row.get("task")
            still_open = bool(row.get("pid")) and _pid_alive(row["pid"])
        else:
            cwd, _ = _transcript_cwd(target)
            sid = target if cwd else None
        if not sid or not cwd or not os.path.isdir(cwd):
            return {"ok": False, "error": "no agent on the board and no transcript matches %r"
                    % target}
        if sid.startswith("task-"):
            return {"ok": False, "error": "that is a task runner desk, not a session"}
        spawn = conn.execute("SELECT * FROM spawns WHERE session_id=?", (sid,)).fetchone()
        original = (spawn["task"] if spawn else None) or title or ""
        name = models.short_name(payload.get("name") or title or original,
                                 fallback=os.path.basename(cwd.rstrip("\\/")) or "Agent")
        name = models.unique_name(name, _live_names(conn, exclude=sid))
        extra = cfg.get("agent_args") or []
        model, mtype, why = _route_model(extra, cwd, original, True, override)
    finally:
        conn.close()
    message = " ".join((payload.get("message") or "").split()).replace('"', "'")[:PROMPT_MAX]
    flags = _agent_flags(extra, cwd, original, True, model, name)
    args = [_claude_bin(), "--resume", sid] + flags
    try:
        _launch(args, cwd, name, message)
    except OSError as e:
        return {"ok": False, "error": "could not open a terminal: %s" % e}
    out = {"ok": True, "session_id": sid, "cwd": cwd, "name": name, "model": model,
           "type": mtype, "why": why}
    if still_open:
        out["warning"] = ("the old window of this session is still open (pid %s): two "
                          "windows on one session fight over it. Close the old one." % row["pid"])
    return out


def spawn_agent(payload):
    """Open a new terminal window running an interactive `claude` session for the folder
    `cwd`, started on `task`. This is how you (from the board) or an agent (from
    agent.py) creates another agent. The session starts in `cwd` when sessions there
    report to this office, else in the nearest folder above it that does, with `cwd`
    named in its task as the area to work in (see _team_folder).

    Off unless the server was started with OFFICE_ALLOW_SPAWN=1: it starts a local
    program, so it is opt-in, and the server only ever listens on 127.0.0.1."""
    if os.environ.get("OFFICE_ALLOW_SPAWN") != "1":
        return {"ok": False, "error": "creating agents is off. Start office.py with "
                "OFFICE_ALLOW_SPAWN=1 to turn it on."}
    cwd = os.path.expanduser((payload.get("cwd") or "").strip() or "~")
    if not os.path.isdir(cwd):
        return {"ok": False, "error": "directory not found: %s" % cwd}
    cfg = _config()
    if cfg.get("_error"):
        return {"ok": False, "error": cfg["_error"]}
    extra = cfg.get("agent_args") or []
    asked = payload.get("task") or ""
    if payload.get("role") == "manager":
        # the floor manager: its rulebook is manager.md, its goal comes from the operator
        conn = _db()
        try:
            if _manager_sid(conn):
                return {"ok": False, "error": "a floor manager is already running"}
        finally:
            conn.close()
        # The rulebook reaches the manager through `manager start`, which prints it. It
        # is not told to open manager.md itself: that file is outside its project, and
        # Claude Code would stop to ask the operator before reading it.
        goal = " ".join((payload.get("task") or "").split())
        payload = dict(payload, task=(
            "You are the floor manager for this team of agents. Your first action: run "
            "`manager start` with the agent.py tool from your session briefing. It "
            "registers you and prints your rulebook. Follow that rulebook exactly. %s"
            % (("The operator's goal for this session: " + goal) if goal else
               "The operator gave no specific goal: work from the task list and the "
               "team's priorities, and ask if the next step is not clear.")))
        extra = cfg.get("manager_args") or extra
    area, warning = None, None
    start = _team_folder(cwd)
    if start is None:
        warning = ("Sessions started in %s do not report to The Office (no hook in its "
                   "Claude Code settings, nor in a folder above it): this agent will "
                   "work, but the team will not see it and it will not know the team."
                   % cwd)
    elif _norm_dir(start) != _norm_dir(cwd):
        area, cwd = cwd, start
        payload = dict(payload, task="Your area is the folder %s: work in that folder, "
                       "not in the one this session starts in. %s"
                       % (area.replace("\\", "/"), payload.get("task") or ""))
    # one line, no quotes: the task is passed as a single argument, never as shell text
    task = " ".join((payload.get("task") or "").split()).replace('"', "'")[:PROMPT_MAX]
    override = (payload.get("model") or "").strip() or None
    if override and not models.valid_model(override):
        return {"ok": False, "error": "not a model name: %r" % override}
    is_agent = payload.get("role") != "manager"
    model, mtype, why = _route_model(extra, area or cwd, task, is_agent, override)
    conn = _db()
    try:
        base = models.short_name(payload.get("name") or (asked if is_agent else "Floor manager"),
                                 fallback=os.path.basename(cwd.rstrip("\\/")) or "Agent")
        name = models.unique_name(base, _live_names(conn))
        with conn:
            conn.execute("INSERT INTO spawns (cwd, task, type, model, why, name)"
                         " VALUES (?,?,?,?,?,?)", (cwd, task[:300], mtype, model, why, name))
    finally:
        conn.close()
    args = [_claude_bin()] + _agent_flags(extra, area or cwd, task, is_agent, model, name)
    try:
        _launch(args, cwd, name, task)
    except OSError as e:
        return {"ok": False, "error": "could not open a terminal: %s" % e}
    return {"ok": True, "cwd": cwd, "area": area, "task": task, "warning": warning,
            "model": model, "type": mtype, "why": why, "name": name}


# ---------------------------------------------------------------- http server
def _remote_token():
    """The access token for tailnet devices: office.token next to this file, created on
    first need. Only when config.json names a remote_host."""
    path = os.environ.get("OFFICE_TOKEN_FILE") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "office.token")
    try:
        with open(path, encoding="utf-8") as f:
            tok = f.read().strip()
        if len(tok) >= 24:
            return tok
    except OSError:
        pass
    import secrets
    tok = secrets.token_urlsafe(32)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(tok)
    except OSError:
        return None
    return tok


def _read_page():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "board.html")
    with open(p, encoding="utf-8") as f:
        return f.read()


class _Quiet:
    """Mixed into the server: a browser or hook that hung up mid-request is normal."""
    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    server_version = "TheOffice/1.0"

    def log_message(self, *a):  # quiet
        pass

    def _send(self, status, body, ctype):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        body = body.encode("utf-8", "replace")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _local(self):
        """True when the request comes from the board itself or from a local program.
        The server starts sessions and queues work, so a page on some other site that
        happens to be open in the operator's browser must not be able to call it, and
        neither may a DNS name that someone pointed at 127.0.0.1. A browser names the
        calling page in Origin; local programs (hook.py, agent.py, runner.py) send none."""
        if self._forwarded():
            return False
        port = self.server.server_address[1]
        names = {"%s:%d" % (h, port) for h in ("127.0.0.1", "localhost")}
        if (self.headers.get("Host") or "").strip().lower() not in names:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin.strip().lower() in {"http://" + n for n in names}

    def _forwarded(self):
        """Did this request pass through a proxy (tailscale serve, or anything else)?"""
        return any(self.headers.get(h) for h in (
            "X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto",
            "Tailscale-User-Login", "Tailscale-Funnel-Request"))

    def _remote(self):
        """True when the request came through `tailscale serve` from another device on
        the operator's tailnet and carries the access token. The server itself stays on
        127.0.0.1; tailscale serve (HTTPS, tailnet only) forwards to it with the
        original Host. Only the one host named in config.json "remote_host" is
        accepted, never a Funnel request (public internet), and only with the token
        (cookie, bearer header or ?token=)."""
        host = (_config().get("remote_host") or "").strip().lower()
        if not host:
            return False
        seen = {(self.headers.get(h) or "").strip().lower().split(":")[0]
                for h in ("Host", "X-Forwarded-Host")}
        if host not in seen:
            return False
        if self.headers.get("Tailscale-Funnel-Request"):
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin.strip().lower() != "https://" + host:
            return False
        good = _remote_token()
        if not good:
            return False
        got = self._token()
        return bool(got) and hmac.compare_digest(got, good)

    def _token(self):
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "office_token":
                return v
        q = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        return (q.get("token") or [""])[0]

    def _allowed(self):
        """Local programs and the local board, or a tailnet device holding the token.
        Answers 403 itself when neither."""
        if self._local() or self._remote():
            return True
        self._send(403, {"error": "local requests only, or a tailnet device with the "
                                  "access token"}, "application/json")
        return False

    def do_GET(self):
        if not self._allowed():
            return
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            body = _read_page().encode("utf-8")
            remote = not self._local()
            first = remote and "token=" in self.path   # opened from the token link
            self.send_response(302 if first else 200)
            if first:
                self.send_header("Location", "/")      # drop the token from the address bar
                body = b""
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if remote:
                # remember the token for the API calls the page makes; not readable by JS
                self.send_header("Set-Cookie", "office_token=%s; Path=/; Secure; HttpOnly;"
                                 " SameSite=Strict; Max-Age=31536000" % self._token())
            self.end_headers()
            return self.wfile.write(body)
        if path == "/api/models":
            return self._send(200, models_report(), "application/json; charset=utf-8")
        if path == "/api/status":
            return self._send(200, status(), "application/json; charset=utf-8")
        if path == "/api/agents":
            return self._send(200, board(), "application/json; charset=utf-8")
        if path == "/api/tasks":
            return self._send(200, tasks_list(), "application/json; charset=utf-8")
        if path == "/api/conversation":
            q = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            target = (q.get("target") or q.get("session") or [""])[0]
            try:
                limit = max(1, min(int((q.get("limit") or [CONVO_MAX_MSGS])[0]), 200))
            except ValueError:
                limit = CONVO_MAX_MSGS
            return self._send(200, conversation(target, limit),
                              "application/json; charset=utf-8")
        self._send(404, {"error": "not found"}, "application/json")

    def do_POST(self):
        if not self._allowed():
            return
        path = self.path.split("?", 1)[0]
        routes = {
            "/api/agents/report": report,
            "/api/messages": send_message,
            "/api/spawn": spawn_agent,
            "/api/resume": resume_agent,
            "/api/team": team,
            "/api/manager": manager,
            "/api/models/mark": models_mark,
            "/api/tasks": task_add,
            "/api/tasks/claim": task_claim,
            "/api/tasks/update": task_update,
            "/api/tasks/run": tasks_run,
            "/api/messages/pending": lambda p: {
                "messages": pending_messages(p.get("session_id"), p.get("name"))},
        }
        fn = routes.get(path)
        if fn is None:
            return self._send(404, {"error": "not found"}, "application/json")
        try:
            n = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
        except (ValueError, UnicodeDecodeError, RecursionError):
            return self._send(200, {"ok": False, "error": "bad body"},
                              "application/json")
        self._send(200, fn(payload), "application/json")


def _daily_backup():
    """One copy of office.db a day, when second_brain.json names a "backup_dir"."""
    while True:
        try:
            brain.backup_if_due()
        except Exception as e:     # a full or missing drive must not stop the board
            print("backup failed: %s" % e, flush=True)
        time.sleep(3600)


def main():
    ap = argparse.ArgumentParser(description="The Office: live Claude Code agent board")
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("OFFICE_PORT") or DEFAULT_PORT))
    ap.add_argument("--allow-spawn", action="store_true",
                    help="let the board and agents start new Claude Code sessions "
                         "(same as OFFICE_ALLOW_SPAWN=1)")
    args = ap.parse_args()
    if args.allow_spawn:
        os.environ["OFFICE_ALLOW_SPAWN"] = "1"
    if sys.platform.startswith("win"):
        # Windows lets a second program listen on a port that is already in use (wrangler
        # dev's default is 8787), so requests would go to either. Refuse that: fail loudly.
        class _Server(_Quiet, ThreadingHTTPServer):
            allow_reuse_address = False

            def server_bind(self):
                import socket
                self.socket.setsockopt(socket.SOL_SOCKET,
                                       getattr(socket, "SO_EXCLUSIVEADDRUSE", -5), 1)
                super().server_bind()
        httpd = _Server((HOST, args.port), Handler)
    else:
        class _Server(_Quiet, ThreadingHTTPServer):
            pass
        httpd = _Server((HOST, args.port), Handler)
    print("The Office running at http://%s:%d  (Ctrl-C to stop)%s" % (
        HOST, args.port,
        "  [new agents: on]" if os.environ.get("OFFICE_ALLOW_SPAWN") == "1" else ""))
    threading.Thread(target=_daily_backup, daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")
        httpd.server_close()


if __name__ == "__main__":
    main()
