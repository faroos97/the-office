"""Answering from the widget, with a console that only exists here."""
import json
import os
import sys
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import brain  # noqa: E402
import reply  # noqa: E402
import widget  # noqa: E402
from test_widget import Base  # noqa: E402

RULE, WIDTH = "─" * 60, 60


class Screen:
    """Claude Code's prompt: text, cursor, and what it does with the keys it gets."""

    def __init__(self, text="", at=None, ghost="", shown=True, sign="❯"):
        self.sign = sign
        self.text, self.at = text, len(text) if at is None else at
        self.ghost, self.shown, self.sent, self.keys = ghost, shown, [], []
        self.on_paste, self.foot, self.name = lambda: None, [], ""

    def read(self):
        if not self.shown:
            return ["Do you want to proceed?", " ❯ 1. Yes", "   2. No", "esc to cancel"], 1, 1
        row = self.text or self.ghost
        rows = [row[i:i + WIDTH] for i in range(0, len(row), WIDTH)] or [""]
        lines = ["● answer", RULE + self.name] + [(self.sign + "\xa0" if not i else "  ") + r
                                      for i, r in enumerate(rows)] + [RULE, "  footer"] + self.foot
        y = min(self.at // WIDTH, len(rows) - 1)
        return lines, 2 + self.at - y * WIDTH, 2 + y

    def write(self, text, vk=0):
        self.keys.append(text)
        if text == "\r":
            self.sent.append(self.text)
            self.text, self.at = "", 0
        elif text.startswith("\b"):
            n = min(len(text), self.at)
            self.text, self.at = self.text[:self.at - n] + self.text[self.at:], self.at - n
        else:
            new = text.replace("\x1b[200~", "").replace("\x1b[201~", "")
            self.text = self.text[:self.at] + new + self.text[self.at:]
            self.at += len(new)
            self.on_paste()


def type_into(screen, message="Oui, à ta question : « on part ? ».", good=lambda: True):
    return reply.type_into(screen, message, good, pause=lambda s: None)


class Typing(unittest.TestCase):
    def test_empty_prompt(self):
        for s in (Screen(), Screen(ghost='Try "fix"', at=0), Screen(ghost="lance les tests", at=0)):
            self.assertEqual(type_into(s), "sent")
            self.assertEqual(s.sent, ["Oui, à ta question : « on part ? »."])

    def test_plain_console(self):
        """Claude Code draws > instead of ❯ in a console without TERM or Windows Terminal."""
        s = Screen(sign=">")
        self.assertEqual((type_into(s), len(s.sent)), ("sent", 1))
        s = Screen("mon brouillon", sign=">")
        self.assertEqual((type_into(s), s.keys), ("draft", []))

    def test_a_menu_between_two_rules_is_not_the_prompt(self):
        for sign in "❯>":
            lines = [RULE, sign + " 1. Yes", "  2. No", RULE]
            self.assertIsNone(reply.prompt_box(lines, 2, 1))

    def test_long_text_on_several_lines(self):
        s = Screen()
        self.assertEqual(type_into(s, "mot " * 150), "sent")

    def test_a_permission_gets_no_key(self):
        s = Screen(shown=False)
        self.assertEqual((type_into(s), s.keys), ("busy", []))

    def test_the_window_shows_an_agent_of_the_session(self):
        """Seen for real: the answer went to a sub-agent whose conversation was on the screen."""
        under = ["", "  ( ) main", "  ●   general-purpose   1h 16m"]
        s = Screen(ghost="Message @general-purpose…", at=0)
        self.assertEqual((type_into(s), s.keys), ("elsewhere", []))
        for line in ("  ( ) main", "  ○ main", "❯ ◯ main"):
            s = Screen("un brouillon")
            s.foot = [line]
            self.assertEqual((type_into(s), s.keys), ("elsewhere", []), line)
        s = Screen()                                     # opened while the text was typed
        s.on_paste = lambda: s.foot.extend(under)
        self.assertEqual((type_into(s), s.sent, s.text), ("elsewhere", [], ""))
        s = Screen()                                     # the same, with no list of agents
        s.name = " the session ─"
        s.on_paste = lambda: setattr(s, "name", " an agent ─")
        self.assertEqual((type_into(s), s.sent, s.text), ("elsewhere", [], ""))
        s = Screen()                                     # and the last look before Enter fails
        real, n = s.read, []

        def read():
            n.append(1)
            return (["", ""], 0, 0) if s.foot and len(n) % 2 else real()
        s.read, s.on_paste = read, lambda: s.foot.extend(under)
        self.assertEqual((type_into(s)[:5], s.sent), ("elsew", []))
        for line in ("  ○ main-worker   3m", "  ● main", "  (●) main", "  ○ general-purpose", "  main"):
            s = Screen()
            s.foot = [line]
            self.assertEqual(type_into(s), "sent", line)

    def in_list(self, screen, rows, at):
        """The cursor is on row `at` of the list under the prompt, until Escape."""
        real, write, open_ = screen.read, screen.write, [True]

        def read():
            lines, x, y = real()
            lines = lines[:-1] + ["  ↑/↓ to select"] + rows if open_[0] else lines + rows
            return (lines, 0, len(lines) - len(rows) + at) if open_[0] else (lines, x, y)

        def key(text, vk=0):
            if text == "\x1b":
                screen.keys.append(text)
                open_[0] = False
            else:
                self.assertFalse(open_[0], "typed while the list has the keys")
                write(text, vk)
        screen.read, screen.write = read, key
        return screen

    def test_the_cursor_is_still_in_the_list_of_conversations(self):
        """Seen for real: after a choice in the list the cursor stays there."""
        agent = ["  ( ) main", "> ●   general-purpose  Sleep"]
        for rows, at in ((agent, 1), (["> ( ) main", "  ●   general-purpose  Sleep"], 0)):
            s = self.in_list(Screen(ghost="Message @general-purpose…", at=0), rows, at)
            self.assertEqual((type_into(s), s.keys), ("elsewhere", []))
        for rows, at in ((["> ● main", "  ( ) general-purpose  Sleep"], 0),
                         (["  ● main", "> ( ) general-purpose  Sleep"], 1),
                         (["❯ ● main", "  ○ general-purpose  Sleep"], 0)):
            s = self.in_list(Screen(ghost="lance les tests", at=0), rows, at)
            self.assertEqual((type_into(s), len(s.sent), s.keys[0]), ("sent", 1, "\x1b"))
            s = self.in_list(Screen("mon brouillon"), rows, at)
            self.assertEqual((type_into(s), s.keys, s.text), ("draft", ["\x1b"], "mon brouillon"))
        s = self.in_list(Screen(), ["> ● main"], 0)
        self.assertEqual((type_into(s, good=lambda: False), s.keys), ("changed", []))
        s = self.in_list(Screen(), ["> ● main"], 0)      # a permission opens meanwhile

        def asks():
            s.read = Screen(shown=False).read
            return True
        self.assertEqual((type_into(s, good=asks), s.keys), ("busy", []))
        s = self.in_list(Screen(), ["> ● main"], 0)      # or an agent is chosen

        def chosen():
            s.read = self.in_list(Screen(), agent, 1).read
            return True
        self.assertEqual((type_into(s, good=chosen), s.keys), ("elsewhere", []))
        self.assertFalse(reply.in_list([RULE, "❯\xa0old", RULE, "❯\xa0", RULE, "  ● main"], 2, 3))
        s = self.in_list(Screen(), ["> 1. Yes", "  2. No"], 0)      # any other menu
        self.assertEqual((type_into(s), s.keys), ("busy", []))

    def test_a_draft_is_left_alone(self):
        s = Screen("mon brouillon")
        self.assertEqual((type_into(s), s.keys, s.text), ("draft", [], "mon brouillon"))

    def test_a_draft_with_the_cursor_at_its_start_is_put_back(self):
        s = Screen("mon brouillon", at=0)
        self.assertEqual((type_into(s), s.text, s.sent), ("draft", "mon brouillon", []))

    def test_question_changed_at_the_last_moment(self):
        s, answers = Screen(), [True, False]
        self.assertEqual(type_into(s, good=lambda: answers.pop(0)), "changed")
        self.assertEqual((s.text, s.sent), ("", []))

    def test_a_key_typed_meanwhile_stops_everything(self):
        s = Screen()

        def key():
            s.text, s.at = s.text + "x", s.at + 1
        s.on_paste = key
        self.assertEqual((type_into(s), s.sent), ("mixed", []))

    def test_a_reading_in_the_middle_of_a_redraw(self):
        """One wrong frame, at any moment, neither stops nor sends anything."""
        for bad in range(12):
            s, n, read = Screen(), [0], Screen.read

            def torn():
                n[0] += 1
                return (["x"], 0, 0) if n[0] == bad else read(s)
            s.read = torn
            self.assertEqual((type_into(s), len(s.sent)), ("sent", 1), bad)

    def test_the_same_answer_already_there_is_not_typed_twice(self):
        s = Screen("Oui, à ta question : « on part ? ».")
        self.assertEqual((type_into(s), s.keys), ("sent", ["\r"]))

    def test_a_paste_that_never_arrives_is_tried_again_later(self):
        s = Screen()
        s.write = lambda text, vk=0: setattr(s, "ghost", "une suggestion")
        self.assertEqual((type_into(s), s.sent), ("busy", []))

    def test_a_permission_that_appears_meanwhile(self):
        s = Screen()
        s.on_paste = lambda: setattr(s, "shown", False)
        self.assertEqual((type_into(s), s.sent), ("stuck", []))


class Words(unittest.TestCase):
    def test_yes_or_no(self):
        for q in ("veux-tu que j'analyse le fichier ?", "je fusionne #4 et #2 ?",
                  "j'installe la tâche qui ouvre le widget ?", "est-ce que je continue ?",
                  "peux-tu me le donner quand il arrive ?", "on garde ça"):
            self.assertTrue(reply.yes_no(q), q)
        for q in ("quelle couleur veux-tu ?", "le bleu ou le vert ?", "comment je continue ?",
                  "C'est prêt. À quelle heure ?", "que veux-tu garder ?", "on part quand ?"):
            self.assertFalse(reply.yes_no(q), q)

    def test_sensitive_subjects(self):
        for q in ("je paie la facture ?", "je supprime le dossier ?", "j'envoie le courriel ?",
                  "je publie ?", "j'active les relances de 8 h ?", "je fusionne #4 ?", "on met 20 $ ?", "je déploie ?"):
            self.assertTrue(reply.risky(q), q)
        self.assertFalse(reply.risky("veux-tu que j'analyse le fichier du plantage ?"))

    def test_the_message_quotes_the_question(self):
        x = {"num": 12, "kind": "question", "text": "on part ?"}
        self.assertEqual(reply.compose("oui", x, "", True), "Oui, à ta question Q12 : « on part ? ».")
        self.assertNotIn("Q12", reply.compose("non", x, "", False))
        x = {"num": 3, "kind": "blocage", "text": "essayer"}
        self.assertEqual(reply.compose("fait", x, "ok", True),
                         "C'est fait, le blocage Q3 : « essayer ». Commentaire : ok")
        long = reply.compose("texte", {"num": 1, "kind": "question", "text": "a" * 600},
                             "b" * 450, True)
        self.assertLessEqual(len(long), reply.MESSAGE_MAX)
        self.assertIn("b" * 450, long)

    def test_no_control_character_leaves(self):
        got = reply.one_line("a\x1b[201~\r\nb\x03\u202ec")
        self.assertFalse([c for c in got if ord(c) < 32 or c == "\u202e"])


class Answer(Base):
    QUESTION = "on part ?"

    def setUp(self):
        super().setUp()
        self.paths = {s: os.path.join(self.dir, s + ".jsonl") for s in ("agent", "boss")}
        self.status = {"agent": "idle", "boss": "idle"}
        self.since, self.twins = None, 0
        for sid in self.paths:
            self.says(sid, "Voilà.\nÉTAT : QUESTION : " + self.QUESTION)
        for name, value in (("transcript_of", self.paths.get), ("find_session", self.find)):
            p = mock.patch.object(widget, name, value)
            p.start()
            self.addCleanup(p.stop)
        with brain.connect() as c:
            self.q = brain.add(c, "question", self.QUESTION, "agent", session_id="agent",
                               agent="Essai")
            self.b = brain.add(c, "blocage", "essayer", "manuel", session_id="agent")
        self.s = self.store(orchestrator={"session_id": "boss"})
        self.typed, self.result, self.asked = [], "sent", []
        self.s.type = self.type

    def find(self, sid, title=None):
        return self.status.get(sid) and {"pid": 1 if sid == "agent" else 2, "sid": sid,
                                         "status": self.status[sid], "twins": self.twins,
                                         "since": self.since or time.time() + 1}

    def line(self, sid, kind, text):
        with open(self.paths[sid], "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": kind, "timestamp": "2030-01-01T10:00:00Z", "message": {
                "role": kind, "stop_reason": "end_turn",
                "content": [{"type": "text", "text": text}]}}) + "\n")

    def says(self, sid, text):
        self.line(sid, "assistant", text)

    def type(self, pid, message, still_good):
        if not still_good():
            return "changed"
        self.typed.append((pid, message))
        if self.result == "sent":
            self.line("agent" if pid == 1 else "boss", "user", message)
        return self.result

    def reply(self, how="oui", text="", num=None, seen=None, yes=True):
        num = num or self.q
        return self.s.reply(num, seen or (self.QUESTION if num == self.q else "essayer"), how,
                            text, lambda t: self.asked.append(t) or yes)

    def state(self, num=None):
        return self.s.sends[num or self.q]["state"]

    def item(self, num=None):
        return self.s._item(num or self.q)[0]

    def test_sent_then_received_then_closed(self):
        self.assertTrue(self.reply()["ok"])
        self.assertEqual(self.typed, [])                 # the click only takes the answer
        self.s.pump()
        self.assertEqual((self.state(), self.item()["state"]), ("sent", "open"))
        self.s.pump()
        self.assertEqual((self.state(), self.item()["state"], self.item()["answer"],
                          self.item()["closed_by"]), ("received", "closed", "Oui", "reponse"))
        self.assertEqual(self.typed, [(1, "Oui, à ta question : « on part ? ».")])
        self.assertEqual(self.asked, [])

    def test_double_click(self):
        got = []
        ts = [threading.Thread(target=lambda: got.append(self.reply()["ok"])) for _ in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        for _ in range(4):
            self.s.pump()
        self.assertEqual((got.count(True), len(self.typed)), (1, 1))

    def test_waits_for_rest(self):
        self.reply("texte", "demain")
        for status, word in (("busy", "travail"), ("waiting", "permission"), (None, "fermée"),
                             ("shell", "au repos")):
            self.status["agent"] = status
            self.s.pump()
            self.assertEqual((self.state(), self.typed), ("waiting", []))
            self.assertIn(word, self.s.sends[self.q]["note"])
        self.status["agent"] = "idle"
        self.s.pump()
        self.assertEqual(len(self.typed), 1)

    def test_one_window_one_answer_at_a_time(self):
        with brain.connect() as c:
            more = [brain.add(c, "blocage", "chose %d" % i, "manuel") for i in range(2)]
        nums = [self.b] + more
        for n, seen in zip(nums, ("essayer", "chose 0", "chose 1")):
            self.assertTrue(self.reply("fait", num=n, seen=seen)["ok"])
        self.status["boss"] = "busy"
        self.s.pump()
        self.assertIn("Q%d" % self.b, self.s.sends[more[0]]["note"])
        self.status["boss"], self.since = "idle", time.time() - 5
        for _ in range(4):                       # the file still shows the idle from before
            self.s.pump()
        self.assertEqual((len(self.typed), self.state(self.b)), (1, "received"))
        self.assertIn("précédente", self.s.sends[more[0]]["note"])
        self.since = None                        # it took that answer and is at rest again
        for i in range(3):
            self.s.pump()
            self.assertLessEqual([self.state(n) for n in nums].count("sent"), 1)
        for _ in range(3):
            self.s.pump()
        self.assertEqual(["« %s »" % t in m for t, (_, m) in
                          zip(("essayer", "chose 0", "chose 1"), self.typed)], [True] * 3)
        self.assertEqual(len(self.typed), 3)

    def test_two_windows_are_shown_on_the_card(self):
        self.twins = 1
        self.assertEqual(self.s.refresh()["items"]["questions"][0]["twins"], 1)

    def test_a_question_that_changed_is_not_answered(self):
        self.status["agent"] = "busy"
        self.reply("texte", "demain")
        self.says("agent", "ÉTAT : QUESTION : je supprime tout ?")
        self.status["agent"] = "idle"
        self.s.pump()
        self.assertEqual((self.state(), self.typed), ("failed", []))
        x = next(x for x in self.s.refresh()["items"]["depassees"] if x["num"] == self.q)
        self.assertEqual((x["draft"], x["moved"], x["state"]), ("demain", True, "open"))
        self.assertFalse(self.reply()["ok"])
        self.assertFalse(self.reply(seen="autre ?")["ok"])

    def test_failure_keeps_the_question_and_the_text(self):
        self.result = "stuck"
        self.reply("texte", "demain")
        self.s.pump()
        self.assertEqual((self.state(), self.item()["state"]), ("failed", "open"))
        self.result = "sent"
        self.assertTrue(self.reply("texte", "demain")["ok"])          # a new click may retry

    def test_no_receipt_is_a_failure(self):
        self.reply()
        self.s.pump()
        with open(self.paths["agent"], "r+b") as f:
            f.truncate(self.s.sends[self.q]["offset"])
        self.s.pump()
        self.assertEqual(self.state(), "sent")
        self.s.sends[self.q]["at"] -= reply.RECEIPT_WAIT + 1
        self.s.pump()
        self.assertEqual((self.state(), self.item()["state"]), ("failed", "open"))

    def test_a_manual_item_goes_to_the_floor_manager(self):
        self.assertFalse(self.reply("oui", num=self.b)["ok"])
        self.assertTrue(self.reply("fait", "vu", num=self.b)["ok"])
        self.s.pump()
        self.s.pump()
        self.assertEqual([p for p, _ in self.typed], [2])
        self.assertEqual((self.item(self.b)["closed_by"], self.item(self.b)["answer"]),
                         ("fait", "C'est fait. vu"))

    def test_sensitive_question_asks_first(self):
        self.says("agent", "ÉTAT : QUESTION : je supprime le dossier ?")
        with brain.connect() as c:
            n = brain.add(c, "question", "je supprime le dossier ?", "agent", session_id="agent")
        seen = "je supprime le dossier ?"
        self.assertFalse(self.reply(num=n, seen=seen, yes=False)["ok"])
        self.s.pump()
        self.assertEqual((self.typed, len(self.asked)), ([], 1))
        self.assertIn(seen, self.asked[0])
        self.assertTrue(self.reply(num=n, seen=seen)["ok"])

    def test_nothing_leaves_from_the_database(self):
        """A text kept in office.db is shown again; only a new click sends it."""
        self.status["agent"] = "busy"
        self.reply("texte", "demain")
        again = self.store(orchestrator={"session_id": "boss"})
        again.type = self.type
        self.status["agent"] = "idle"
        again.pump()
        self.assertEqual((self.typed, again.sends), ([], {}))
        self.assertEqual(again.refresh()["items"]["questions"][0]["draft"], "demain")

    def test_cancel(self):
        self.status["agent"] = "busy"
        self.reply()
        self.assertTrue(self.s.cancel(self.q))
        self.status["agent"] = "idle"
        self.s.pump()
        self.assertEqual(self.typed, [])

    def test_removed_without_an_answer_is_not_a_yes(self):
        app = mock.Mock(store=self.s)
        app.write = lambda what: widget.App.write(app, what)
        bridge = widget.Bridge(mock.Mock(app=app))
        self.assertTrue(bridge.drop(self.q, ""))
        self.assertEqual((self.item()["closed_by"], self.item()["answer"], self.typed),
                         ("retire", None, []))

    def test_questions_wait_in_one_line(self):
        with brain.connect() as c:
            brain.add(c, "question", "et le logo ?", "orchestrateur", time.time() - 50, "boss")
        d = self.s.refresh()
        self.assertEqual([x["to"] for x in d["items"]["questions"]], ["Essai", "Orchestrateur"])
        self.assertIn("Voilà.", d["items"]["questions"][0]["said"])
        json.dumps(d)


if __name__ == "__main__":
    unittest.main()
