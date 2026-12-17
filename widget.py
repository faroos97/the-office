#!/usr/bin/env python3
"""widget.py: the second brain on the Windows desktop.

Two views of the same local data: MOI (what waits between the operator and the floor
manager) and ENTREPRISE (the departments). One window that switches, folds, or splits in
two. Needs pywebview (pip install -r requirements-widget.txt); the rest of The Office
still needs nothing.

    pythonw widget.py

Merging a pull request. Only this process can ask for it, through the window's own
bridge: no server route, no command, no file starts one. Each merge is one
pull request, read again from GitHub at the click, refused when blockers() says so, then
confirmed in a native Windows dialog that names the repository, the number and the title,
and sent with --match-head-commit on the version that was displayed. Never --admin.
What this cannot prevent: a program running under the same Windows account can use `gh`
by itself, or click for the operator. Only a separate account or a GitHub branch rule can.

Answering a question works the same way: a click here, then reply.py types the answer into
the console of the session that asked. An answer that has to wait is held in memory only.
Its text is also kept in office.db so that it is never lost, but nothing is ever sent from
there: after a restart the operator has to click again. With a "phone" entry in
second_brain.json, one paired phone can also answer, through phone.py: it puts the answer
in the same waiting line, after the same checks, and can do nothing else.
"""
import contextlib
import ctypes
import glob
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from ctypes import wintypes

import brain
import phone
import prs
import reply
import transcripts
import tree

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "widget.html")
LOG = os.path.join(HERE, "widget.log")
PROJECTS = os.path.join(os.path.expanduser("~"), ".claude", "projects")
WAITS = ("permission", "decision")      # an agent that waits for the operator
SESSIONS = os.path.join(os.path.expanduser("~"), ".claude", "sessions")
MODES = ("default", "acceptEdits", "plan", "auto")   # never a mode that skips permissions
START_WAIT = 90              # seconds a window we just opened has to show up
TICK = 4                     # seconds between two readings of the board
PR_EVERY = 120               # seconds between two readings of GitHub
TURN_WAIT = 15               # seconds a session gets to say it took the last answer
CONFIRM_MAX = 120            # a confirmation left open longer is refused
VIEWS = ("moi", "ent")
NAME = "Local\\TheOfficeSecondBrain"           # one widget per Windows session
_HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log(text):
    with contextlib.suppress(OSError):
        if os.path.exists(LOG) and os.path.getsize(LOG) > 1_000_000:
            os.replace(LOG, LOG + ".old")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))


def files_used():
    """The page and the modules this program runs, not the rest of The Office."""
    mine = {os.path.abspath(f) for f in (getattr(m, "__file__", None)
                                         for m in list(sys.modules.values())) if f}
    return sorted(f for f in mine if os.path.dirname(f) == HERE) + [PAGE]


def files_stamp(files):
    """(size, time) of each file, None for one that cannot be read."""
    out = []
    for p in files:
        try:
            st = os.stat(p)
            out.append((st.st_size, st.st_mtime_ns))
        except OSError:
            out.append(None)
    return out


def files_hash(files):
    h = hashlib.sha256()
    for p in files:
        try:
            with open(p, "rb") as f:
                h.update(hashlib.sha256(f.read()).digest())
        except FileNotFoundError:                    # an update can remove a module
            h.update(b"missing")
    return h.digest()


def version(run=subprocess.run):
    """{"id", "at"}: the commit this copy is on and its time. Without git, the date of the
    newest file."""
    with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
        r = run(["git", "-C", HERE, "log", "-1", "--format=%h %ct"], capture_output=True,
                text=True, timeout=10, creationflags=_HIDDEN)
        sha, at = (r.stdout or "").split()
        return {"id": sha, "at": int(at)}
    return {"id": "", "at": max((s[1] for s in files_stamp(files_used()) if s), default=0) // 10**9}


def git(cwd, *args):
    """(exit code, output) of a git command that only reads. Never raises."""
    try:
        r = subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false",
                            "-C", cwd, *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=10, creationflags=_HIDDEN)
        return r.returncode, r.stdout or ""
    except (OSError, ValueError, subprocess.SubprocessError):
        return 1, ""


