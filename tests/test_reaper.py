import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import reaper  # noqa: E402

DONE = [{"role": "assistant", "text": "Fait.\nÉTAT : FINI : livré"}]


def agent(**kw):
    return dict({"task": "Essai", "state": "waiting", "is_manager": False,
                 "activity": "finished, waiting for you", "state_secs": 1500}, **kw)


def window(name="Essai", born=1000.0):
    return {"ppid": 1, "name": "cmd.exe", "born": born,
            "cmd": 'cmd  /v:on /s /k "title %s & claude"' % name}


class Reaper(unittest.TestCase):
    def test_closes_only_finished_with_final_message(self):
        inf = float("inf")
        self.assertIsNone(reaper.why_not(agent(), 20, DONE, inf))
        for a in (agent(state="working"), agent(state="blocked"), agent(state_secs=1100),
                  agent(is_manager=True), agent(task="Tuteur maths MAT145"),
                  agent(task="Jeu de rôle The Office"),
                  agent(task="Organisateur d'études automne 2026")):
            self.assertIsNotNone(reaper.why_not(a, 20, DONE, inf), a)
        self.assertIsNotNone(reaper.why_not(agent(), 20, DONE, 30))

    def test_question_pause_or_no_text_is_not_final(self):
        for text in ("ÉTAT : QUESTION : oui ?", "x\nÉTAT : PAUSE : attend y", ""):
            self.assertFalse(reaper.final_message([{"role": "assistant", "text": text}]))
        self.assertFalse(reaper.final_message([{"role": "user", "text": "stop"}]))
        self.assertFalse(reaper.final_message([]))

    def test_window_match_is_exact(self):
        rec = {"name": "Essai", "launched": 999.0, "pid": None, "born": None}
        self.assertEqual(reaper.find_window(rec, {5: window()}), 5)
        self.assertIsNone(reaper.find_window(rec, {5: window("Essai 2")}))
        self.assertIsNone(reaper.find_window(rec, {5: window(born=500.0)}))   # opened before
        rec.update(pid=5, born=1000.0)
        self.assertIsNone(reaper.find_window(rec, {5: window(born=2000.0)}))  # pid reused


if __name__ == "__main__":
    unittest.main()
