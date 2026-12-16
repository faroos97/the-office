#!/usr/bin/env python3
"""widget.py: the second brain on the Windows desktop.

Two views of the same local data: MOI (what waits between the operator and the floor
manager) and ENTREPRISE (the departments). One window that switches, folds, or splits in
two. Needs pywebview (pip install -r requirements-widget.txt); the rest of The Office
still needs nothing.

    pythonw widget.py

Merging a pull request. Only this process can ask for it, through the window's own
bridge: there is no server here, no command, no file that starts one. Each merge is one
pull request, read again from GitHub at the click, refused when blockers() says so, then
confirmed in a native Windows dialog that names the repository, the number and the title,
and sent with --match-head-commit on the version that was displayed. Never --admin.
What this cannot prevent: a program running under the same Windows account can use `gh`
by itself, or click for the operator. Only a separate account or a GitHub branch rule can.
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
import prs
import transcripts
import tree

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "widget.html")
LOG = os.path.join(HERE, "widget.log")
PROJECTS = os.path.join(os.path.expanduser("~"), ".claude", "projects")
SESSIONS = os.path.join(os.path.expanduser("~"), ".claude", "sessions")
MODES = ("default", "acceptEdits", "plan", "auto")   # never a mode that skips permissions
START_WAIT = 90              # seconds a window we just opened has to show up
TICK = 4                     # seconds between two readings of the board
PR_EVERY = 120               # seconds between two readings of GitHub
CONFIRM_MAX = 120            # a confirmation left open longer is refused
VIEWS = ("moi", "ent")
_HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log(text):
    with contextlib.suppress(OSError):
        if os.path.exists(LOG) and os.path.getsize(LOG) > 1_000_000:
            os.replace(LOG, LOG + ".old")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))


def transcript_of(sid):
    found = glob.glob(os.path.join(PROJECTS, "*", glob.escape(sid) + ".jsonl")) if sid else []
    return max(found, key=os.path.getmtime) if found else None


# ---------------------------------------------------------------- the floor manager
def live_session(sid, title=None):
    """The pid of an open Claude Code session, by its id or else by its exact name, from
    the files Claude Code itself keeps. Needs no server. None when it is not open."""
    named = None
    for path in glob.glob(os.path.join(SESSIONS, "*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                s = json.load(f)
            pid = int(s["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        same = bool(sid) and s.get("sessionId") == sid
        if (same or (title and s.get("name") == title)) and is_claude(pid):
            if same:
                return pid
            named = pid
    return named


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
        self.pr_error, self.pr_at = {}, 0
        self.board, self.board_at = None, 0
        self.lock, self.merging = threading.RLock(), threading.Lock()
        self.snapshot, self.rev = {}, ""
        self.starting, self.launched = threading.Lock(), 0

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
                self.open = {k: v for k, v in self.open.items() if k[0] != repo}
                self.open.update({(repo, p["number"]): p for p in got})
        self.pr_at = now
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

    def closed_agents(self):
        """The windows the reaper closed, from its own registry, newest first."""
        try:
            with open(os.path.join(self.source, "reaper_registry.json"), encoding="utf-8") as f:
                records = [r for r in json.load(f) if r.get("closed")]
        except (OSError, ValueError, AttributeError):
            return []
        out = []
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

    def item_dept(self, x):
        """By its own label, else its pull requests when all agree, else its agent."""
        for known in [d["id"] for d in self.departments] + [r["id"] for r in self.rules]:
            if x["dept"] and x["dept"] in (known, known.partition("/")[2]):
                return known
        got = {self.open[(r, n)]["dept"] for r, n in x["refs"] if (r, n) in self.open}
        if len({g.partition("/")[0] for g in got}) == 1:
            return got.pop() if len(got) == 1 else got.pop().partition("/")[0]
        return self.place(x["agent"], x["session_id"], x["cwd"]) \
            if x["origin"] == "agent" and not got else prs.UNSORTED

    def refresh(self):
        """Build what the page shows. `rev` changes only when something did."""
        now = time.time()
        with brain.connect() as conn:
            items = brain.items(conn, now)
            waits = {(r["repo"], r["number"]): r["until"]
                     for r in conn.execute("SELECT * FROM brain_pr_wait")}
            boss_sid = brain.get_meta(conn, "brain:manager")
        for group in items.values():
            for x in group:
                x.update(self.where(self.item_dept(x)), cards=self.cards(x["refs"]))
                x.pop("cwd")
        agents, boss = [], {"here": False}
        for a in (self.board or {}).get("agents") or []:
            got = {"sid": a["session_id"], "title": a.get("title") or a.get("name"),
                   "status": a.get("status"), "question": a.get("question"),
                   "note": a.get("note"), "text": (a.get("text") or "")[:300],
                   "since": int(now - (a.get("wait_secs") or 0)) // 60 * 60}
            if a.get("is_manager"):
                boss = dict(got, here=True)
            else:
                agents.append(dict(got, **self.where(self.place(got["title"], got["sid"],
                                                                a.get("cwd")))))
        sid, title = self.boss_id(boss_sid)
        if not boss["here"]:
            boss["here"] = bool(live_session(sid, title))
        boss.update(sid=sid, known=bool(sid), starting=not boss["here"]
                    and now - self.launched < START_WAIT)
        with self.lock:
            pulls = [dict(p, **self.where(p["dept"]), wait=waits[k] if brain.postponed(waits.get(k), now) else None,
                          blockers=prs.blockers(p, now))
                     for k, p in sorted(self.open.items(), key=lambda kv: kv[1]["opened"],
                                        reverse=True)]
        data = {"items": items, "prs": pulls, "repos": self.repos, "pr_error": self.pr_error,
                "pr_at": self.pr_at, "board": self.board is not None, "agents": agents,
                "boss": boss, "closed": self.closed_agents(),
                "center": str(self.cfg.get("center") or "direction"),
                "departments": [
                    {"id": d["id"], "label": d["label"],
                     "to_create": any(tree._key(t).startswith("chef") for t in d["to_create"]),
                     "topics": list({r["id"]: {"id": r["id"].partition("/")[2],
                                               "label": r["topic"]}
                                     for r in self.rules if r["topic"]
                                     and r["id"].startswith(d["id"] + "/")}.values())}
                    for d in self.departments]}
        rev = hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()
        with self.lock:
            self.snapshot, self.rev = data, rev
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
            pid = live_session(sid, title)
            if pid:
                return show(pid)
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
            return {"ok": False, "text": "GitHub n'a pas répondu comme prévu (%s). Vérifie la PR"
                                         " sur GitHub avant de recommencer." % prs.clean(e)}
        finally:
            self.merging.release()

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
        if not confirm("Fusionner cette PR ?\n\nDépôt : %s\nNuméro : #%d\nTitre : %s\n\n"
                       "Vers : %s\nVersion : %s\n%s\n%s\n\nOui (Yes) : la fusion part tout de suite."
                       "\nNon (No) : rien ne change." % (repo, number, pr["title"], pr["base"],
                                                   sha[:10], ci[pr["ci"]["state"]], safe)):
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
            return {"ok": False, "text": "GitHub n'a pas fusionné cette PR : %s" % (
                prs.clean(err) or "elle est encore ouverte.")}
        with self.lock:
            self.open.pop((repo, number), None)
            self.past[(repo, number)] = "MERGED"
        self.settle()
        return {"ok": True, "text": "%s #%d est fusionnée." % (repo.split("/")[1], number)}


# ---------------------------------------------------------------- Windows
if sys.platform == "win32":
    _u, _k = ctypes.windll.user32, ctypes.WinDLL("kernel32", use_last_error=True)
    _u.GetAncestor.restype = _u.GetForegroundWindow.restype = wintypes.HWND
    _u.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    _k.GetConsoleWindow.restype = wintypes.HWND
    _u.MessageBoxW.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)
    _u.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND) + (ctypes.c_int,) * 4 \
        + (wintypes.UINT,)
    _k.CreateMutexW.restype = _k.OpenProcess.restype = wintypes.HANDLE
    _k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    _k.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                              ctypes.POINTER(wintypes.DWORD))
    _k.CloseHandle.argtypes = (wintypes.HANDLE,)
    for _f in (_u.IsIconic, _u.SetForegroundWindow, _u.GetDpiForWindow):
        _f.argtypes = (wintypes.HWND,)
_console = threading.Lock()


def is_claude(pid):
    """Is this pid alive, and is it Claude Code? Windows gives old numbers to new programs."""
    h = _k.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    try:
        code, size = wintypes.DWORD(), wintypes.DWORD(1024)
        path = ctypes.create_unicode_buffer(1024)
        _k.GetExitCodeProcess(h, ctypes.byref(code))
        _k.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size))
        return code.value == 259 and os.path.basename(path.value).lower() in (
            "claude.exe", "node.exe")
    finally:
        _k.CloseHandle(h)


def confirm_native(text, owner=None):
    """A real Windows dialog, "Non" by default. True only for a click on Oui."""
    flags = 0x4 | 0x30 | 0x100 | 0x10000 | 0x40000   # yes/no, warning, default no, front
    return _u.MessageBoxW(owner, text, "Second brain : fusion d'une PR", flags) == 6


def _title(hwnd):
    b = ctypes.create_unicode_buffer(300)
    _u.GetWindowTextW(wintypes.HWND(hwnd), b, 300)
    return b.value


def show_terminal(pid):
    """Bring the terminal window of one Claude Code process to the front. None when it
    worked, else what to tell the operator."""
    with _console:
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


def work_area():
    r = wintypes.RECT()
    _u.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)
    return r.left, r.top, r.right, r.bottom


SIZES = {"fold": (344, 44), "compact": (344, 424), "bar": (430, 0),
         "moi": (1610, 846), "ent": (1780, 846)}


def geometry(fmt, view, corner, area, scale=1.0):
    """(x, y, w, h) of a window whose bottom right corner stays at `corner`, always whole
    inside the work area."""
    left, top, right, bottom = area
    w, h = (int(v * scale) for v in SIZES[view if fmt == "wide" else fmt])
    if fmt == "bar":
        return right - w, top, w, bottom - top
    w, h = min(w, right - left - 16), min(h, bottom - top - 16)
    x, y = (corner[0] - w, corner[1] - h) if corner else (right - 20 - w, bottom - 16 - h)
    return max(left + 8, min(x, right - 8 - w)), max(top + 8, min(y, bottom - 8 - h)), w, h


class Pane:
    """One window and what it shows."""

    def __init__(self, app, key, view):
        self.app, self.key, self.view, self.fmt = app, key, view, "compact"
        self.window, self.placed, self.corner = None, None, None

    @property
    def hwnd(self):
        return self.window.native.Handle.ToInt64()

    def rect(self):
        r = wintypes.RECT()
        _u.GetWindowRect(wintypes.HWND(self.hwnd), ctypes.byref(r))
        return r.left, r.top, r.right - r.left, r.bottom - r.top

    def remember(self):
        """Keep where the operator dragged the small window."""
        now = self.rect()
        if self.placed and now[:2] != self.placed[:2] and self.fmt != "bar" and now[0] > -9999:
            self.placed, self.corner = now, (now[0] + now[2], now[1] + now[3])

    def place(self, fmt):
        if self.placed:
            self.remember()
        self.fmt = fmt
        scale = _u.GetDpiForWindow(self.hwnd) / 96 or 1
        x, y, w, h = geometry(fmt, self.view, self.corner, work_area(), scale)
        # the wide view is an ordinary window: it must not hide the terminal it opens
        front = wintypes.HWND(-2 if fmt == "wide" else -1)
        _u.SetWindowPos(self.hwnd, front, x, y, w, h, 0x40)
        self.placed = self.rect()


class Bridge:
    """What the page may call. pywebview exposes the public methods of this object to
    its own window only; everything else stays behind an underscore."""

    def __init__(self, pane):
        self._pane, self._app = pane, pane.app

    def hello(self):
        p = self._pane
        return {"view": p.view, "fmt": p.fmt, "split": self._app.split}

    def state(self, rev):
        self._pane.remember()
        s = self._app.store
        with s.lock:
            return {"same": True} if rev == s.rev else {"rev": s.rev, "data": s.snapshot}

    def show(self, view, fmt):
        if view in VIEWS and fmt in ("fold", "compact", "bar", "wide"):
            if not self._app.split:
                self._pane.view = view
            self._pane.place(fmt)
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

    def settle(self, num, answer):
        return self._app.write(lambda c: brain.close(c, int(num), "clic", answer))

    def reopen(self, num):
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

    def merge(self, repo, number, sha):
        got = self._app.store.merge(repo, number, sha,
                                    lambda text: confirm_native(text, self._pane.hwnd))
        self._app.store.refresh()
        return got


class App:
    def __init__(self, store):
        self.store, self.split, self.panes = store, False, []
        self._wake, self._prs_now, self._stop = threading.Event(), True, False

    # -------- windows
    def _open(self, key, view):
        import webview
        pane = Pane(self, key, view)
        with open(PAGE, encoding="utf-8") as f:
            page = f.read().replace("@@NONCE@@", secrets.token_hex(16))
        pane.window = webview.create_window(
            "Second brain" if view == "moi" else "Second brain, entreprise", html=page,
            js_api=Bridge(pane), frameless=True, easy_drag=False, on_top=True, shadow=True,
            width=336, height=435, min_size=(200, 40), background_color="#F3F4F0", text_select=True)
        pane.window.events.shown += lambda: self._shown(pane)
        pane.window.events.closed += lambda: self._closed(pane)
        self.panes.append(pane)
        return pane

    def _shown(self, pane):
        if self.split and pane.key == "second":        # beside the first one
            x, y, w, h = self.panes[0].rect()
            pane.corner = (x - 12, y + h)
        pane.place("compact")

    def _closed(self, pane):
        if pane in self.panes:
            self.panes.remove(pane)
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
            if self._prs_now or time.time() - s.pr_at > PR_EVERY:
                self._prs_now = False
                self._try(s.read_prs)
                self._try(s.refresh)
            if day != time.strftime("%Y-%m-%d"):
                day = time.strftime("%Y-%m-%d")
                self._try(lambda: log("backup: %s" % brain.backup_if_due(s.cfg)))
            self._wake.wait(TICK)
            self._wake.clear()

    @staticmethod
    def _try(step):
        try:
            step()
        except Exception:
            log(traceback.format_exc())

    def run(self):
        import webview
        webview.settings["ALLOW_DOWNLOADS"] = False
        webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
        with contextlib.suppress(OSError, AttributeError):
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        self._open("main", "moi")
        threading.Thread(target=self.loop, daemon=True).start()
        webview.start(http_server=False, private_mode=True, debug=False)
        self._stop = True


def main():
    if sys.platform != "win32":
        print("Ce widget ne tourne que sous Windows.")
        return 1
    main.mutex = _k.CreateMutexW(None, False, "Local\\TheOfficeSecondBrain")
    if ctypes.get_last_error() == 183:
        return 0                 # already open
    App(Store()).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