def left_behind(repo, branch, sha, places, git=git):
    """(left, sure): what this PC still has for a pull request and GitHub does not. `left`
    is None when nothing of that branch is found in the copies near `places`, else a list:
    commits made after `sha` (on the branch, on another local branch built on it, or in a
    folder on no branch), what was put aside (stash), files changed or never added (what git
    ignores does not count). `sure` is False when something could not be compared, so an
    empty list is then no proof."""
    out, found, sure, seen = [], False, True, set()
    ref, remote = "refs/heads/" + branch, "refs/remotes/origin/" + branch

    def say(n, one, many, where=""):
        if n:
            out.append("%d %s%s" % (n, many if n > 1 else one, where))
    for place in places:
        code, url = git(place, "remote", "get-url", "origin")
        if code or not re.search(r"[/:]%s(\.git)?/?$" % re.escape(repo), url.strip(), re.I):
            continue
        code, common = git(place, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if code or common in seen:
            continue
        seen.add(common)
        known = not git(place, "cat-file", "-e", sha + "^{commit}")[0]
        code, refs = git(place, "for-each-ref", "--format=%(refname) %(upstream)", "refs/heads")
        sure = sure and not code
        refs = [r.partition(" ")[::2] for r in refs.splitlines()]
        mine = [r for r, up in refs if r == ref or up == remote]
        if known:
            code, on = git(place, "for-each-ref", "--contains", sha, "--format=%(refname)",
                           "refs/heads")
            sure = sure and not code
            others = [r for r in on.splitlines() if r not in mine]
        else:                                      # this copy never saw the version shown
            others, sure = [], sure and not mine
        found = found or bool(mine)
        for r in mine * known:
            code, n = git(place, "rev-list", "--count", r, "^" + sha)
            sure = sure and not code
            say(int(n or 0), "commit pas sur GitHub", "commits pas sur GitHub",
                "" if r == ref else " (branche locale « %s »)" % r[11:])
        for r in others:
            code, n = git(place, "rev-list", "--count", r, "^" + sha, "--not", "--remotes")
            sure = sure and not code
            say(int(n or 0), "commit pas sur GitHub", "commits pas sur GitHub",
                " (branche locale « %s »)" % r[11:])
            found = found or bool(int(n or 0))
        code, aside = git(place, "stash", "list", "--format=%gs")
        sure = sure and not code
        names = [r[11:] for r in mine] or [branch]
        n = sum(a.startswith(("WIP on %s:" % b, "On %s:" % b))
                for a in aside.splitlines() for b in names)
        say(n, "remise de côté (git stash)", "remises de côté (git stash)")
        found = found or n > 0
        code, trees = git(place, "worktree", "list", "--porcelain")
        sure = sure and not code
        for lines in filter(None, (t.splitlines() for t in trees.split("\n\n"))):
            folder = lines[0].partition(" ")[2]
            if any(x.startswith("prunable") for x in lines):
                continue                           # its folder was deleted
            busy = _rebasing(folder, git) if "detached" in lines else None
            if "detached" in lines and busy not in mine:
                if busy or not known or git(folder, "merge-base", "--is-ancestor", sha, "HEAD")[0]:
                    continue
                found = True
                code, n = git(folder, "rev-list", "--count", "HEAD", "^" + sha,
                              *["^" + r for r in mine + others], "--not", "--remotes")
                sure = sure and not code
                say(int(n or 0), "commit pas sur GitHub", "commits pas sur GitHub",
                    " (dossier sans branche)")
            elif "detached" not in lines and not any("branch " + r in lines for r in mine):
                continue
            code, changed = git(folder, "status", "--porcelain", "--untracked-files=all")
            sure, changed = sure and not code, changed.splitlines()
            new = sum(c.startswith("??") for c in changed)
            say(len(changed) - new, "fichier modifié", "fichiers modifiés")
            say(new, "nouveau fichier jamais ajouté à git",
                "nouveaux fichiers jamais ajoutés à git")
    return (out if found else None), sure


def _rebasing(folder, git):
    """The branch a folder is in the middle of rebasing: git lists it as detached."""
    for name in ("rebase-merge", "rebase-apply"):
        path = git(folder, "rev-parse", "--path-format=absolute", "--git-path",
                   name + "/head-name")[1].strip()
        with contextlib.suppress(OSError, ValueError):
            with open(path, encoding="utf-8") as f:
                name = f.read().strip()
            if name.startswith("refs/heads/"):     # else it was on no branch before either
                return name
    return None


def transcript_of(sid):
    found = glob.glob(os.path.join(PROJECTS, "*", glob.escape(sid) + ".jsonl")) if sid else []
    return max(found, key=os.path.getmtime) if found else None


# ---------------------------------------------------------------- the floor manager
def find_session(sid, title=None, alive=None):
    """{"pid", "sid", "status", "since", "twins"} of an open Claude Code session, by its id
    or else by its exact name, from the files Claude Code itself keeps. Needs no server.
    None when it is not open. `status` is idle, busy or waiting (a permission or another
    prompt), `since` when it changed. When several windows hold it, the one started last is
    meant, always, and `twins` counts the others."""
    same, named = [], []
    for path in glob.glob(os.path.join(SESSIONS, "*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                s = json.load(f)
            pid = int(s["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        mine = bool(sid) and s.get("sessionId") == sid
        if (mine or (title and s.get("name") == title)) \
                and (alive or is_claude)(pid, s.get("procStart")):
            (same if mine else named).append({
                "pid": pid, "sid": s.get("sessionId"), "status": s.get("status"),
                "since": _number(s.get("statusUpdatedAt")) / 1000,
                "started": _number(s.get("startedAt"))})
    found = sorted(same or named, key=lambda g: (g["started"], g["pid"]))
    if not found:
        return None
    return dict(found[-1], twins=sum(g["sid"] == found[-1]["sid"] for g in found) - 1)


def sessions():
    """{session id: status} of every open Claude Code window, from its own files."""
    out = {}
    for path in glob.glob(os.path.join(SESSIONS, "*.json")):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError, AttributeError):
            with open(path, encoding="utf-8") as f:
                s = json.load(f)
            if s.get("sessionId") and is_claude(int(s["pid"]), s.get("procStart")) \
                    and out.get(s["sessionId"]) != "busy":
                out[s["sessionId"]] = s.get("status")
    return out


def _number(v):
    return v if isinstance(v, (int, float)) else 0


def live_session(sid, title=None):
    got = find_session(sid, title)
    return got and got["pid"]


def last_settings(path):
    """(model, permission mode) a session was last used with, read from its transcript."""
    model = mode = None
    with open(path, "rb") as f:
        f.seek(max(0, os.path.getsize(path) - 4_000_000))
        for line in f.read().decode("utf-8", "replace").splitlines():
            if '"permissionMode"' not in line and '"assistant"' not in line:
                continue
            with contextlib.suppress(ValueError, AttributeError):
                d = json.loads(line)
                mode = d.get("permissionMode") or mode
                if d.get("type") == "assistant":
                    got = (d.get("message") or {}).get("model")
                    model = got if str(got).startswith("claude") else model
    return model, mode


def resume_command(sid, title, model, mode):
    """(arguments, folder, window name) that reopen a session: the same conversation, the
    same model and the same permission mode. A mode that skips permissions is dropped."""
    import models
    import office
    folder, path = office._transcript_cwd(sid)
    if not path or not folder or not os.path.isdir(folder):
        return None
    was = last_settings(path)
    model, mode = model or was[0], mode or was[1]
    name = models.short_name(title or "Orchestrateur")
    args = [office._claude_bin(), "--resume", sid, "--name", name]
    if model and models.valid_model(model):
        args += ["--model", model]
    if mode in MODES:
        args += ["--permission-mode", mode]
    return args, folder, name


# ---------------------------------------------------------------- the data
def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", tree._key(text)).strip("-")


class Store:
    """Reads everything the page shows. `run` is gh, replaced in the tests."""

    def __init__(self, cfg=None, run=prs.gh, port=None):
        self.cfg = brain.config() if cfg is None else cfg
        self.run = run
        self.names = brain.aliases(self.cfg)
        self.repos = [r["repo"] if isinstance(r, dict) else r for r in self.cfg.get("repos") or []]
        self.repos = [r for r in self.repos if isinstance(r, str) and prs.valid(r, 1)]
        self.source = self.cfg.get("source_dir") or HERE
        self.base = "http://127.0.0.1:%d" % int(port or self.cfg.get("port") or 8741)
        self.departments, self.rules = [], []
        self.read_departments()
        self.open = {}           # (repo, number) -> pull request
        self.past = {}           # (repo, number) -> MERGED | CLOSED, as GitHub answered
        self.pr_error, self.pr_read, self.pr_tried = {}, {}, 0
        self.board, self.board_at = None, 0
        self.lock, self.merging = threading.RLock(), threading.Lock()
        self.snapshot, self.rev, self.refreshed = {}, "", 0
        self.starting, self.launched = threading.Lock(), 0
        self.met = set()                # every session seen open since the start
        self.sends, self.replying = {}, threading.Lock()     # answers on their way, by number
        self.recovering, self.recovered = threading.Lock(), False
        self.building = threading.Lock()         # one refresh at a time: the last one is right
        self.type = reply.send
        self.entered = {}                        # session -> when its last answer left
        self.refused, self.scopes = {}, None     # (repo, number) -> version GitHub refused

    def read_departments(self):
        """The departments come from The Office's own departments.json and nowhere else.
        second_brain.json only adds rules: what belongs to a department, or to a topic
        inside it ("topic"), which has no lead of its own."""
        known = tree.load_departments(os.path.join(self.source, "departments.json"))
        self.departments, rules = known["departments"], []
        ids = {d["id"] for d in self.departments}
        for r in self.cfg.get("rules") or []:
            if not isinstance(r, dict) or r.get("dept") not in ids:
                log("rule ignored, unknown department: %s" % str(r)[:120])
                continue
            topic = str(r.get("topic") or "")[:40]
            rules.append(dict(
                {k: [str(v) for v in r.get(k) or []] for k in ("words", "folders", "prs")},
                id=r["dept"] + ("/" + slug(topic) if topic else ""), topic=topic,
                agents=[], includes=[]))
        self.rules = sorted(rules, key=lambda r: not r["topic"])     # the precise one first

    @property
    def pr_at(self):
        """When the oldest of the pull request lists was really read, 0 when one never was."""
        return min((self.pr_read.get(r, 0) for r in self.repos), default=self.pr_tried)

    # -------- readings
    def read_board(self):
        try:
            with urllib.request.urlopen(self.base + "/api/agents", timeout=4) as r:
                self.board, self.board_at = json.loads(r.read().decode("utf-8")), time.time()
        except (OSError, ValueError):
            if time.time() - self.board_at > 30:
                self.board = None

    def read_prs(self):
        now = time.time()
        self.read_departments()
        for repo in self.repos:
            try:
                got = [prs.shape(raw, repo, now, self.rules)
                       for raw in prs.fetch_all(repo, self.run)]
            except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
                self.pr_error[repo] = prs.clean(e)
                continue
            with self.lock:
                self.pr_error.pop(repo, None)
                self.pr_read[repo] = now
                self.open = {k: v for k, v in self.open.items() if k[0] != repo}
                self.open.update({(repo, p["number"]): p for p in got})
        self.pr_tried = now
        if any(p["workflow"] for p in self.open.values()):
            with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
                self.scopes = prs.scopes(self.run)
        self.settle()

    def settle(self):
        """Close the questions GitHub itself answered."""
        with brain.connect() as conn:
            refs = {(repo, n) for r in conn.execute(
                "SELECT refs FROM brain_items WHERE state='open' AND refs!='[]'")
                for repo, n in json.loads(r["refs"]) if repo in self.repos}
        for repo, n in refs:
            if (repo, n) in self.open or (repo, n) in self.past or repo in self.pr_error:
                continue
            with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
                state = prs.fetch_one(repo, n, self.run).get("state")
                if state in ("MERGED", "CLOSED"):
                    self.past[(repo, n)] = state
        with brain.connect() as conn:
            brain.pr_facts(conn, {**self.past, **dict.fromkeys(self.open, "OPEN")}, self.names)
            brain.regroup(conn)

    def capture(self):
        """Put what the agents' last answers say into the list. The hook does the same at
        the end of each turn; reading it here too costs nothing and misses nothing."""
        if not self.board:
            return
        boss = self.board.get("manager")
        with brain.connect() as conn:
            if boss:
                if brain.get_meta(conn, "brain:manager") != boss:
                    brain.set_meta(conn, "brain:manager", boss)
                path = transcript_of(boss)
                if path:
                    brain.scan(conn, boss, path, self.names)
            for a in self.board.get("agents") or []:
                if a.get("is_manager") or a.get("status") != "decision" \
                        or a.get("source") != "declared" \
                        or brain.excluded(a.get("cwd"), self.cfg):
                    continue
                f = transcripts.facts(transcript_of(a["session_id"]))
                said = tree.declared(f["text"])
                if said and said[0] == "question":
                    brain.agent_question(conn, said[1], f["text"], a["session_id"],
                                         a.get("title"), a.get("cwd"), self.names,
                                         f["text_ts"])

    def closed_agents(self, live=None):
        """The agents The Office started whose window is gone, newest first: closed by the
        reaper, or by anyone else (then the date is the last line of their conversation).
        A conversation that is open again is not closed."""
        here = set(sessions() if live is None else live)
        here |= {a["session_id"] for a in (self.board or {}).get("agents") or []}
        self.met |= here
        try:
            with open(os.path.join(self.source, "reaper_registry.json"), encoding="utf-8") as f:
                got = {r.get("session_id") or i: r for i, r in enumerate(json.load(f))}
        except (OSError, ValueError, AttributeError):
            return []
        records, out = [], []
        for sid, r in got.items():
            if sid in here:
                continue
            path = None if r.get("closed") else transcript_of(r.get("session_id"))
            if r.get("closed"):
                records.append(r)
            elif path and (sid in self.met or time.time() - os.path.getmtime(path) > START_WAIT):
                records.append(dict(r, closed=os.path.getmtime(path)))
        for r in sorted(records, key=lambda r: -r["closed"])[:30]:
            path = transcript_of(r.get("session_id"))
            said = tree.declared(transcripts.facts(path)["text"]) if path else None
            out.append({"name": r["name"], "sid": r.get("session_id"), "closed": r["closed"],
                        "said": said[1] if said else None, "kind": said[0] if said else None,
                        "alive": bool(path),
                        **self.where(self.place(r["name"], r.get("session_id"),
                                                r.get("cwd")))})
        return out

    def place(self, title, sid, cwd):
        """"department", "department/topic" or unsorted. An agent the file names wins."""
        team = tree.department_of(title, sid, cwd, self.departments)
        rule = tree.department_of(title, sid, cwd, self.rules)
        if rule != tree.NO_TEAM and team in (tree.NO_TEAM, rule.partition("/")[0]):
            return rule
        return prs.UNSORTED if team == tree.NO_TEAM else team

    @staticmethod
    def where(place):
        dept, _, topic = place.partition("/")
        return {"dept": dept, "topic": topic}

    def cards(self, refs):
        """The pull requests of a question. A number without a repository is matched to
        the open pull requests that carry it, and the page says so."""
        out = []
        for repo, n in refs:
            if repo:
                got = "open" if (repo, n) in self.open else self.past.get((repo, n), "unknown")
                out.append({"repo": repo, "number": n, "state": got.lower(), "guess": 0})
            else:
                hits = [k for k in self.open if k[1] == n]
                out += [{"repo": k[0], "number": n, "state": "open", "guess": len(hits)}
                        for k in hits] or [{"repo": None, "number": n, "state": "unknown",
                                            "guess": 0}]
        return out

    def leads(self, agents, closed):
        """{department: {"name", "sid"}}: the lead of each department, an agent of it whose
        name starts with the word "Chef". The open one first (of the whole department before
        a topic, waiting for the operator, at work, then the last to move), else the last one known to have existed;
        `sid` is None when it is not open. What is remembered is sorted again each time, so
        a corrected rule corrects it too."""
        def is_lead(name):
            return isinstance(name, str) and re.match(r"chef\b", tree._key(name))
        cwds = {a["session_id"]: a.get("cwd") for a in (self.board or {}).get("agents") or []}
        with brain.connect() as conn:
            try:
                seen = json.loads(brain.get_meta(conn, "brain:leads") or "{}")
            except ValueError:
                seen = {}
            seen = {k: v for k, v in seen.items() if isinstance(v, dict) and is_lead(v.get("name"))} \
                if isinstance(seen, dict) else {}
            out, kept = {}, dict(seen)
            known = [(self.where(self.place(v["name"], v.get("sid"), v.get("cwd")))["dept"],
                      v["name"]) for v in seen.values()] + [(c["dept"], c["name"]) for c in closed]
            for d in self.departments:
                here = [a for a in agents if a["dept"] == d["id"] and is_lead(a["title"])]
                if here:
                    a = max(here, key=lambda a: (not a["topic"], a["status"] in WAITS,
                                                 a["status"] == "travaille", a["since"]))
                    out[d["id"]] = {"name": a["title"], "sid": a["sid"]}
                    kept[d["id"]] = dict(out[d["id"]], cwd=cwds.get(a["sid"]))
                    continue
                name = next((n for n in [n for dept, n in known if dept == d["id"]] + d["agents"]
                             if is_lead(n)), None)
                if name:
                    out[d["id"]] = {"name": name, "sid": None}
            if kept != seen:
                brain.set_meta(conn, "brain:leads", json.dumps(kept))
        return out

    def item_dept(self, x):
        """By its own label, else its pull requests when all agree, else its agent."""
        for known in [d["id"] for d in self.departments] + [r["id"] for r in self.rules]:
            if x["dept"] and x["dept"] in (known, known.partition("/")[2]):
                return known
        got = {self.open[(r, n)]["dept"] for r, n in x["refs"] if (r, n) in self.open}
        if len({g.partition("/")[0] for g in got}) == 1:
            return got.pop() if len(got) == 1 else got.pop().partition("/")[0]
        if x["origin"] == "orchestrateur" and not got and self.cfg.get("center"):
            return self.cfg["center"]              # the floor manager's own question
        return self.place(x["agent"], x["session_id"], x["cwd"]) \
            if x["origin"] == "agent" and not got else prs.UNSORTED

    def refresh(self):
        """Build what the page shows. `rev` changes only when something did."""
        with self.building:
            self.recover()
            return self._refresh()

    def went_on(self, x):
        got = tree.declared(x["said"] or "")
        if got and got[0] == "question":
            return True
        return transcripts.typed_at(transcript_of(x["session_id"])) > x["last_asked"] \
            and not self.still_waits(x["said"])

    def still_waits(self, said):
        """Does this answer pause on the operator ("attend ta réponse")? `operator` in the
        settings is the name agents may use instead."""
        got = tree.declared(said or "")
        own = self.cfg.get("operator")
        names = "|".join(["ta", "ton", "tes", "toi"]
                         + ([re.escape(own)] if own and isinstance(own, str) else []))
        return bool(got) and got[0] == "pause" and bool(
            re.search(r"\b(%s)\b" % names, got[1], re.I))

    def _refresh(self):
        now = time.time()
        with brain.connect() as conn:
            items = brain.items(conn, now)
            waits = {(r["repo"], r["number"]): r["until"]
                     for r in conn.execute("SELECT * FROM brain_pr_wait")}
            boss_sid = brain.get_meta(conn, "brain:manager")
            drafts = {r["key"]: r["value"] for r in conn.execute(
                "SELECT key, value FROM meta WHERE key LIKE 'brain:draft:%'")}
        # one waiting line: a question counts the same whoever asks it
        items["questions"] = sorted(items["questions"] + items.pop("autres"), key=lambda x: (
            not x["remind"], x["old"], -x["last_asked"]))
        for group in items.values():
            for x in group:
                x.update(self.where(self.item_dept(x)), cards=self.cards(x["refs"]),
                         draft=drafts.get("brain:draft:%d" % x["num"], ""))
                send = self.sends.get(x["num"])
                x["send"] = send and {k: send[k] for k in ("state", "note", "say", "to")}
                if x["state"] == "open":
                    x.update(self.answerable(x, boss_sid))
                x.pop("cwd")
        # Left behind: the operator wrote to the agent since, or it asks something else.
        # Another agent waking it, a pause or "done" answers nothing.
        going = [x for x in items["questions"] if x.get("moved") and self.went_on(x)
                 and (x["send"] or {}).get("state") not in ("waiting", "typing", "sent")]
        items["questions"] = [x for x in items["questions"] if x not in going]
        items["depassees"] = going
        live = sessions()
        agents, boss = [], {"here": False}
        for a in (self.board or {}).get("agents") or []:
            got = {"sid": a["session_id"], "title": a.get("title") or a.get("name"),
                   "status": a.get("status"), "question": a.get("question"),
                   "note": a.get("note"), "text": (a.get("text") or "")[:300],
                   "since": int(now - (a.get("wait_secs") or 0)) // 60 * 60,
                   "declared": a.get("source") == "declared",
                   "out": brain.excluded(a.get("cwd"), self.cfg)}
            if got["status"] == "repos" and live.get(got["sid"]) == "busy":
                got.update(status="travaille", note=None)   # the board ages silent work
            if a.get("is_manager"):
                boss = dict(got, here=True)
            else:
                agents.append(dict(got, **self.where(self.place(got["title"], got["sid"],
                                                                a.get("cwd")))))
        sid, title = self.boss_id(boss_sid)
        if not boss["here"]:
            boss["here"] = bool(live_session(sid, title))
        boss.update(sid=sid or boss.get("sid"), known=bool(sid), starting=not boss["here"]
                    and now - self.launched < START_WAIT)
        with self.lock:
            pulls = [dict(p, **self.where(p["dept"]), wait=waits[k] if brain.postponed(waits.get(k), now) else None,
                          blockers=prs.blockers(p, now),
                          on_github=self.refused.get(k) == p["sha"],
                          no_right=p["workflow"] and self.scopes is not None
                          and "workflow" not in self.scopes)
                     for k, p in sorted(self.open.items(), key=lambda kv: kv[1]["opened"],
                                        reverse=True)]
        closed = self.closed_agents(live)
        leads = self.leads(agents, closed)
        # An agent can wait without a question in the list: a permission, a choice on its
        # screen, or no ÉTAT line. A declared question is the list's business, even removed.
        asks = [dict(a, boss=a is boss) for a in [boss] * boss["here"] + agents
                if not a.get("out") and (a.get("status") == "permission" or
                                         a.get("status") == "decision" and not a["declared"])]
        data = {"items": items, "asks": asks, "unread": [r for r in self.repos
                                                         if r not in self.pr_read],
                "prs": pulls, "repos": self.repos, "pr_error": self.pr_error,
                "pr_at": self.pr_at, "board": self.board is not None, "agents": agents,
                "boss": boss, "closed": closed,
                "center": str(self.cfg.get("center") or "direction"),
                "departments": [
                    {"id": d["id"], "label": d["label"],
                     "lead": leads.get(d["id"]),
                     "to_create": d["id"] not in leads and any(
                         tree._key(t).startswith("chef") for t in d["to_create"]),
                     "topics": list({r["id"]: {"id": r["id"].partition("/")[2],
                                               "label": r["topic"]}
                                     for r in self.rules if r["topic"]
                                     and r["id"].startswith(d["id"] + "/")}.values())}
                    for d in self.departments]}
        rev = hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()
        with self.lock:
            self.snapshot, self.rev, self.refreshed = data, rev, now
        return data

    # -------- the floor manager
    def boss_id(self, seen=None):
        """(session id, title): the local setting, else the last manager the board named."""
        own = self.cfg.get("orchestrator")
        own = own if isinstance(own, dict) else {}
        return own.get("session_id") or seen, own.get("title")

    def start_boss(self, show, launch=None):
        """Bring the floor manager's window to the front, or reopen its conversation when
        it is closed. Never a second window: one click at a time, and a window that was
        just opened gets time to report. None when done, else what to tell the operator."""
        if not self.starting.acquire(blocking=False):
            return "L'orchestrateur est déjà en train de s'ouvrir."
        try:
            with brain.connect() as conn:
                sid, title = self.boss_id(brain.get_meta(conn, "brain:manager"))
            # Any live process that holds it, whatever its program is called by now.
            held = find_session(sid, title) or find_session(sid, title, is_alive)
            if held:
                return show(held["pid"])
            if time.time() - self.launched < START_WAIT:
                return "L'orchestrateur est déjà en train de s'ouvrir."
            own = self.cfg.get("orchestrator") or {}
            got = resume_command(sid, title, own.get("model"), own.get("permission_mode")) \
                if sid else None
            if not got:
                return "La conversation de l'orchestrateur est introuvable sur ce PC." \
                       " Vérifie « orchestrator » dans second_brain.json."
            args, folder, name = got
            if launch is None:
                import office
                launch = office._launch
            log("orchestrator: resume %s" % sid)
            launch(args, folder, name)
            self.launched = time.time()
            return None
        except OSError as e:
            return "La fenêtre n'a pas pu s'ouvrir : %s" % prs.clean(e)
        finally:
            self.starting.release()

    # -------- answering
    def target(self, x, seen=None):
        """Who gets the answer: the agent that asked, else the floor manager. An item added
        by hand carries the id of whoever typed it, which says nothing about who waits."""
        if x["origin"] == "agent":
            return {"sid": x["session_id"], "title": None, "to": x["agent"] or "Cet agent"}
        sid, title = self.boss_id(seen)
        return {"sid": sid, "title": title, "to": "Orchestrateur"}

    @staticmethod
    def last_answer(sid, question):
        """(last answer of a session, does it still end on this question)"""
        text = transcripts.facts(transcript_of(sid))["text"] or ""
        said = tree.declared(text)
        return text, bool(said) and said[0] == "question" and transcripts.plain(
            " ".join(said[1].split()))[:brain.TEXT_MAX] == question

    def answerable(self, x, seen):
        who = self.target(x, seen)
        live = find_session(who["sid"], who["title"])
        got = {"to": who["to"], "yes_no": False, "said": "", "moved": False, "confirm": False,
               "twins": live["twins"] if live else 0, "here": bool(live)}
        if x["kind"] == "question":
            text, now = self.last_answer(who["sid"], x["text"])
            got.update(yes_no=reply.yes_no(x["text"]), confirm=reply.risky(x["text"]),
                       moved=x["origin"] == "agent" and not now,
                       said=("…" if len(text) > 6000 else "") + text[-6000:]
                       if now or x["origin"] == "agent" else "")
        return got

    def _item(self, num):
        with brain.connect() as conn:
            r = conn.execute("SELECT * FROM brain_items WHERE num=?", (num,)).fetchone()
            return dict(r) if r else None, brain.get_meta(conn, "brain:manager")

    def reply(self, num, seen, how, text, confirm):
        """Take one answer to send, after a click. `seen` is the question as it was shown.
        `confirm(text)` is asked when the subject is sensitive. {"ok", "text"}"""
        if not isinstance(num, int) or how not in ("oui", "non", "texte", "fait"):
            return {"ok": False, "text": "Cette réponse n'est pas valide."}
        if not self.replying.acquire(blocking=False):
            return {"ok": False, "text": "Une réponse est déjà en train de partir."}
        try:
            return self._reply(num, seen, how, " ".join(str(text or "").split()), confirm)
        finally:
            self.replying.release()

    def _reply(self, num, seen, how, text, confirm):
        def no(why):
            return {"ok": False, "text": why}
        self.recover()
        x, boss = self._item(num)
        if self.sends.get(num, {}).get("state") in ("waiting", "typing", "sent"):
            return no("Cette réponse est déjà en route.")
        if not x or x["state"] != "open" or x["text"] != seen:
            return no("Cette question a changé depuis l'affichage. Relis la fiche.")
        question = x["kind"] == "question"
        if text == {"oui": "Oui", "non": "Non", "fait": "C'est fait"}.get(how):
            text = ""                        # the kept draft of the very same button
        if how != "fait" and not question or how in ("oui", "non") and not reply.yes_no(seen):
            return no("Cette réponse ne va pas avec cet élément.")
        if how == "texte" and not reply.one_line(text):
            return no("Écris d'abord ta réponse.")
        if len(text) > reply.SAY_MAX:
            return no("Ta réponse dépasse %d caractères. Raccourcis-la, ou ouvre la"
                      " conversation." % reply.SAY_MAX)
        who = self.target(x, boss)
        if not who["sid"]:
            return no("La conversation de l'orchestrateur est inconnue sur ce PC.")
        said, now = self.last_answer(who["sid"], seen) if x["origin"] == "agent" else ("", True)
        if not now:
            return no("Cet agent est passé à autre chose. Rien n'a été envoyé.")
        message = reply.compose(how, x, text, numbered=x["origin"] != "agent")
        if question and reply.risky(seen, text) and not confirm(
                "Envoyer cette réponse ?\n\nÀ : %s\n\n%s\n\nOui (Yes) : elle part."
                "\nNon (No) : rien ne part." % (prs.clean(who["to"], 80), message)):
            return no("Rien n'a été envoyé. Ton texte est gardé.")
        say = {"oui": "Oui", "non": "Non", "fait": "C'est fait"}.get(how, "")
        say = ". ".join(p for p in (say, text) if p)
        with brain.connect() as conn:
            brain.set_meta(conn, "brain:draft:%d" % num, text or say)
        self.forget(num)                     # a new click goes to the end of the line
        self.sends[num] = dict(who, num=num, seen=seen, how=how, say=say, message=message,
                               said=said, agent=x["origin"] == "agent", state="waiting", note="", at=0)
        return {"ok": True, "text": "Réponse prise. Elle part dès que %s est au repos."
                                    % prs.clean(who["to"], 60)}

    def cancel(self, num):
        """Take back an answer that has not left. Its text stays in the card."""
        with self.replying:
            if self.sends.get(num, {}).get("state") not in ("waiting", "failed"):
                return False
            self.forget(num)
            return True

    def withdraw(self):
        """The phone was removed: its answers that have not left never will."""
        with self.replying:
            for num in [n for n, s in self.sends.items()
                        if s.get("phone") and s["state"] == "waiting"]:
                self.sends.pop(num)              # never typed: nothing noted in office.db

    # An answer is noted in office.db just before it is typed. A widget that stops before the
    # receipt looks for it when it opens again, instead of showing the question as untouched.
    def forget(self, num):
        self.sends.pop(num, None)
        self._unnote(num)

    @staticmethod
    def _unnote(num):
        with brain.connect() as conn:
            conn.execute("DELETE FROM meta WHERE key=?", ("brain:typed:%d" % num,))

    def recover(self):
        with self.recovering:
            if self.recovered:
                return
            with brain.connect() as conn:
                for r in conn.execute("SELECT m.value, i.state FROM meta m JOIN brain_items i ON"
                                      " m.key='brain:typed:' || i.num").fetchall():
                    if r["state"] == "open":
                        s = json.loads(r["value"])
                        self.sends.setdefault(s["num"], dict(s, state="sent", note=""))
            self.recovered = True

    def pump(self):
        """Move every answer one step. True when something changed."""
        self.recover()
        before = [(s["state"], s["note"]) for s in self.sends.values()]
        for s in list(self.sends.values()):
            if s["state"] in ("waiting", "sent"):
                with self.replying:          # not while a click or a cancel is handled
                    if self.sends.get(s["num"]) is s:
                        try:
                            (self._send if s["state"] == "waiting" else self._check)(s)
                        except OSError as e:
                            if s["state"] == "typing":
                                self._fail(s, "L'envoi s'est interrompu (%s). Regarde sa"
                                              " fenêtre avant de recommencer." % prs.clean(e))
                            elif s["state"] == "sent" and time.time() - s["at"] > reply.RECEIPT_WAIT:
                                self._fail(s, "Sa conversation ne se lit plus. Regarde sa fenêtre"
                                              " avant de recommencer.")
                            else:
                                s["note"] = "Sa fenêtre ne se lit pas pour le moment."
        return before != [(s["state"], s["note"]) for s in self.sends.values()]

    @staticmethod
    def _fail(s, why):
        s.update(state="failed", note=why)
        log("reply Q%d: failed, %s" % (s["num"], why))

    def _good(self, s):
        """Is it still right to send: same open question, same session, at rest."""
        x, _ = self._item(s["num"])
        if not x or x["state"] != "open" or x["text"] != s["seen"] \
                or s["agent"] and self.last_answer(s["sid"], s["seen"]) != (s["said"], True):
            return None
        return find_session(s["sid"], s["title"])

    def _send(self, s):
        for o in self.sends.values():        # one window, one answer at a time, in order
            if o is s:
                break
            if o["sid"] == s["sid"] and o["state"] in ("waiting", "typing", "sent"):
                s["note"] = "Une autre réponse (Q%d) passe avant vers cette conversation." \
                    % o["num"]
                return
        live = find_session(s["sid"], s["title"])
        if not live:
            if not self._item(s["num"])[0] or self._item(s["num"])[0]["state"] != "open":
                return self._fail(s, "Cet élément a été fermé entre-temps. Rien n'a été envoyé.")
            s["note"] = "Sa fenêtre est fermée. La réponse partira quand elle sera rouverte."
            return
        if live["status"] != "idle":
            s["note"] = {"busy": "Au travail. La réponse partira à la fin de son tour.",
                         "waiting": "Sa fenêtre attend une permission ou un choix. Ouvre la"
                                    " conversation pour y répondre : rien n'est envoyé là."}.get(
                live["status"], "Sa fenêtre ne dit pas si elle est au repos.")
            return
        # Its file may still say idle from before the last answer: wait for a newer idle.
        if live["since"] <= self.entered.get(live["sid"], 0) > time.time() - TURN_WAIT:
            s["note"] = "Elle traite la réponse précédente."
            return
        if not self._good(s):
            return self._fail(s, "La question a changé entre-temps. Rien n'a été envoyé.")
        path = transcript_of(live["sid"])
        if not path:
            s["note"] = "Sa conversation est introuvable sur ce PC."
            return
        going = dict(s, path=path, offset=os.path.getsize(path), at=time.time())
        with brain.connect() as conn:
            brain.set_meta(conn, "brain:typed:%d" % s["num"], json.dumps(going))
        s.update(going, state="typing")

        def still_good():
            now = self._good(s)
            return bool(now) and now["pid"] == live["pid"] and now["status"] == "idle"
        got = self.type(live["pid"], s["message"], still_good)
        if got != s.get("got"):                  # it tries again every second or so
            log("reply Q%d to pid %s: %s" % (s["num"], live["pid"], got))
        s["got"] = got
        if got == "sent":
            self.entered[live["sid"]] = time.time()
            s.update(state="sent", note="")
        elif got == "mixed":
            self._fail(s, "Du texte a été tapé dans sa fenêtre au même moment. Les deux textes y"
                          " sont, pas envoyés : ouvre la conversation pour les trier.")
        elif got == "stuck":
            self._fail(s, "Le texte n'a pas pu être vérifié dans sa fenêtre. Il y est peut-être"
                          " écrit sans être envoyé : ouvre la conversation pour regarder.")
        else:
            s.update(state="waiting", note={
                "draft": "Il y a du texte non envoyé dans la fenêtre. Il reste intact. Envoie-le ou"
                         " efface-le, et ta réponse partira.",
                "elsewhere": "Sa fenêtre montre un de ses agents, pas sa conversation. Ouvre-la et"
                             " choisis « main » en bas : ta réponse partira ensuite.",
                "busy": "Je ne reconnais pas l'invite dans sa fenêtre, donc je n'y écris rien."
                        " Ouvre la conversation pour regarder."}.get(got, "Nouvelle vérification."))
            self._unnote(s["num"])

    def _check(self, s):
        if reply.received(s["path"], s["offset"], s["message"]):
            with brain.connect() as conn:
                brain.close(conn, s["num"], "fait" if s["how"] == "fait" else "reponse",
                            s["say"])
                conn.execute("DELETE FROM meta WHERE key IN (?,?)", (
                    "brain:draft:%d" % s["num"], "brain:typed:%d" % s["num"]))
            s.update(state="received", note="")
            log("reply Q%d: received" % s["num"])
        elif time.time() - s["at"] > reply.RECEIPT_WAIT:
            self._fail(s, "Aucune trace de ta réponse dans sa conversation. Regarde sa fenêtre"
                          " avant de recommencer.")

    # -------- merging, one at a time
    def merge(self, repo, number, sha, confirm):
        """Merge one pull request after `confirm(text)`. {"ok", "text"}"""
        if repo not in self.repos or not prs.valid(repo, number) or not isinstance(sha, str):
            return {"ok": False, "text": "Cette PR ne fait pas partie des dépôts suivis."}
        if not self.merging.acquire(blocking=False):
            return {"ok": False, "text": "Une fusion est déjà en cours. Une à la fois."}
        try:
            return self._merge(repo, number, sha, confirm)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
            return {"ok": False, "text": "GitHub n'a pas répondu comme prévu. Vérifie la PR sur"
                                         " GitHub avant de recommencer.",
                    "tech": prs.clean(e, 600)}
        finally:
            self.merging.release()

    def places(self):
        """The folders where agents work or worked: where a copy of a repository can be."""
        cwds = [a.get("cwd") for a in (self.board or {}).get("agents") or []]
        with contextlib.suppress(OSError, ValueError, AttributeError):
            with open(os.path.join(self.source, "reaper_registry.json"), encoding="utf-8") as f:
                cwds += [r.get("cwd") for r in json.load(f)][::-1]
        out = [c for c in dict.fromkeys([HERE] + cwds) if c and os.path.isdir(c)][:40]
        for c in list(out):                        # a repository inside the folder, or above
            with contextlib.suppress(OSError):
                out += [f.path for f in os.scandir(c) if os.path.exists(os.path.join(f.path, ".git"))]
        return list(dict.fromkeys(out))[:100]

    def _merge(self, repo, number, sha, confirm):
        pr = prs.shape(prs.fetch_one(repo, number, self.run), repo, time.time(),
                       self.rules)
        with self.lock:
            if pr["state"] == "OPEN":
                self.open[(repo, number)] = pr
        if pr["sha"] != sha:
            return {"ok": False, "text": "Cette PR a changé depuis l'affichage. Relis la fiche,"
                                         " puis recommence."}
        why = prs.blockers(pr, time.time())
        if why:
            return {"ok": False, "text": why[0]}
        ci = {"ok": "CI réussie (%s)." % ", ".join(pr["ci"]["names"])[:120],
              "none": "ATTENTION : AUCUNE CI. Aucun test automatique n'a tourné sur cette PR."}
        safe = "Sécurité : vérifiée." if pr["security"]["verified"] \
            else "Sécurité : non vérifiée."
        left, sure = left_behind(repo, pr["branch"], sha, self.places())
        local = "Travail local : cette branche n'a pas été trouvée dans les dossiers des agents." \
            " Rien n'est vérifié." if left is None \
            else "ATTENTION : TRAVAIL LOCAL PAS VÉRIFIÉ. Ce PC a une copie de cette branche," \
            " mais git n'a pas pu la comparer à GitHub." if not left and not sure \
            else "Travail local : rien trouvé pour cette branche sur ce PC. Ce n'est pas une preuve." if not left else \
            "ATTENTION : TRAVAIL PAS ENVOYÉ. Ce PC a encore pour cette PR : %s. Cette fusion" \
            " ne les prendra pas." % ", ".join(left)
        if not confirm("Fusionner cette PR ?\n\nDépôt : %s\nNuméro : #%d\nTitre : %s\n\n"
                       "Vers : %s\nVersion : %s\n%s\n%s\n%s\n\nOui (Yes) : la fusion part tout de suite."
                       "\nNon (No) : rien ne change." % (repo, number, pr["title"], pr["base"],
                                                   sha[:10], ci[pr["ci"]["state"]], safe,
                                                   local)):
            return {"ok": False, "text": "Rien n'a été fusionné."}
        if time.time() - pr["fetched"] > CONFIRM_MAX:
            return {"ok": False, "text": "La confirmation est restée ouverte trop longtemps."
                                         " Recommence."}
        how = next((r.get("method") for r in self.cfg.get("repos") or []
                    if isinstance(r, dict) and r.get("repo") == repo), None)
        code, _, err = self.run(["pr", "merge", str(number), "-R", repo,
                                 "--merge" if how == "merge" else "--squash",
                                 "--match-head-commit", sha])
        state = prs.fetch_one(repo, number, self.run).get("state")
        log("merge %s#%d %s: exit %s, state %s" % (repo, number, sha, code, state))
        if state != "MERGED":
            text, on_github = prs.refusal(err)
            if on_github:
                self.refused[(repo, number)] = sha
            return {"ok": False, "text": text, "tech": prs.clean(err, 600)}
        with self.lock:
            self.open.pop((repo, number), None)
            self.past[(repo, number)] = "MERGED"
        self.settle()
        return {"ok": True, "text": "%s #%d est fusionnée." % (repo.split("/")[1], number)}


# ---------------------------------------------------------------- Windows
if sys.platform == "win32":
    # Our own copies: pywebview calls ctypes.windll.user32 its own way, and types declared
    # there would break it (SetWindowPos with None: the window could not be dragged).
    _u, _k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32", use_last_error=True)
    _u.GetAncestor.restype = _u.GetForegroundWindow.restype = wintypes.HWND
    _u.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    _k.GetConsoleWindow.restype = wintypes.HWND
    _u.MessageBoxW.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)
    _u.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND) + (ctypes.c_int,) * 4 \
        + (wintypes.UINT,)
    _k.CreateMutexW.restype = _k.CreateEventW.restype = _k.OpenProcess.restype = wintypes.HANDLE
    _k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    _k.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                              ctypes.POINTER(wintypes.DWORD))
    _k.CloseHandle.argtypes = _k.SetEvent.argtypes = (wintypes.HANDLE,)
    _k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _u.MonitorFromPoint.restype = wintypes.HMONITOR
    _u.MonitorFromPoint.argtypes = (wintypes.POINT, wintypes.DWORD)
    _u.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.c_void_p)
    _u.GetAsyncKeyState.restype = ctypes.c_short
    _k.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.c_void_p,) * 4
    for _f in (_u.IsIconic, _u.SetForegroundWindow, _u.GetDpiForWindow):
        _f.argtypes = (wintypes.HWND,)


