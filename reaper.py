#!/usr/bin/env python3
"""reaper.py: close the windows of finished agents that `agent.py new` started.

Only a window recorded here by `agent.py new` can ever be closed. Sessions opened by
hand, by the board, by `agent.py resume` or before this file existed have no record and
are never touched. A record is tied to one cmd.exe (pid + creation time + its
`title NAME` command line), and only that process tree is killed. The conversation stays
on disk: `agent.py resume <name>` opens it again.

    python reaper.py reap [--minutes N] [--dry-run]     what the scheduled task runs
    python agent.py close <agent> [--force]             close one marked agent now

`reap` closes an agent when the board has shown it "finished, waiting for you" for more
than N minutes (20, or "reaper_minutes" in config.json), its last message is written,
that message does not end on ÉTAT : QUESTION or ÉTAT : PAUSE, and no sub-agent of its
has written since. Names matching KEEP (plus "reaper_keep" in config.json) and the floor
manager are never closed. Every closure goes to reaper.log. Standard library only.
"""
import datetime
import glob
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager

HERE = os.path.dirname(os.path.abspath(__file__))
REGISTRY = os.path.join(HERE, "reaper_registry.json")
LOG = os.path.join(HERE, "reaper.log")
BASE = "http://127.0.0.1:%s" % (os.environ.get("OFFICE_PORT") or "8741")
KEEP = [r"tuteur", r"organisateur d", r"jeu de r[ôo]le"]
MINUTES = 20
_HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _config():
    try:
        with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def kept(name, patterns=None):
    pats = KEEP + list(_config().get("reaper_keep") or []) if patterns is None else patterns
    return any(re.search(p, name or "", re.IGNORECASE) for p in pats)


def log(line):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write("%s %s\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), line))


@contextmanager
def _registry():
    """The list of records, locked, written back on exit."""
    lock = REGISTRY + ".lock"
    deadline = time.time() + 30
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
            break
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(lock) > 120:   # left by a killed run
                    os.remove(lock)
                    continue
            except OSError:
                pass
            if time.time() > deadline:
                raise OSError("reaper registry is locked")
            time.sleep(0.2)
    try:
        try:
            with open(REGISTRY, encoding="utf-8") as f:
                records = json.load(f)
        except FileNotFoundError:
            records = []
        yield records
        with open(REGISTRY + ".tmp", "w", encoding="utf-8") as f:
            json.dump(records[-500:], f, ensure_ascii=False, indent=1)
        os.replace(REGISTRY + ".tmp", REGISTRY)
    finally:
        os.remove(lock)


# ---------------------------------------------------------------- processes (Windows)
def processes():
    """{pid: {"ppid", "name", "cmd", "born" (epoch seconds)}}"""
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
              "Get-CimInstance Win32_Process | ForEach-Object { [pscustomobject]@{"
              "p=$_.ProcessId; pp=$_.ParentProcessId; n=$_.Name; c=$_.CommandLine;"
              "t=$(if ($_.CreationDate) {([DateTimeOffset]$_.CreationDate)"
              ".ToUnixTimeMilliseconds()} else {0}) } } | ConvertTo-Json -Compress")
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                         capture_output=True, timeout=60, check=True,
                         creationflags=_HIDDEN).stdout.decode("utf-8", "replace")
    return {r["p"]: {"ppid": r["pp"], "name": (r["n"] or "").lower(), "cmd": r["c"] or "",
                     "born": (r["t"] or 0) / 1000.0} for r in json.loads(out)}


def _is_window(proc, name):
    return proc["name"] == "cmd.exe" and ('/k "title %s & ' % name) in proc["cmd"]


def find_window(record, procs):
    """The pid of the record's cmd.exe, or None. Once the pid is known only that very
    process matches (same creation time), so a reused pid is never taken for it."""
    if record.get("pid"):
        p = procs.get(record["pid"])
        same = p and _is_window(p, record["name"]) and abs(p["born"] - record["born"]) < 1
        return record["pid"] if same else None
    hits = [pid for pid, p in procs.items() if _is_window(p, record["name"])
            and -5 <= p["born"] - record["launched"] <= 60]
    return hits[0] if len(hits) == 1 else None


def is_under(pid, root, procs):
    seen = set()
    while pid in procs and pid not in seen:
        if pid == root:
            return True
        seen.add(pid)
        pid = procs[pid]["ppid"]
    return False


def kill(pid):
    r = subprocess.run(["taskkill", "/T", "/F", "/PID", str(int(pid))],
                       capture_output=True, creationflags=_HIDDEN)
    return r.returncode == 0


# ---------------------------------------------------------------- marking
def mark(name, cwd, launched, model=None, wait=10):
    """Called by `agent.py new`: remember that this window may be closed later."""
    record = {"name": name, "cwd": cwd, "model": model, "launched": launched, "pid": None, "born": None,
              "session_id": None, "closed": None}
    deadline = time.time() + wait
    while True:
        procs = processes()
        pid = find_window(record, procs)
        if pid or time.time() >= deadline:
            break
        time.sleep(1)
    if pid:
        record.update(pid=pid, born=procs[pid]["born"])
    with _registry() as records:
        records.append(record)
    return record


