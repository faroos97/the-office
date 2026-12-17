"""The widget without its window. gh is always simulated: no test reaches GitHub."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import brain  # noqa: E402
import prs  # noqa: E402
import widget  # noqa: E402

SHA, NEW = "a" * 40, "b" * 40
REPO = "exemple/site"
OK = [{"name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS"}]


def raw(**kw):
    return dict({"number": 7, "title": "Une page", "state": "OPEN", "isDraft": False,
                 "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "headRefOid": SHA,
                 "baseRefName": "main", "createdAt": "2030-01-01T10:00:00Z", "body": "",
                 "statusCheckRollup": OK, "files": [{"path": "site/a.py"}]}, **kw)


class Gh:
    """A fake gh that remembers what it was asked."""

    def __init__(self, pr=None, merge=(0, "", "")):
        self.pr, self.result, self.calls = pr or raw(), merge, []

    def __call__(self, args, timeout=40):
        self.calls.append(args)
        if args[1] == "merge":
            if not self.result[0]:
                self.pr = dict(self.pr, state="MERGED")
            return self.result
        return 0, json.dumps([self.pr] if args[1] == "list" else self.pr), ""

    @property
    def merges(self):
        return [a for a in self.calls if a[1] == "merge"]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        for target, name, value in (
                (brain, "DB_PATH", os.path.join(self.dir, "office.db")),
                (widget, "LOG", os.path.join(self.dir, "widget.log")),
                (widget, "SESSIONS", os.path.join(self.dir, "sessions"))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        os.mkdir(widget.SESSIONS)
        with open(os.path.join(self.dir, "departments.json"), "w", encoding="utf-8") as f:
            json.dump({"departments": [
                {"id": "direction", "label": "État-major"},
                {"id": "atelier", "label": "Atelier", "to_create": ["Chef"]},
                {"id": "acquisition", "label": "Acquisition", "agents": ["Infolettre de mai"]}
            ]}, f)

    def store(self, gh=None, **cfg):
        return widget.Store(dict({
            "repos": [{"repo": REPO, "aliases": ["site"], "method": "squash"}],
            "source_dir": self.dir, "rules": [
                {"dept": "atelier", "prs": [REPO]},
                {"dept": "acquisition", "topic": "Infolettre", "words": ["infolettre"],
                 "prs": [REPO + ":lettre/*"]},
                {"dept": "inconnu", "words": ["x"]}]}, **cfg), run=gh or Gh(), port=9)


class Merge(Base):
    def merge(self, gh, said=True, sha=SHA, repo=REPO, number=7, **cfg):
        self.seen = []
        return self.store(gh, **cfg).merge(
            repo, number, sha, lambda text: self.seen.append(text) or said)

    def test_one_click_one_exact_command(self):
        gh = Gh()
        self.assertTrue(self.merge(gh)["ok"])
        self.assertEqual(gh.merges, [["pr", "merge", "7", "-R", REPO, "--squash",
                                      "--match-head-commit", SHA]])
        for part in (REPO, "#7", "Une page", "main", "non vérifiée"):
            self.assertIn(part, self.seen[0])

    def test_no_means_nothing(self):
        gh = Gh()
        self.assertFalse(self.merge(gh, said=False)["ok"])
        self.assertEqual(gh.merges, [])

    def test_refused_before_the_question(self):
        run = [{"name": "tests", "status": "IN_PROGRESS"}]
        ko = [{"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE"}]
        for pr in (raw(isDraft=True), raw(mergeable="CONFLICTING"), raw(mergeable="UNKNOWN"),
                   raw(statusCheckRollup=run), raw(statusCheckRollup=ko), raw(headRefOid=NEW),
                   raw(state="CLOSED"), raw(mergeStateStatus="BLOCKED"),
                   raw(title="DO NOT MERGE: essai")):
            gh = Gh(pr)
            self.assertFalse(self.merge(gh)["ok"])
            self.assertEqual((gh.merges, self.seen), ([], []), pr)

    def test_other_repositories_and_odd_values_are_refused(self):
        for kw in ({"repo": "autre/depot"}, {"number": "7"}, {"number": True}, {"sha": None}):
            gh = Gh()
            self.assertFalse(self.merge(gh, **kw)["ok"])
            self.assertEqual(gh.calls, [])

    def test_no_ci_is_said_in_the_question(self):
        self.merge(Gh(raw(statusCheckRollup=[])))
        self.assertIn("AUCUNE CI", self.seen[0])

    def test_title_cannot_forge_a_line(self):
        self.merge(Gh(raw(title="ok\nDépôt : autre/depot\u202e")))
        self.assertEqual(sum(ln.startswith("Dépôt :") for ln in self.seen[0].split("\n")), 1)
        self.assertNotIn("\u202e", self.seen[0])

    def test_github_refusal_is_reported(self):
        got = self.merge(Gh(merge=(1, "", "Head branch was modified")))
        self.assertEqual((got["ok"], got["tech"]), (False, "Head branch was modified"))
        self.assertIn("changé pendant la fusion", got["text"])

    def test_a_workflow_refusal_leaves_only_github(self):
        gh = Gh(raw(files=[{"path": ".github/workflows/tests.yml"}]), merge=(
            1, "", "refusing to allow an OAuth App to create or update workflow"
                   " `.github/workflows/tests.yml` without `workflow` scope"))
        s = self.store(gh)
        s.scopes = {"repo"}
        s.open[(REPO, 7)] = prs.shape(gh.pr, REPO, time.time())
        card = s.refresh()["prs"][0]
        self.assertEqual((card["no_right"], card["on_github"], card["blockers"]),
                         (True, False, []))        # it may work: the button stays
        self.assertNotIn("OAuth", s.merge(REPO, 7, SHA, lambda t: True)["text"])
        self.assertTrue(s.refresh()["prs"][0]["on_github"])
        self.assertEqual(len(gh.merges), 1)

    def test_token_rights(self):
        self.assertEqual(prs.scopes(lambda a: (0, "", "  - Token scopes: 'gist', 'read:org'")),
                         {"gist", "read:org"})
        self.assertIsNone(prs.scopes(lambda a: (1, "", "not logged in")))

    def test_one_at_a_time(self):
        s, inside, go = self.store(Gh()), threading.Event(), threading.Event()

        def wait(text):
            inside.set()
            go.wait(5)
            return False
        t = threading.Thread(target=s.merge, args=(REPO, 7, SHA, wait))
        t.start()
        inside.wait(5)
        self.assertIn("Une à la fois", s.merge(REPO, 7, SHA, lambda text: True)["text"])
        go.set()
        t.join()
        self.assertEqual(s.run.merges, [])

    def test_an_old_confirmation_is_refused(self):
        s, real = self.store(Gh()), time.time
        with mock.patch.object(widget.time, "time", side_effect=lambda: real() + self.shift):
            self.shift = 0

            def slow(text):
                self.shift = widget.CONFIRM_MAX + 5
                return True
            self.assertFalse(s.merge(REPO, 7, SHA, slow)["ok"])
        self.assertEqual(s.run.merges, [])

    def test_no_other_door(self):
        """No server route, command or file starts a merge; never --admin."""
        for name in ("office.py", "agent.py", "hook.py", "brain.py", "prs.py", "reaper.py",
                     "reply.py"):
            with open(os.path.join(ROOT, name), encoding="utf-8") as f:
                src = f.read()
            self.assertNotRegex(src, r"import reply|reply\.send|\.reply\(", name)
            self.assertNotRegex(src, r"[\"']merge[\"']\s*[,:]|import widget|gh pr merge", name)
        with open(os.path.join(ROOT, "widget.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(src.count('"pr", "merge"'), 1)
        self.assertNotIn('"--admin"', src)


class Places(Base):
    def test_departments_come_from_the_office(self):
        s = self.store()
        self.assertEqual([d["id"] for d in s.departments],
                         ["direction", "atelier", "acquisition"])
        self.assertEqual(s.place("Infolettre de juin", "s", ""), "acquisition/infolettre")
        self.assertEqual(s.place("Infolettre de mai", "s", ""), "acquisition/infolettre")
        self.assertEqual(s.place("Autre chose", "s", "C:/x"), prs.UNSORTED)

    def test_snapshot(self):
        with brain.connect() as c:
            brain.add(c, "question", "je fusionne #7 ?", "orchestrateur", refs=[[None, 7]])
            brain.add(c, "blocage", "essayer", "manuel", dept="infolettre")
            brain.add(c, "blocage", "perdu", "manuel")
        s = self.store()
        s.read_prs()
        d = s.refresh()
        q, (lost, b) = d["items"]["questions"][0], d["items"]["blocages"]
        self.assertEqual((q["dept"], b["dept"], b["topic"], lost["dept"]),
                         (prs.UNSORTED, "acquisition",
                          "infolettre", prs.UNSORTED))
        self.assertEqual(q["cards"], [{"repo": REPO, "number": 7, "state": "open", "guess": 1}])
        self.assertEqual([x["to_create"] for x in d["departments"]], [False, True, False])
        self.assertFalse(d["board"])
        json.dumps(d)

    def test_path_rules(self):
        rules = self.store().rules
        for files, want in ((["lettre/a", "lettre/b", "x"], "acquisition/infolettre"),
                            (["x"], "atelier")):
            self.assertEqual(prs.department(REPO, files, rules)[0], want)
        self.assertEqual(prs.department("autre/depot", ["x"], rules)[0], prs.UNSORTED)


class Boss(Base):
    def setUp(self):
        super().setUp()
        self.sid = "12345678-1234-1234-1234-123456789abc"
        self.opened, self.shown = [], []
        p = mock.patch.object(widget, "resume_command",
                              lambda *a: (["claude", "--resume", a[0]], self.dir, "Chef"))
        p.start()
        self.addCleanup(p.stop)

    def live(self, **kw):
        with open(os.path.join(widget.SESSIONS, "1.json"), "w", encoding="utf-8") as f:
            json.dump(dict({"pid": 4242, "sessionId": self.sid, "name": "Chef"}, **kw), f)

    def start(self, s):
        return s.start_boss(self.shown.append, lambda *a: self.opened.append(a))

    def test_closed_is_resumed_once(self):
        s = self.store(orchestrator={"session_id": self.sid})
        self.assertIsNone(self.start(s))
        self.assertIn("déjà", self.start(s))
        self.assertEqual([a[0][2] for a in self.opened], [self.sid])

    def test_open_is_shown_never_doubled(self):
        s = self.store(orchestrator={"session_id": self.sid, "title": "Chef"})
        with mock.patch.object(widget, "is_claude", lambda pid, start: pid == 4242):
            self.live()
            self.start(s)
            self.live(sessionId="autre")        # same name under another id
            self.start(s)
        self.assertEqual((self.shown, self.opened), ([4242, 4242], []))

    def test_a_dead_pid_is_not_open(self):
        self.live()
        with mock.patch.object(widget, "is_claude", lambda pid, start: False):
            self.assertIsNone(widget.live_session(self.sid, "Chef"))

    def test_renamed_program_gets_no_second_window(self):
        s = self.store(orchestrator={"session_id": self.sid})
        self.live(procStart="77")
        for name in ("claude.exe.old.1797000000000.4242", "autre.exe"):
            with mock.patch.object(widget, "_process", lambda pid: (name, 77)):
                self.start(s)
        self.assertEqual((self.shown, self.opened), ([4242, 4242], []))
        with mock.patch.object(widget, "_process", lambda pid: ("claude.exe", 78)):
            self.start(s)                       # the number went to another process
        self.assertEqual(len(self.opened), 1)

    def test_two_windows_the_latest_is_meant(self):
        for i, (pid, at) in enumerate(((11, 5000), (12, 9000), (13, 7000))):
            with open(os.path.join(widget.SESSIONS, "%d.json" % i), "w", encoding="utf-8") as f:
                json.dump({"pid": pid, "sessionId": self.sid, "startedAt": at}, f)
        with mock.patch.object(widget, "is_claude", lambda pid, start: True):
            got = widget.find_session(self.sid)
        self.assertEqual((got["pid"], got["twins"]), (12, 2))

    def test_double_click(self):
        s = self.store(orchestrator={"session_id": self.sid})
        ts = [threading.Thread(target=self.start, args=(s,)) for _ in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(len(self.opened), 1)

    def test_nobody_known(self):
        self.assertIn("introuvable", self.start(self.store()))
        self.assertEqual(self.opened, [])


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class Program(unittest.TestCase):
    def test_names(self):
        for name, ok in (("claude.exe", True), ("node.exe", True), ("Claude.EXE", True),
                         ("claude.exe.old.1797000000000.4242", True),
                         ("claude.exe.old", False), ("claude.exe.old.1.2.exe", False),
                         ("claude.exe.old.a.2", False), ("xclaude.exe", False),
                         ("node.exe.old.1.2", False), ("claude.exe.older.1.2", False)):
            with mock.patch.object(widget, "_process", lambda pid: (name, 5)):
                self.assertEqual(widget.is_claude(1), ok, name)
                self.assertFalse(widget.is_claude(1, "6"), name)

    def test_a_program_renamed_while_it_runs(self):
        """A real process, renamed the way the updater does it."""
        import office
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "claude.exe")
            shutil.copy(os.path.join(os.environ["SystemRoot"], "System32", "PING.EXE"), exe)
            p = subprocess.Popen([exe, "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                start = widget._process(p.pid)[1]
                os.rename(exe, exe + ".old.1797000000000.%d" % p.pid)
                self.assertIn(".old.", widget._process(p.pid)[0])
                self.assertTrue(widget.is_claude(p.pid, str(start)))
                self.assertFalse(widget.is_claude(p.pid, str(start + 1)))
                # test_status sets another name for the whole process.
                with mock.patch.object(office, "_PROCESS_NAME", "claude"):
                    self.assertTrue(office._pid_alive(p.pid))
            finally:
                p.kill()
                p.wait()
            self.assertFalse(widget.is_claude(p.pid, str(start)))


class Resume(Base):
    def test_same_model_and_mode_never_a_bypass(self):
        import office
        path = os.path.join(self.dir, "t.jsonl")
        for mode, kept in (("auto", True), ("bypassPermissions", False)):
            with open(path, "w", encoding="utf-8") as f:
                f.write(json.dumps({"type": "user", "permissionMode": mode}) + "\n")
                f.write(json.dumps({"type": "assistant", "message": {"model": "claude-x-1"}}))
            with mock.patch.object(office, "_transcript_cwd", lambda sid: (self.dir, path)), \
                    mock.patch.object(office, "_claude_bin", lambda: "claude"):
                args, folder, name = widget.resume_command("s", "Chef & calc", None, None)
            self.assertEqual(args[args.index("--model") + 1], "claude-x-1")
            self.assertEqual("--permission-mode" in args, kept)
            self.assertFalse([a for a in args if "dangerously" in a or "bypass" in a])
            self.assertNotIn("&", name)


class Page(unittest.TestCase):
    def setUp(self):
        with open(widget.PAGE, encoding="utf-8") as f:
            self.page = f.read()

    def test_untrusted_text_has_no_way_in(self):
        self.assertIn("default-src 'none'", self.page)
        self.assertNotRegex(self.page, r"<a\s|href=|https?://|\son\w+=\"")
        self.assertIn("if(!e.isTrusted||busy)return", self.page)
        for field in ("title", "what", "why", "tested", "after", "text", "answer", "name",
                      "question", "label", "said"):
            bare = re.findall(r"'\s*\+\s*\(?[a-z]\." + field + r"\b(?!\?)", self.page)
            self.assertEqual(bare, [], field)

    def test_links_only_to_github(self):
        self.assertEqual(prs.link(REPO, 7), "https://github.com/exemple/site/pull/7")
        for repo, n in (("x", 7), ("a/b/../c", 7), (REPO, 0), (REPO, "7"), ("evil.com/a?", 1)):
            with self.assertRaises(ValueError):
                prs.link(repo, n)


class Geometry(unittest.TestCase):
    def test_stays_on_screen(self):
        for area in ((0, 0, 3440, 1392), (0, 0, 1366, 728), (-1920, 0, 0, 1040)):
            for fmt in ("fold", "compact", "bar", "wide"):
                for view in widget.VIEWS:
                    for corner in (None, (area[2], area[3]), (area[0] - 500, -500)):
                        x, y, w, h = widget.geometry(fmt, view, corner, area, 1)
                        self.assertTrue(area[0] <= x and area[1] <= y and x + w <= area[2]
                                        and y + h <= area[3], (area, fmt, view, corner))

    def test_side_bar_keeps_its_side(self):
        area = (0, 0, 3440, 1392)
        self.assertEqual(widget.geometry("bar", "moi", (430, 900), area), (0, 0, 430, 1392))
        self.assertEqual(widget.geometry("bar", "moi", (9000, 0), area), (3010, 0, 430, 1392))


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class Window(unittest.TestCase):
    """The places and the pin, on a window that exists only here."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        for what, value in ((brain, {"DB_PATH": os.path.join(self.dir, "office.db")}),
                            (widget, {"LOG": os.path.join(self.dir, "widget.log")})):
            p = mock.patch.multiple(what, **value)
            p.start()
            self.addCleanup(p.stop)
        self.at, self.calls, self.held = [0, 0, 0, 0], [], 0
        u = mock.Mock()
        u.IsIconic.return_value = 0
        u.GetDpiForWindow.return_value = 96
        u.GetAsyncKeyState.side_effect = lambda k: self.held

        def put(hwnd, front, x, y, w, h, flags):
            self.calls.append(front.value)
            if not flags & 2:
                self.at[:] = x, y, w, h
        u.SetWindowPos.side_effect = put
        for p in (mock.patch.object(widget, "_u", u),
                  mock.patch.object(widget.phone, "Phone"),
                  mock.patch.object(widget, "work_area", lambda corner=None: (0, 0, 1920, 1040)),
                  mock.patch.object(widget.Pane, "hwnd", 1),
                  mock.patch.object(widget.Pane, "rect", lambda p: tuple(self.at))):
            p.start()
            self.addCleanup(p.stop)

    def app(self):
        a = widget.App(None)
        pane = widget.Pane(a, "main", a.places.get("main", {}).get("view", "moi"))
        pane.corners = dict(a.places.get("main", {}).get("corners", {}))
        a.panes.append(pane)
        return a, pane

    def test_pywebview_keeps_its_own_functions(self):
        import ctypes
        self.assertIsNone(ctypes.windll.user32.SetWindowPos.argtypes)

    def test_a_drag_is_kept_after_a_restart(self):
        a, p = self.app()
        p.place("compact")
        self.at[:2] = 300, 200
        self.held = -32768
        p.settle()
        self.assertEqual(p.corners, {})                  # the button is still down
        self.held = 0
        p.settle()
        self.assertEqual(p.corners["free"], (644, 660))
        a, p = self.app()
        p.place(a.places["main"]["fmt"])
        self.assertEqual(self.at, [300, 200, 344, 460])

    def test_the_version_is_shown_and_an_old_window_says_so(self):
        self.addCleanup(setattr, widget, "PAGE", widget.PAGE)
        widget.PAGE = os.path.join(self.dir, "page.html")
        with open(widget.PAGE, "w") as f:
            f.write("one")
        a, p = self.app()
        got = widget.Bridge(p).hello()
        self.assertFalse(got["old"])
        self.assertEqual(got["version"], a.version)
        with open(widget.PAGE, "w") as f:
            f.write("another")
        self.assertTrue(widget.Bridge(p).hello()["old"])
        with open(widget.PAGE, "w") as f:                # back to the same text
            f.write("one")
        os.utime(widget.PAGE, (1, 1))
        self.assertFalse(widget.Bridge(p).hello()["old"])
        os.remove(widget.PAGE)
        self.assertTrue(widget.Bridge(p).hello()["old"])

    def test_the_version_looks_only_at_what_the_widget_runs(self):
        names = {os.path.basename(f) for f in widget.files_used()}
        self.assertLessEqual({"widget.py", "reply.py", "phone.py", "widget.html"}, names)
        self.assertNotIn("runner.py", names)

    def test_without_git_the_version_is_the_date_of_the_files(self):
        def none(*_, **__):
            raise FileNotFoundError
        got = widget.version(none)
        self.assertEqual(got["id"], "")
        self.assertGreater(got["at"], 1_600_000_000)
        bad = mock.Mock(return_value=mock.Mock(stdout=""))
        self.assertEqual(widget.version(bad), got)

    def test_a_move_is_written(self):
        _, p = self.app()
        p.place("compact")
        p.settle()
        self.at[:2] = 300, 200
        p.settle()
        with open(widget.LOG, encoding="utf-8") as f:
            self.assertEqual([x.split(" ", 2)[2] for x in f], ["moved to 300, 200\n"])

    def test_left_half_outside_it_comes_back(self):
        _, p = self.app()
        p.place("compact")
        self.at[:2] = 1800, 1000
        p.settle()
        self.assertEqual(self.at, [1568, 572, 344, 460])

    def test_the_side_bar_has_its_own_place(self):
        _, p = self.app()
        p.place("compact")
        free = list(self.at)
        p.place("bar")
        self.at[:2] = 100, 60
        p.settle()
        self.assertEqual(self.at, [100, 0, 430, 1040])
        p.place("compact")
        self.assertEqual(self.at, free)

    def test_the_pin_is_kept(self):
        a, p = self.app()
        p.place("compact")
        self.assertEqual(self.calls[-1], -1 & (2 ** 64 - 1))
        a.pin("compact", False)
        self.assertEqual(self.calls[-1], -2 & (2 ** 64 - 1))
        a, p = self.app()
        p.place("fold")
        self.assertEqual(self.calls[-1], -2 & (2 ** 64 - 1))
        self.assertFalse(a.pinned("wide"))
        a.pin("wide", True)
        self.assertEqual((a.pinned("wide"), a.pinned("bar")), (True, False))

    def test_unreadable_places_are_ignored(self):
        with brain.connect() as c:
            brain.set_meta(c, "widget:places", '{"pins": {"small": 3}, "panes": {"main": 1}}')
        a, _ = self.app()
        self.assertEqual((a.places, a.pins), ({}, {"small": True, "wide": False}))

    def test_starts_and_stops_are_written(self):
        a, _ = self.app()
        a.started()
        b, _ = self.app()                                # the first one was killed
        b.started()
        b.ended("the operator clicked Fermer")
        b.ended("reason unknown")
        c, _ = self.app()
        c.started()
        with open(widget.LOG, encoding="utf-8") as f:
            said = [line[20:].split(":")[0].split(" (")[0] for line in f]
        self.assertEqual(said, ["start", "the last run", "start", "stop", "start"])


if __name__ == "__main__":
    unittest.main()