# An update of Claude Code renames the program of the sessions that are open.
_CLAUDE = re.compile(r"(?:claude|node)\.exe|claude\.exe\.old\.\d+\.\d+", re.I)


def _process(pid):
    """(program name, start time as Windows counts it) of a live process, else None."""
    h = _k.OpenProcess(0x1000, False, pid)
    if not h:
        return None
    try:
        code, size = wintypes.DWORD(), wintypes.DWORD(1024)
        path, times = ctypes.create_unicode_buffer(1024), (ctypes.c_ulonglong * 4)()
        _k.GetExitCodeProcess(h, ctypes.byref(code))
        if code.value != 259:
            return None
        _k.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size))
        ok = _k.GetProcessTimes(h, *(ctypes.byref(times, 8 * i) for i in range(4)))
        return os.path.basename(path.value), times[0] if ok else None
    finally:
        _k.CloseHandle(h)


def is_alive(pid, start=None):
    """Is this the process that wrote `start` (procStart) in its session file? Windows gives
    old numbers to new programs. Without `start`, only its name can tell."""
    got = _process(pid)
    if not got:
        return False
    return str(got[1]) == str(start) if start else bool(_CLAUDE.fullmatch(got[0]))


def is_claude(pid, start=None):
    """The same, and its program is Claude Code: the only kind of window to type into."""
    got = _process(pid)
    return bool(got and _CLAUDE.fullmatch(got[0]) and (not start or str(got[1]) == str(start)))


