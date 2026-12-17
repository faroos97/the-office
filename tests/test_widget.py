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

    def test_the_confirmation_names_the_work_left(self):
        for got, says in (((None, True), "Rien n'est vérifié"), (([], True), "pas une preuve"),
                          (([], False), "PAS VÉRIFIÉ"),
                          ((["1 commit pas sur GitHub"], False), "TRAVAIL PAS ENVOYÉ")):
            with mock.patch("widget.left_behind", return_value=got):
                self.merge(Gh(raw()))
            self.assertIn(says, self.seen[0])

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

    def agent(self, sid, title, status="repos", wait=60):
        return {"session_id": sid, "title": title, "status": status, "wait_secs": wait,
                "cwd": os.path.join("C:", "x")}

    def lead(self, s, dept="atelier"):
        d = [d for d in s.refresh()["departments"] if d["id"] == dept][0]
        return d["lead"], d["to_create"]

    def test_the_lead_is_an_open_agent_then_stays_named(self):
        s = self.store(rules=[{"dept": "atelier", "words": ["atelier"]}])
        self.assertEqual(self.lead(s), (None, True))
        s.board = {"agents": [self.agent("1", "Chef Atelier"), self.agent("2", "Atelier bois"),
                              self.agent("3", "Cheffe atelier")]}
        self.assertEqual(self.lead(s), ({"name": "Chef Atelier", "sid": "1"}, False))
        s.board["agents"].append(self.agent("4", "chef atelier 2", "travaille", 900))
        self.assertEqual(self.lead(s)[0]["sid"], "4")            # the one at work
        self.assertEqual(self.lead(s, "acquisition"), (None, False))
        s.board = {"agents": []}                                 # closed, then restarted
        self.assertEqual(self.lead(s), ({"name": "chef atelier 2", "sid": None}, False))
        s = self.store(rules=[{"dept": "atelier", "words": ["atelier"]}])
        self.assertEqual(self.lead(s), ({"name": "chef atelier 2", "sid": None}, False))

    def session(self, sid, status):
        with open(os.path.join(widget.SESSIONS, sid + ".json"), "w", encoding="utf-8") as f:
            json.dump({"pid": 1, "sessionId": sid, "status": status}, f)
        p = mock.patch.object(widget, "is_claude", lambda pid, start: True)
        p.start()
        self.addCleanup(p.stop)

    def ask(self, sid, text):
        with brain.connect() as c:
            return brain.agent_question(c, text, text, sid, "Atelier", "", {})

    def test_an_agent_that_waits_without_a_question_is_shown(self):
        s = self.store()
        self.ask("3", "On garde le bleu ?")
        with brain.connect() as c:
            brain.add(c, "question", "Vieille question ?", "orchestrateur")
        s.cfg["exclude_folders"] = ["prive"]
        s.board = {"agents": [dict(self.agent("6", "Exclu", "permission"),
                                   cwd=os.path.join(self.dir, "prive")),
                              self.agent("1", "Un", "permission"), self.agent("2", "Deux", "decision"),
                              dict(self.agent("3", "Trois", "decision"), source="declared"),
                              self.agent("4", "Quatre"),
                              dict(self.agent("5", "Boss", "permission"), is_manager=True)]}
        self.assertEqual([(a["sid"], a["boss"]) for a in s.refresh()["asks"]],
                         [("5", True), ("1", False), ("2", False)])

    def test_a_question_the_agent_left_behind(self):
        s = self.store()
        num = self.ask("3", "On garde le bleu ?")
        for text, now, where in (("On garde le bleu ?", True, "questions"), ("", False, "depassees"),
                                 ("ÉTAT : PAUSE : attend ta réponse", False, "questions"),
                                 ("ÉTAT : PAUSE : attend la QA", False, "depassees"),
                                 ("C'est fait.", False, "depassees")):
            # a teammate woke it (0), then the operator wrote in its window
            for typed, place in ((0, "questions"), (time.time() + 9, where)):
                with mock.patch.object(s, "last_answer", return_value=(text, now)), \
                        mock.patch("transcripts.typed_at", return_value=typed):
                    items = s.refresh()["items"]
                self.assertEqual([x["num"] for x in items[place]], [num], (text, typed))
        for text, n in (("ÉTAT : FINI : message lu", 0), ("ÉTAT : QUESTION : et le vert ?", 1)):
            with mock.patch.object(s, "last_answer", return_value=(text, False)):
                self.assertEqual(len(s.refresh()["items"]["depassees"]), n, text)
        s.sends[num] = {"state": "sent", "note": "", "say": "Oui", "to": "Trois"}
        with mock.patch.object(s, "last_answer", return_value=("C'est fait.", False)), \
                mock.patch.object(s, "recover"):
            self.assertEqual(len(s.refresh()["items"]["questions"]), 1)

    def test_when_the_operator_last_typed(self):
        path = os.path.join(self.dir, "talk.jsonl")

        def add(at, **kw):
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(dict({"type": "user", "message": {"content": "x"},
                                         "timestamp": "2026-01-01T00:00:%02dZ" % at}, **kw)) + "\n")
            return widget.transcripts.typed_at(path) % 60
        human = {"origin": {"kind": "human"}, "promptSource": "typed"}
        self.assertEqual(widget.transcripts.typed_at(path), 0)
        self.assertEqual([add(1), add(2, **human), add(3, isMeta=True, origin={"kind": "peer"}),
                          add(4, origin={"kind": "task-notification"}, promptSource="system"),
                          add(5, promptSource="typed"), add(6, type="assistant"),
                          add(7, type="attachment", attachment={"type": "queued_command", **human}),
                          add(8, type="attachment", attachment={"type": "queued_command",
                                                                "origin": {"kind": "peer"}})],
                         [0, 2, 2, 2, 5, 5, 7, 7])
        with open(path, "a", encoding="utf-8") as f:              # half a line, then the rest
            f.write('{"type": "user", "promptSource": "typed", ')
        self.assertEqual(widget.transcripts.typed_at(path) % 60, 7)
        with open(path, "a", encoding="utf-8") as f:
            f.write('"timestamp": "2026-01-01T00:00:09Z"}\n')
        self.assertEqual(widget.transcripts.typed_at(path) % 60, 9)

    def test_closed_agents(self):
        old = os.path.join(self.dir, "t.jsonl")
        with open(old, "w"):
            pass
        os.utime(old, (1000, 1000))
        with open(os.path.join(self.dir, "reaper_registry.json"), "w", encoding="utf-8") as f:
            json.dump([{"name": n, "session_id": i, "closed": c, "cwd": ""} for n, i, c in (
                ("rouvert", "1", 5), ("fermé", "2", 5), ("fermé à la main", "3", None),
                ("sur le tableau", "4", 5), ("démarre", None, None))], f)
        self.session("1", "idle")
        s = self.store()
        s.board = {"agents": [self.agent("4", "autre nom")]}
        with mock.patch("widget.transcript_of", lambda sid: old if sid == "3" else None):
            self.assertEqual([(a["name"], a["closed"]) for a in s.refresh()["closed"]],
                             [("fermé à la main", 1000), ("fermé", 5)])

    def test_silent_work_is_work(self):
        self.session("1", "busy")
        for n, odd in enumerate(("[]", "null", "{", '{"sessionId": ["a"], "pid": 1}')):
            with open(os.path.join(widget.SESSIONS, "%d.json" % n), "w") as f:
                f.write(odd)
        self.session("1", "busy")
        s = self.store()
        s.board = {"agents": [self.agent("1", "Un"), self.agent("2", "Deux")]}
        self.assertEqual([a["status"] for a in s.refresh()["agents"]], ["travaille", "repos"])

    def test_a_failed_reading_is_not_a_reading(self):
        s = self.store()
        with mock.patch("prs.fetch_all", side_effect=OSError("panne")):
            s.read_prs()
        got = s.refresh()
        self.assertEqual((got["pr_at"], got["unread"], list(got["pr_error"])), (0, [REPO], [REPO]))
        s.read_prs()
        got = s.refresh()
        self.assertEqual((got["pr_at"] > 0, got["unread"], got["pr_error"]), (True, [], {}))

    def test_the_lead_that_waits_comes_first(self):
        s = self.store(rules=[{"dept": "atelier", "words": ["atelier"]}])
        s.board = {"agents": [self.agent("1", "Chef atelier", "permission"),
                              self.agent("2", "Chef atelier 2", "travaille")]}
        self.assertEqual(self.lead(s)[0]["sid"], "1")

    def test_the_lead_of_the_whole_department_before_a_topic(self):
        s = self.store(rules=[{"dept": "atelier", "words": ["atelier"]},
                              {"dept": "atelier", "topic": "bois", "words": ["bois"]}])
        topic = self.agent("1", "Chef-bois", "travaille")
        s.board = {"agents": [topic]}
        self.assertEqual(self.lead(s)[0], {"name": "Chef-bois", "sid": "1"})
        s.board = {"agents": [topic, self.agent("2", "Chef : atelier")]}
        self.assertEqual(self.lead(s)[0]["sid"], "2")

    def test_a_corrected_rule_corrects_the_remembered_lead(self):
        s = self.store(rules=[{"dept": "atelier", "words": ["ventes"]}])
        s.board = {"agents": [self.agent("1", "Chef ventes")]}
        self.assertEqual(self.lead(s)[0]["sid"], "1")
        s = self.store(rules=[{"dept": "acquisition", "words": ["ventes"]}])
        s.board = {"agents": []}
        self.assertEqual(self.lead(s), (None, True))
        self.assertEqual(self.lead(s, "acquisition")[0], {"name": "Chef ventes", "sid": None})

    def test_a_lead_only_the_files_know(self):
        with open(os.path.join(self.dir, "reaper_registry.json"), "w", encoding="utf-8") as f:
            json.dump([{"name": "Chef atelier", "session_id": "9", "closed": 5, "cwd": ""}], f)
        s = self.store(rules=[{"dept": "atelier", "words": ["atelier"]}])
        self.assertEqual(self.lead(s), ({"name": "Chef atelier", "sid": None}, False))
        for bad in ("{", "[1]", '{"atelier": 4}', '{"atelier": {"name": 4}}'):
            with brain.connect() as c:
                brain.set_meta(c, "brain:leads", bad)
            self.assertEqual(self.lead(s)[0]["name"], "Chef atelier")

    def test_work_left_on_this_pc(self):
        def run(cwd, *a):
            subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", *a],
                           check=True, capture_output=True)
        copy, side = os.path.join(self.dir, "copy"), os.path.join(self.dir, "side")
        os.mkdir(copy)
        run(copy, "init", "-b", "main")
        run(copy, "remote", "add", "origin", "https://github.com/%s.git" % REPO)
        for name in ("a.txt", "b.txt"):
            with open(os.path.join(copy, name), "w") as f:
                f.write("1")
        run(copy, "add", ".")
        run(copy, "commit", "-m", "one")
        run(copy, "worktree", "add", "-b", "feat/x", side)
        sha = widget.git(copy, "rev-parse", "HEAD")[1].strip()

        def left(repo=REPO, branch="feat/x", sha=sha):
            return widget.left_behind(repo, branch, sha, [self.dir, copy, side])
        self.assertEqual(left(), ([], True))
        for other in (left(repo="x" + REPO), left(branch="absent")):
            self.assertEqual(other, (None, True))
        self.assertEqual(left(sha="0" * 40), ([], False))        # pushed from elsewhere
        for fails in ("status", "worktree"):
            got = widget.left_behind(REPO, "feat/x", sha, [copy], lambda cwd, *a: (
                (1, "") if a[0] == fails else widget.git(cwd, *a)))
            self.assertEqual(got, ([], False), fails)
        run(side, "commit", "--allow-empty", "-m", "two")
        self.assertEqual(left()[0], ["1 commit pas sur GitHub"])
        for name in ("a.txt", "b.txt"):
            with open(os.path.join(side, name), "w") as f:
                f.write("2")
        self.assertEqual(left()[0], ["1 commit pas sur GitHub", "2 fichiers modifiés"])
        with open(os.path.join(side, "c.txt"), "w") as f:
            f.write("new")
        self.assertEqual(left()[0][2:], ["1 nouveau fichier jamais ajouté à git"])
        run(side, "stash")
        self.assertEqual(left()[0], ["1 commit pas sur GitHub", "1 remise de côté (git stash)",
                                     "1 nouveau fichier jamais ajouté à git"])
        run(side, "stash", "pop")
        run(side, "checkout", "--detach")
        self.assertEqual(len(left()[0]), 3)                      # its folder counts still
        run(side, "commit", "--allow-empty", "-m", "three")
        self.assertIn("1 commit pas sur GitHub (dossier sans branche)", left()[0])
        run(side, "branch", "autre")
        self.assertIn("2 commits pas sur GitHub (branche locale « autre »)", left()[0])
        run(side, "branch", "-D", "autre")
        run(side, "reset", "--soft", "HEAD~1")
        stop = os.path.join(copy, ".git", "worktrees", "side", "rebase-merge")
        os.mkdir(stop)
        with open(os.path.join(stop, "head-name"), "w") as f:
            f.write("refs/heads/feat/x\n")
        self.assertEqual(len(left()[0]), 3)
        with open(os.path.join(stop, "head-name"), "w") as f:     # a rebase begun on no branch
            f.write("detached HEAD\n")
        self.assertEqual(len(left()[0]), 3)
        with open(os.path.join(stop, "head-name"), "w") as f:
            f.write("refs/heads/feat/x\n")
        run(copy, "worktree", "add", "-b", "feat/y", side + "2")
        shutil.rmtree(side + "2")                                 # deleted by hand
        self.assertEqual(left(branch="feat/y"), (
            ["1 commit pas sur GitHub (branche locale « feat/x »)"], True))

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
                  mock.patch.object(widget, "screen_size", lambda: (1920, 1080)),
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
        p.held = True
        self.at[:2] = 300, 200
        self.held = -32768
        p.settle()
        self.assertEqual(p.corners, {})                  # the button is still down
        self.held = 0
        p.settle()
        self.assertEqual(p.corners["free@1920x1080"], (644, 660))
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
        p.held = True
        self.at[:2] = 300, 200
        p.settle()
        with open(widget.LOG, encoding="utf-8") as f:
            self.assertEqual([x.split(" ", 2)[2] for x in f], ["moved to 300, 200\n"])

    def test_a_remote_desktop_changes_the_screen_and_back(self):
        """Windows moves the window itself then: no drag, and the place comes back after."""
        _, p = self.app()
        p.place("wide")
        p.held = True
        self.at[:2] = 100, 100
        p.settle()
        mine, corners = list(self.at), dict(p.corners)
        with mock.patch.object(widget, "work_area", lambda corner=None: (0, 0, 920, 1950)), \
                mock.patch.object(widget, "screen_size", lambda: (920, 2000)):
            self.at[:2] = 0, 0
            p.settle()
            self.assertEqual(self.at, [8, 8, 904, 1934])  # all of a narrow screen
            p.settle()
            self.assertEqual(p.corners, corners)
            p.place("compact")
            p.held = True
            self.at[:2] = 100, 300                       # a real drag, on the small screen
            p.settle()
            self.assertEqual(self.at[:2], [100, 300])
            p.place("wide")
        self.at[:2] = 40, 40
        p.settle()
        self.assertEqual(self.at, mine)
        self.assertEqual(p._corner(), corners["free@1920x1080"])
        self.at[:] = 0, 0, 900, 700                      # moved once more, the screen being back
        p.settle()
        self.assertEqual((self.at, p._corner()), (mine, corners["free@1920x1080"]))

    def test_the_taskbar_hides(self):
        _, p = self.app()
        p.place("compact")
        p.held = True
        self.at[:2] = 300, 200
        p.settle()
        with mock.patch.object(widget, "work_area", lambda corner=None: (0, 0, 1920, 1080)):
            p.settle()
            self.assertEqual(self.at, [300, 200, 344, 460])

    def test_a_screen_a_little_wider_than_the_column(self):
        for width, high in ((1015, 1934), (1016, 846)):
            got = widget.geometry("wide", "ent", None, (0, 0, width, 1950))
            self.assertEqual((got[2] < widget.NARROW, got[3]), (high == 1934, high))

    def test_a_monitor_with_another_scale(self):
        _, p = self.app()
        p.place("compact")
        # at 150 % on the left monitor, known only once the window is there
        widget._u.GetDpiForWindow.side_effect = lambda h: 144 if self.at[0] < 500 else 96
        p.held = True
        self.at[:2] = 300, 200
        p.settle()
        self.assertEqual(self.at[2:], [516, 690])
        widget._u.GetDpiForWindow.side_effect = lambda h: 96
        p.settle()
        self.assertEqual(self.at[2:], [344, 460])

    def test_left_half_outside_it_comes_back(self):
        _, p = self.app()
        p.place("compact")
        p.held = True
        self.at[:2] = 1800, 1000
        p.settle()
        self.assertEqual(self.at, [1568, 572, 344, 460])

    def test_the_side_bar_has_its_own_place(self):
        _, p = self.app()
        p.place("compact")
        free = list(self.at)
        p.place("bar")
        p.held = True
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