def closed_record(target):
    """The record (session id, name, model) of a closed agent, by name fragment or id prefix, so that
    `agent.py resume <name>` still works once it has left the board."""
    low = (target or "").lower()
    with _registry() as records:
        for r in reversed(records):
            sid = r.get("session_id")
            if sid and r.get("closed") and (
                    low in r["name"].lower() or (len(low) >= 6 and sid.startswith(low))):
                return r
    return None


# ---------------------------------------------------------------- deciding
def _get(path):
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def final_message(messages):
    """True when the conversation ends on a text of the agent that closes its work: not a
    question to the operator, not a pause waiting for someone."""
    if not messages or messages[-1].get("role") != "assistant":
        return False
    lines = [x.strip() for x in (messages[-1].get("text") or "").splitlines() if x.strip()]
    if not lines:
        return False
    return not re.match(r"[\W_]*[EÉ]TAT\s*:\s*(QUESTION|PAUSE)", lines[-1], re.IGNORECASE)


def subagent_quiet_secs(session_id):
    files = glob.glob(os.path.join(os.path.expanduser("~"), ".claude", "projects", "*",
                                   session_id, "**", "*.jsonl"), recursive=True)
    return time.time() - max(map(os.path.getmtime, files)) if files else float("inf")


def why_not(agent, minutes, messages, quiet_secs):
    """None when this finished agent may be closed, else the reason to leave it."""
    if agent.get("is_manager") or kept(agent.get("task")):
        return "protected"
    if agent.get("state") != "waiting" or agent.get("activity") != "finished, waiting for you":
        return "not finished"
    if (agent.get("state_secs") or 0) <= minutes * 60:
        return "finished less than %g min ago" % minutes
    if not final_message(messages):
        return "no final message (or it asks a question / waits)"
    if quiet_secs <= minutes * 60:
        return "a sub-agent wrote recently"
    return None


def _close(record, pid, how):
    if not kill(pid):
        log("FAILED to close '%s' (cmd pid %d)" % (record["name"], pid))
        return False
    record["closed"] = time.time()
    log("closed '%s' (cmd pid %d, session %s): %s. Reopen: agent.py resume %s"
        % (record["name"], pid, record.get("session_id") or "-", how,
           record.get("session_id") or "-"))
    return True


def _pairs(records, agents, procs):
    """(record, cmd pid, board agent or None) for every marked window still open."""
    for r in records:
        if r.get("closed"):
            continue
        pid = find_window(r, procs)
        if not pid:
            continue
        r.update(pid=pid, born=procs[pid]["born"])
        inside = [a for a in agents if a.get("pid") and is_under(a["pid"], pid, procs)]
        if len(inside) == 1:
            r["session_id"] = inside[0]["session_id"]
        yield r, pid, inside[0] if len(inside) == 1 else None


def reap(minutes=None, dry_run=False):
    minutes = float(_config().get("reaper_minutes", MINUTES)) if minutes is None else minutes
    agents = _get("/api/agents")["agents"]
    with _registry() as records:
        if not any(not r.get("closed") for r in records):
            return []
        procs = processes()
        done = []
        for r, pid, a in _pairs(records, agents, procs):
            if a is None or kept(r["name"]):
                continue
            sid = a["session_id"]
            c = _get("/api/conversation?target=%s&limit=1" % urllib.parse.quote(sid))
            reason = why_not(a, minutes, c.get("messages"), subagent_quiet_secs(sid))
            if reason:
                if dry_run:
                    print("keep  %s: %s" % (r["name"], reason))
                continue
            if dry_run:
                print("would close  %s (cmd pid %d)" % (r["name"], pid))
            elif _close(r, pid, "finished for %d min" % (a["state_secs"] // 60)):
                done.append(r["name"])
        return done


def close(target, force=False):
    """(ok, message) for `agent.py close`."""
    low = (target or "").strip().lower()
    if not low:
        return False, "usage: close <agent> [--force]"
    agents = _get("/api/agents")["agents"]
    with _registry() as records:
        found = list(_pairs(records, agents, processes()))
        hits = [(r, pid, a) for r, pid, a in found if r["name"].lower() == low] or [
            (r, pid, a) for r, pid, a in found
            if low in r["name"].lower() or (a and (
                low in (a.get("task") or "").lower()
                or (len(low) >= 6 and a["session_id"].startswith(low))))]
        if len(hits) != 1:
            return False, ("%d agents started by `new` match %r. Windows opened any other "
                           "way are never closed." % (len(hits), target))
        r, pid, a = hits[0]
        if kept(r["name"]) or (a and (a.get("is_manager") or kept(a.get("task")))):
            return False, "'%s' is protected: it is never closed." % r["name"]
        if a and a.get("state") != "waiting" and not force:
            return False, "'%s' is %s. Add --force to close it anyway." % (r["name"], a["state"])
        if not _close(r, pid, "asked with `close`"):
            return False, "taskkill failed for '%s' (pid %d)" % (r["name"], pid)
        return True, "Closed '%s'. Reopen it with: agent.py resume %s" % (
            r["name"], r.get("session_id") or r["name"])


def main(argv):
    if not argv or argv[0] != "reap":
        print(__doc__.strip())
        return 2
    minutes = float(argv[argv.index("--minutes") + 1]) if "--minutes" in argv else None
    try:
        reap(minutes, "--dry-run" in argv)
    except Exception as e:     # run by a hidden task: the log is the only place to see it
        log("reap failed: %s: %s" % (type(e).__name__, e))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