def confirm_native(text, owner=None, title="Second brain : fusion d'une PR"):
    """A real Windows dialog, "Non" by default. True only for a click on Oui."""
    flags = 0x4 | 0x30 | 0x100 | 0x10000 | 0x40000   # yes/no, warning, default no, front
    return _u.MessageBoxW(owner, text, title, flags) == 6


def _title(hwnd):
    b = ctypes.create_unicode_buffer(300)
    _u.GetWindowTextW(wintypes.HWND(hwnd), b, 300)
    return b.value


def show_terminal(pid):
    """Bring the terminal window of one Claude Code process to the front. None when it
    worked, else what to tell the operator."""
    with reply.LOCK:
        _k.FreeConsole()
        if not _k.AttachConsole(int(pid)):
            return "La fenêtre de cette session est introuvable."
        b = ctypes.create_unicode_buffer(300)
        _k.GetConsoleTitleW(b, 300)
        hwnd = _u.GetAncestor(_k.GetConsoleWindow(), 3)
        _k.FreeConsole()
    if not hwnd:
        return "La fenêtre de cette session est introuvable."
    if _u.IsIconic(hwnd):
        _u.ShowWindow(wintypes.HWND(hwnd), 9)
    _u.SetForegroundWindow(hwnd)
    time.sleep(0.3)
    if _u.GetForegroundWindow() != hwnd:
        return "Windows a refusé de mettre la fenêtre devant. Elle clignote dans la barre."
    if b.value and _title(hwnd)[:20] != b.value[:20]:
        return "La fenêtre est devant, sur un autre onglet. Choisis l'onglet « %s »." \
            % b.value[:60]
    return None


class _Monitor(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("all", wintypes.RECT), ("work", wintypes.RECT),
                ("flags", wintypes.DWORD)]


def _monitor(corner=None):
    at = wintypes.POINT(corner[0] - 1, corner[1] - 1) if corner else wintypes.POINT(0, 0)
    m = _Monitor(ctypes.sizeof(_Monitor))
    _u.GetMonitorInfoW(_u.MonitorFromPoint(at, 2 if corner else 1), ctypes.byref(m))
    return m


def work_area(corner=None):
    """The usable part of the screen nearest to a bottom right corner, else of the main one."""
    r = _monitor(corner).work
    return r.left, r.top, r.right, r.bottom


def screen_size():
    """The whole main screen, the same with or without its taskbar."""
    r = _monitor().all
    return r.right - r.left, r.bottom - r.top


FORMATS = ("fold", "compact", "bar", "wide")
SIZES = {"fold": (344, 44), "compact": (344, 460), "bar": (430, 0),
         "moi": (1610, 846), "ent": (1780, 846)}
NARROW = 1000                # a screen under this width gets the large format in one column


def geometry(fmt, view, corner, area, scale=1.0):
    """(x, y, w, h) of a window whose bottom right corner stays at `corner`, always whole
    inside the work area."""
    left, top, right, bottom = area
    w, h = (int(v * scale) for v in SIZES[view if fmt == "wide" else fmt])
    if fmt == "bar":                     # the whole height: only its side can change
        return max(left, min(corner[0] if corner else right, right) - w), top, w, bottom - top
    if fmt == "wide" and right - left - 16 < NARROW * scale:
        h = bottom - top                 # one column: all the height helps
    w, h = min(w, right - left - 16), min(h, bottom - top - 16)
    x, y = (corner[0] - w, corner[1] - h) if corner else (right - 20 - w, bottom - 16 - h)
    return max(left + 8, min(x, right - 8 - w)), max(top + 8, min(y, bottom - 8 - h)), w, h


class Pane:
    """One window and what it shows."""

    def __init__(self, app, key, view):
        self.app, self.key, self.view, self.fmt = app, key, view, "compact"
        self.window, self.placed, self.screen, self.dpi = None, None, None, 0
        self.corners = {}                # the side bar has its own place
        self.held = False                # the operator has taken the top bar

    @property
    def hwnd(self):
        return self.window.native.Handle.ToInt64()

    def rect(self):
        r = wintypes.RECT()
        _u.GetWindowRect(wintypes.HWND(self.hwnd), ctypes.byref(r))
        return r.left, r.top, r.right - r.left, r.bottom - r.top

    def _dragged(self):
        """Note where the operator left the window. True when it has moved. Only the top bar
        moves it: Windows also does, when a screen comes or goes, and that is no choice."""
        held, self.held = self.held, False
        if not held or not self.placed or _u.IsIconic(self.hwnd) or self._other_screen():
            return False
        now = self.rect()
        if now[:2] == self.placed[:2]:
            return False
        self.placed = now
        self.corners[self._where()] = now[0] + now[2], now[1] + now[3]
        return True

    def _where(self):
        """The name of the place: a small remote screen has its own, beside the usual one."""
        return "%s@%dx%d" % (("bar" if self.fmt == "bar" else "free",) + screen_size())

    def _corner(self):
        name = self._where()
        return self.corners.get(name) or self.corners.get(name.partition("@")[0])

    def _other_screen(self):
        """Has the screen itself changed, as when a remote desktop opens? Windows then moves
        the window: that is not a drag, and the operator's own place is kept for later."""
        return bool(self.screen) and (work_area(self._corner()), work_area()) != self.screen

    def settle(self):
        """After a drag: keep the place, and bring back what hangs out of the screen."""
        if _u.GetAsyncKeyState(1) < 0 or _u.GetAsyncKeyState(2) < 0:
            return                       # still in the operator's hand
        if not self.placed or _u.IsIconic(self.hwnd):
            return
        if self._dragged():
            self.place(self.fmt)
            log("moved to %d, %d" % self.placed[:2])
        elif self._other_screen() or self.rect() != self.placed \
                or _u.GetDpiForWindow(self.hwnd) != self.dpi:
            self.place(self.fmt)         # moved by Windows: back to the operator's place

    def place(self, fmt):
        self._dragged()
        self.fmt = fmt
        corner = self._corner()
        self.screen = work_area(corner), work_area()
        front = wintypes.HWND(-1 if self.app.pinned(fmt) else -2)
        for _ in range(2):               # the other monitor may have another scale
            self.dpi = _u.GetDpiForWindow(self.hwnd)
            x, y, w, h = geometry(fmt, self.view, corner, self.screen[0], self.dpi / 96 or 1)
            _u.SetWindowPos(self.hwnd, front, x, y, w, h, 0x50)  # shown, focus left alone
            if _u.GetDpiForWindow(self.hwnd) == self.dpi:
                break
        self.placed = self.rect()
        self.app.save_places()

    def front(self):
        """Over every window, pinned or not."""
        if _u.IsIconic(self.hwnd):
            _u.ShowWindow(wintypes.HWND(self.hwnd), 9)
        _u.SetWindowPos(self.hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x53)
        self.place(self.fmt)
        _u.SetForegroundWindow(self.hwnd)


class Bridge:
    """What the page may call. pywebview exposes the public methods of this object to
    its own window only; everything else stays behind an underscore."""

    def __init__(self, pane):
        self._pane, self._app = pane, pane.app

    def hello(self):
        p = self._pane
        return {"view": p.view, "fmt": p.fmt, "split": self._app.split,
                "pin": self._app.pinned(p.fmt), "version": self._app.version,
                "old": self._app.old()}

    def state(self, rev):
        self._pane.settle()
        s = self._app.store
        with s.lock:
            return {"same": True} if rev == s.rev else {"rev": s.rev, "data": s.snapshot}

    def show(self, view, fmt):
        if view in VIEWS and fmt in FORMATS:
            if not self._app.split:
                self._pane.view = view
            self._pane.place(fmt)
        return self.hello()

    def grab(self):
        self._pane.held = True

    def moved(self):
        self._pane.held = True
        self._pane.settle()

    def pin(self, on):
        self._app.pin(self._pane.fmt, on)
        return self.hello()

    def separate(self):
        return self._app.separate(self._pane)

    def reunite(self):
        return self._app.reunite(self._pane)

    def quit(self):
        self._app.quit()

    def reload_prs(self):
        self._app.wake(prs_too=True)

    def open_pr(self, repo, number):
        if repo in self._app.store.repos and prs.valid(repo, number):
            webbrowser.open(prs.link(repo, number))

    def open_session(self, sid):
        return self._app.open_session(sid)

    def start_boss(self):
        got = self._app.store.start_boss(show_terminal)
        self._app.wake()
        return got

    def reply(self, num, seen, how, text):
        got = self._app.store.reply(num, seen, how, text, lambda t: confirm_native(
            t, self._pane.hwnd, "Second brain : envoi d'une réponse"))
        self._app.store.refresh()
        self._app.send_now.set()
        return got

    def cancel_reply(self, num):
        got = self._app.store.cancel(num)
        self._app.store.refresh()
        return got

    def drop(self, num, note):
        """Take an item off the list. Nobody is told, and it never counts as a yes."""
        s = self._app.store
        if s.sends.get(num, {}).get("state") in ("waiting", "typing", "sent"):
            return False
        s.forget(num)
        note = reply.one_line(note)
        return self._app.write(lambda c: brain.close(
            c, int(num), "retire", "Note jamais envoyée : " + note if note else None))

    def reopen(self, num):
        self._app.store.forget(num)
        return self._app.write(lambda c: brain.reopen(c, int(num)))

    def postpone(self, num, until):
        return self._app.write(lambda c: brain.postpone(c, int(num), until))

    def wait_pr(self, repo, number, until):
        until = brain.parse_date(until) if until else None
        if repo not in self._app.store.repos or not prs.valid(repo, number):
            return False

        def put(c):
            c.execute("DELETE FROM brain_pr_wait WHERE repo=? AND number=?", (repo, number))
            if until:
                c.execute("INSERT INTO brain_pr_wait VALUES (?,?,?)", (repo, number, until))
            return True
        return self._app.write(put)

    # -------- the phone: a code is only made by a click here
    def phone(self):
        return self._app.phone.status()

    def phone_code(self):
        return self._app.phone.new_code() if self._app.phone.server else None

    def phone_remove(self):
        return self._app.phone.remove()

    def merge(self, repo, number, sha):
        got = self._app.store.merge(repo, number, sha,
                                    lambda text: confirm_native(text, self._pane.hwnd))
        self._app.store.refresh()
        return got


class App:
    def __init__(self, store):
        self.store, self.split, self.panes = store, False, []
        self._wake, self._prs_now, self._stop = threading.Event(), True, False
        self.send_now = threading.Event()
        self.phone = phone.Phone(store, self.send_now.set)
        self._ended, self._saved = False, None
        self._files, self.version = files_used(), version()
        self._stamp, self._hash, self._old = files_stamp(self._files), None, False
        with contextlib.suppress(OSError):
            self._hash = files_hash(self._files)
        # The small formats stay in front. The large one does not, unless asked: it would
        # hide the terminal it opens.
        self.places, self.pins = {}, {"small": True, "wide": False}
        with contextlib.suppress(Exception):     # unreadable: the usual place
            with brain.connect() as conn:
                kept = json.loads(brain.get_meta(conn, "widget:places") or "{}")
            self.pins.update({k: v for k, v in kept["pins"].items() if k in self.pins
                              and isinstance(v, bool)})
            for key, p in kept["panes"].items():
                self.places[key] = {
                    "view": p["view"] if p["view"] in VIEWS else "moi",
                    "fmt": p["fmt"] if p["fmt"] in FORMATS else "compact",
                    "corners": {k: (int(x), int(y)) for k, (x, y) in p["corners"].items()}}

    def old(self):
        """True when the code on the disk is no longer the one that runs: the window must be
        reopened. Read again only when a file was written, and then by its contents."""
        now = files_stamp(self._files)
        if now != self._stamp:
            with contextlib.suppress(OSError):       # being replaced: at the next call
                self._old = files_hash(self._files) != self._hash
                self._stamp = now
        return self._old

    # -------- windows
    def pinned(self, fmt):
        return self.pins["wide" if fmt == "wide" else "small"]

    def pin(self, fmt, on):
        self.pins["wide" if fmt == "wide" else "small"] = bool(on)
        for p in list(self.panes):
            p.place(p.fmt)

    def save_places(self):
        for p in self.panes:
            if p.placed:
                self.places[p.key] = {"view": p.view, "fmt": p.fmt, "corners": dict(p.corners)}
        now = json.dumps({"pins": self.pins, "panes": self.places})
        if now != self._saved:
            def write():
                with brain.connect() as conn:
                    brain.set_meta(conn, "widget:places", now)
                self._saved = now
            self._try(write)

    def front(self):
        for p in list(self.panes):
            self._try(p.front)

    def _listen(self, event):
        """Opening the widget a second time brings this one to the front."""
        while _k.WaitForSingleObject(event, 0xFFFFFFFF) == 0 and not self._stop:
            log("opened again: brought to the front")
            self.front()

    def _open(self, key, view):
        import webview
        pane, kept = Pane(self, key, view), self.places.get(key)
        if kept:
            pane.corners = dict(kept["corners"])
            if key == "main" and (kept["fmt"], view) != ("bar", "ent"):
                pane.fmt = kept["fmt"]
        with open(PAGE, encoding="utf-8") as f:
            page = f.read().replace("@@NONCE@@", secrets.token_hex(16))
        pane.window = webview.create_window(
            "Second brain" if view == "moi" else "Second brain, entreprise", html=page,
            js_api=Bridge(pane), frameless=True, easy_drag=False, on_top=False, shadow=True,
            width=336, height=435, min_size=(200, 40), background_color="#F3F4F0", text_select=True)
        pane.window.events.shown += lambda: self._shown(pane)
        pane.window.events.closed += lambda: self._closed(pane)
        self.panes.append(pane)
        return pane

    def _shown(self, pane):
        if pane.key == "second" and not pane.corners:  # beside the first one
            x, y, w, h = self.panes[0].rect()
            pane.corners["free"] = (x - 12, y + h)
        pane.place(pane.fmt)
        pane.window.native.FormClosing += lambda _, e: self._closing(str(e.CloseReason))

    def _closing(self, reason):
        for p in self.panes:
            self._try(p._dragged)
        self.save_places()
        if len(self.panes) < 2:
            self.ended({"WindowsShutDown": "Windows is closing the session",
                        "TaskManagerClosing": "closed by another program (task manager, taskkill)",
                        "UserClosing": "window closed (Alt+F4 or the taskbar)"}.get(reason, reason))

    def _closed(self, pane):
        if pane in self.panes:
            self.panes.remove(pane)
        if len(self.panes) == 1 and self.panes[0].key != "main":
            self.panes[0].key = "main"                 # the one that opens next time
            self.save_places()
        if not self.panes:
            self._stop = True
            self._wake.set()
        self.split = len(self.panes) > 1

    def separate(self, pane):
        if not self.split:
            self.split = True
            pane.place("compact")
            self._open("second", "ent" if pane.view == "moi" else "moi")
        return {"split": True}

    def reunite(self, pane):
        for p in [p for p in self.panes if p is not pane]:
            p.window.destroy()
        self.split = False
        return {"split": False}

    def quit(self):
        for p in self.panes:
            self._try(p._dragged)
        self.save_places()
        self.ended("the operator clicked Fermer")
        for p in list(self.panes):
            p.window.destroy()

    # -------- actions
    def write(self, what):
        with brain.connect() as conn:
            ok = what(conn)
        self.store.refresh()
        return bool(ok)

    def open_session(self, sid):
        """Show the terminal of a session, or reopen a closed one."""
        pid = next((a.get("pid") for a in (self.store.board or {}).get("agents") or []
                    if a["session_id"] == sid), None)
        if pid:
            return show_terminal(pid)
        if not transcript_of(sid):
            return "Cette conversation n'existe plus sur ce PC."
        if self.store.board is None:
            return "Le tableau The Office ne répond pas : impossible de reprendre la session."
        r = subprocess.run([self._python(), os.path.join(self.store.source, "agent.py"),
                            "resume", sid], capture_output=True, timeout=40,
                           stdin=subprocess.DEVNULL, creationflags=_HIDDEN,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        return None if r.returncode == 0 else "La session n'a pas pu être reprise : %s" % \
            prs.clean((r.stdout or r.stderr).decode("utf-8", "replace"))

    @staticmethod
    def _python():
        exe = os.path.join(os.path.dirname(sys.executable), "python.exe")
        return exe if os.path.exists(exe) else sys.executable

    # -------- the only background loop
    def wake(self, prs_too=False):
        self._prs_now = self._prs_now or prs_too
        self._wake.set()

    def loop(self):
        s, day = self.store, None
        while not self._stop:
            for step in (s.read_board, s.capture, s.refresh):
                self._try(step)
            if self._prs_now or time.time() - s.pr_tried > PR_EVERY:
                self._prs_now = False
                self._try(s.read_prs)
                self._try(s.refresh)
            if day != time.strftime("%Y-%m-%d"):
                day = time.strftime("%Y-%m-%d")
                self._try(lambda: log("backup: %s" % brain.backup_if_due(s.cfg)))
            self._wake.wait(TICK)
            self._wake.clear()

    def sender(self):
        """Answers have their own loop: reading GitHub must not hold them back."""
        while not self._stop:
            self.send_now.wait(1.5 if self.store.sends else 5)
            self.send_now.clear()
            self._try(lambda: self.store.pump() and self.store.refresh())

    @staticmethod
    def _try(step):
        try:
            step()
        except Exception:
            log(traceback.format_exc())

    # -------- starts and stops, in widget.log
    def started(self):
        with brain.connect() as conn:
            before = brain.get_meta(conn, "widget:run")
            brain.set_meta(conn, "widget:run", os.getpid())
        if before:
            log("the last run (pid %s) ended without a word: program killed, crash or power cut"
                % before)
        log("start: pid %d, version %s" % (os.getpid(), self.version["id"] or "unknown"))

    def ended(self, why):
        if self._ended:
            return
        self._ended = True
        log("stop: pid %d, %s" % (os.getpid(), why))

        def clear():
            with brain.connect() as conn:
                conn.execute("DELETE FROM meta WHERE key='widget:run'")
        self._try(clear)

    def run(self, again=None):
        import webview
        self._try(self.started)
        webview.settings["ALLOW_DOWNLOADS"] = False
        webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
        with contextlib.suppress(OSError, AttributeError):
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        self._open("main", self.places.get("main", {}).get("view", "moi"))
        if again:
            threading.Thread(target=self._listen, args=(again,), daemon=True).start()
        threading.Thread(target=self.loop, daemon=True).start()
        threading.Thread(target=self.sender, daemon=True).start()
        self._try(self.phone.start)          # off unless second_brain.json sets it up
        try:
            webview.start(http_server=False, private_mode=True, debug=False)
            self.ended("reason unknown")
        except BaseException:
            self.ended("error\n" + traceback.format_exc())
            raise
        finally:
            self._stop = True


def main():
    if sys.platform != "win32":
        print("Ce widget ne tourne que sous Windows.")
        return 1
    main.mutex = _k.CreateMutexW(None, False, NAME)
    there = ctypes.get_last_error() == 183
    again = _k.CreateEventW(None, False, False, NAME + "Show")
    if there:                    # already open: ask that one to come to the front
        _u.AllowSetForegroundWindow(0xFFFFFFFF)
        _k.SetEvent(again)
        return 0
    App(Store()).run(again)
    return 0


if __name__ == "__main__":
    sys.exit(main())
