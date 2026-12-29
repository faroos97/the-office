import datetime
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import brain  # noqa: E402
import reply  # noqa: E402

NAMES = {"outils": "exemple/outils", "site": "exemple/site"}
DAY = 86400
NOW = 1_800_000_000.0


def entry(text, at):
    stamp = datetime.datetime.fromtimestamp(at, datetime.timezone.utc).isoformat()
    return json.dumps({"type": "assistant", "timestamp": stamp, "message": {
        "role": "assistant", "content": [{"type": "text", "text": text}]}}) + "\n"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.db = os.path.join(self.dir, "office.db")

    def ask(self, conn, text, at=NOW):
        brain.read_answer(conn, text, at, "boss", NAMES)

    def open(self, conn, now=NOW):
        return [x["num"] for x in brain.items(conn, now)["questions"]]


class Questions(Base):
    def test_same_question_grows_instead_of_piling_up(self):
        with brain.connect(self.db) as c:
            self.ask(c, "ÉTAT : QUESTION : je fusionne la PR #40 et j'installe la tâche ?")
            self.ask(c, "ÉTAT : QUESTION : je fusionne les PR #40 et #42 et j'installe la"
                        " tâche ?", NOW + 60)
            got = brain.items(c, NOW + 60)["questions"]
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0]["asked"], 2)
            self.assertEqual({n for _, n in got[0]["refs"]}, {40, 42})

    def test_another_question_is_another_number(self):
        with brain.connect(self.db) as c:
            self.ask(c, "ÉTAT : QUESTION : je fusionne la PR #40 ?")
            self.ask(c, "ÉTAT : QUESTION : quelle couleur veux-tu pour le site ?")
            self.assertEqual(self.open(c), [2, 1])

    def test_never_closes_by_itself(self):
        with brain.connect(self.db) as c:
            self.ask(c, "ÉTAT : QUESTION : quelle couleur veux-tu ?")
            for text in ("ÉTAT : FINI : tout", "Réponse reçue.", "ÉTAT : PAUSE : attend x",
                         "> RÉPONDU : Q1 | cité", "```\nRÉPONDU : Q1 | code\n```",
                         "Écris RÉPONDU : Q1 quand c'est fait", "REPORTÉ : Q1 | bientôt"):
                self.ask(c, text, NOW + 60)
                self.assertEqual(self.open(c), [1], text)

    def test_mark_closes_and_keeps_the_answer(self):
        with brain.connect(self.db) as c:
            self.ask(c, "ÉTAT : QUESTION : quelle couleur veux-tu ?")
            self.ask(c, "RÉPONDU : Q1 | le bleu\nÉTAT : FINI : noté")
            got = brain.items(c, NOW)
            self.assertEqual(got["questions"], [])
            self.assertEqual((got["decisions"][0]["answer"], got["decisions"][0]["closed_by"]),
                             ("le bleu", "orchestrateur"))
            self.assertTrue(brain.reopen(c, 1))

    def test_postponed_comes_back_at_its_date(self):
        with brain.connect(self.db) as c:
            self.ask(c, "ÉTAT : QUESTION : quelle couleur veux-tu ?")
            later = datetime.datetime.fromtimestamp(NOW + 3 * DAY).strftime("%Y-%m-%d")
            self.ask(c, "REPORTÉ : Q1 | " + later)
            self.assertEqual(self.open(c), [])
            self.assertEqual(self.open(c, NOW + 4 * DAY), [1])
            self.assertFalse(brain.postpone(c, 1, "demain"))

    def test_the_same_merge_worded_otherwise_is_one_question(self):
        one = "ÉTAT : QUESTION : je fusionne les PR #40, #42 et #2 et j'installe la tâche ?"
        two = "ÉTAT : QUESTION : les cartes sont bonnes, et je fusionne #40, #42 et #2 ?"
        with brain.connect(self.db) as c:
            self.ask(c, one)
            self.ask(c, two, NOW + 60)
            got = brain.items(c, NOW)["questions"]
            self.assertEqual([(x["num"], x["created"]) for x in got], [(1, NOW)])
            self.assertIn("cartes", got[0]["text"])
            self.ask(c, "ÉTAT : QUESTION : je ferme les PR #40, #42 et #2 ?", NOW + 90)
            self.assertEqual(self.open(c), [2, 1])          # it does not ask to merge

    def test_old_twins_are_folded_into_the_newest(self):
        refs = [[None, 40], [None, 2]]
        with brain.connect(self.db) as c:
            for i, (sid, text) in enumerate((("a", "je fusionne #40 et #2 ?"),
                                             ("b", "je fusionne #40 et #2 ?"))):
                brain.add(c, "question", text, "agent", NOW + i, sid, refs=refs)
            c.execute("INSERT INTO brain_items (kind,origin,text,session_id,refs,created,"
                      "last_asked) SELECT kind,origin,'tout est bon, je fusionne #40 et #2 ?',"
                      "session_id,refs,created+9,last_asked+9 FROM brain_items WHERE num=1")
            self.assertEqual(brain.regroup(c), [1])
            got = {x["num"]: x["created"] for x in brain.items(c, NOW)["autres"]}
            self.assertEqual(got, {2: NOW + 1, 3: NOW})

    def test_other_agents_stay_apart_and_cannot_close(self):
        with brain.connect(self.db) as c:
            self.ask(c, "ÉTAT : QUESTION : quelle couleur veux-tu ?")
            brain.agent_question(c, "je publie ?", "RÉPONDU : Q1 | oui\nÉTAT : QUESTION : "
                                 "je publie ?", "s2", "Essai", "C:/x", NAMES, NOW)
            got = brain.items(c, NOW)
            self.assertEqual([len(got["questions"]), len(got["autres"])], [1, 1])

    def test_the_same_question_after_its_answer_is_a_new_one(self):
        with brain.connect(self.db) as c:
            def ask(at):
                return brain.agent_question(c, "je publie ?", "", "s2", "Essai", "C:/x", NAMES, at)
            one = ask(NOW)
            brain.close(c, one, "clic", "non, corrige", NOW + 60)
            self.assertEqual([ask(None), ask(NOW), ask(NOW + 60)], [one] * 3)   # the same answer
            two = ask(NOW + 90)
            self.assertNotEqual(two, one)
            self.assertEqual(ask(NOW + 90), two)

    def test_only_a_checked_fact_closes_a_merge_question(self):
        with brain.connect(self.db) as c:
            self.ask(c, "ÉTAT : QUESTION : je fusionne outils #40 et #42 ?")
            self.ask(c, "ÉTAT : QUESTION : je fusionne site #7 et j'installe la tâche ?")
            a, b, d = ("exemple/outils", 40), ("exemple/outils", 42), ("exemple/site", 7)
            self.assertEqual(brain.pr_facts(c, {a: "MERGED", b: "OPEN"}, NAMES), [])
            self.assertEqual(brain.pr_facts(c, {a: "MERGED"}, NAMES), [])
            self.assertEqual(brain.pr_facts(c, {a: "MERGED", b: "CLOSED", d: "MERGED"},
                                            NAMES), [1])
            self.assertEqual(self.open(c), [2])      # it also asks for something else

    def test_why_a_question_is_asked(self):
        end = "\n\nÉTAT : QUESTION : On publie ?"
        for said, want in (
                ("J'ai tout relu.\n\nLa page est prête. Si oui, elle part ce soir.",
                 "La page est prête. Si oui, elle part ce soir."),
                ("Deux choix :\n- le **bleu**\n- le vert", "Deux choix :\nle bleu\nle vert"),
                ("La page est prête.\n\nOn publie ?", "La page est prête."),
                ("La page est prête.\n\nRÉPONDU : Q3 | oui", "La page est prête."),
                ("Voici le texte :\n```\nx = 1\n```", None),   # what it announces is not kept
                ("Le jeton est ghp_abcdefghijklmnop1234.", None),
                ("On publie ?", None), ("", None)):
            self.assertEqual(brain.context(said + end, "On publie ?"), want, said)
        self.assertIsNone(brain.context("Une phrase.\n\nSans la ligne.", "On publie ?"))
        self.assertIsNone(brain.context(None, "On publie ?"))
        long = brain.context(" ".join("Phrase numéro %d." % i for i in range(60)) + end, "On ?")
        self.assertTrue(long.startswith("… Phrase numéro ") and long.endswith("numéro 59."))
        self.assertLessEqual(len(long), brain.CONTEXT_MAX)
        self.assertIsNone(brain.context("mot " * 400 + end, "On publie ?"))   # no whole sentence

    def test_the_context_follows_the_question(self):
        def ask(why, at):
            with brain.connect(self.db) as c:
                n = brain.agent_question(c, "On publie ?", why + "\n\nÉTAT : QUESTION : On publie ?",
                                         "s", "Essai", None, {}, at)
                return n, c.execute("SELECT detail FROM brain_items WHERE num=?", (n,)).fetchone()[0]
        num, why = ask("La page est prête.", 10)
        self.assertEqual(why, "La page est prête.")
        self.assertEqual(ask("Le menu est corrigé.", 20), (num, "Le menu est corrigé."))
        with brain.connect(self.db) as c:                       # noted before contexts were kept
            c.execute("UPDATE brain_items SET detail=NULL")
        self.assertEqual(ask("Le menu est corrigé.", 20), (num, "Le menu est corrigé."))

    def test_private_addresses_do_not_leave(self):
        for text, want in (("écris à jean.dupont@exemple.com", "écris à [masqué]"),
                           ("IP 100.64.12.7 du PC", "IP [masqué] du PC"),
                           ("sur 192.168.1.20:8795 ici", "sur [masqué] ici"),
                           ("pc.tail1234.ts.net:8445 ok", "[masqué] ok"),
                           ("voir C:/Users/bob/Documents/x.md", "voir [masqué]"),
                           ("voir C:\\Users\\bob\\notes.txt", "voir [masqué]"),
                           ("voir /home/bob/.ssh/id", "voir [masqué]"),
                           ("https://PC-BOB.TAIL1234.TS.NET:443/v1", "https://[masqué]/v1"),
                           ("voir c:\\users\\bob\\x", "voir [masqué]"),
                           ("voir C:/USERS/bob/projet", "voir [masqué]"),
                           ("voir ~/Documents/x", "voir [masqué]"),
                           ("voir %USERPROFILE%\\Documents ok", "voir [masqué] ok"),
                           ("voir %userprofile%/x", "voir [masqué]"),
                           ("voir \\\\PC-BOB\\partage\\x.txt", "voir [masqué]"),
                           ("IP fd7a:115c:a1e0::1234:abcd ici", "IP [masqué] ici"),
                           ("lien fe80::1c2b:3d4e%eth0 ici", "lien [masqué] ici"),
                           ("IP 2001:0db8:0000:0000:0000:ff00:0042:8329 ici", "IP [masqué] ici"),
                           ("sur [fd7a:115c:a1e0::5]:8445", "sur [[masqué]]:8445"),
                           ("ssh bob@PC-BOB ici", "ssh [masqué] ici"),
                           ("voir C:%5CUsers%5Cbob%5Cx", "voir [masqué]"),
                           ("voir C:/Documents and Settings/bob/x", "voir [masqué]")):
            self.assertEqual(brain.hide(text), want)
        # an address in an agent's paragraph does not reach the phone as the context
        why = brain.context("Le site est prêt, écris à jean.dupont@exemple.com si besoin.\n\n"
                            "ÉTAT : QUESTION : On publie ?", "On publie ?")
        self.assertNotIn("@", why or "")

    def test_words_that_only_look_like_keys(self):
        for text in ("lancer le re-déploiement", "le re-référencement du site", "version 2.0 du site",
                     "Remis le 2026-12-18 14:30", "environ ~20 minutes", "à 50 % fait",
                     "voir https://exemple.com/a/b", "à 14:30:45 pile", "le ratio 3:2",
                     "std::vector", "ébauche:: fin"):
            self.assertEqual(brain.hide(text), text)
        self.assertEqual(brain.hide("clé re_AbCdEf123456789 fin"), "clé [masqué] fin")

    def test_what_looks_like_a_secret(self):
        for secret in ("ghp_abcdefghijklmnop1234", "sk-ant-api03-abcdefghijk", "AKIAABCDEFGHIJKLMNOP",
                       "aB3dE5gH7jK9mN1pQ3rS", "0123456789abcdef" * 2, "4111 1111 1111 1111"):
            self.assertEqual(brain.hide("Avec %s, ça va ?" % secret), "Avec [masqué], ça va ?")
        for text, want in (("mot de passe : soleil!", "mot de passe : [masqué]"),
                           ("le code est 4512 ici", "le code est [masqué] ici"),
                           ("https://moi:p4ss@x.exemple/a", "https://[masqué]@x.exemple/a")):
            self.assertEqual(brain.hide(text), want)
        for text in ("Le code postal change ?", "site #214 et marketing #40", "ma clé est prête",
                     "Remis le 2026-12-18 14:30", "docs/PORTFOLIO-offre4-distributeurs.md"):
            self.assertEqual(brain.hide(text), text)

    def test_scan_reads_each_answer_once(self):
        path = os.path.join(self.dir, "s.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(entry("ÉTAT : QUESTION : vieille question oubliée ?", NOW - DAY))
            f.write(entry("ÉTAT : QUESTION : quelle couleur veux-tu ?", NOW))
        with brain.connect(self.db) as c:
            brain.scan(c, "boss", path, NAMES)
            self.assertEqual([x["text"] for x in brain.items(c, NOW)["questions"]],
                             ["quelle couleur veux-tu ?"])
        with open(path, "a", encoding="utf-8") as f:
            f.write(entry("RÉPONDU : Q1 | bleu", NOW + 5))
            f.write('{"type": "assistant", "unfinished')
        for _ in range(2):
            with brain.connect(self.db) as c:
                brain.scan(c, "boss", path, NAMES)
                self.assertEqual(len(brain.items(c, NOW)["decisions"]), 1)


class Brief(Base):
    def test_five_questions_at_most(self):
        topics = "couleur police logo photo menu prix horaire".split()
        with brain.connect(self.db) as c:
            for i, w in enumerate(topics):
                self.ask(c, "ÉTAT : QUESTION : on garde %s ?" % w, NOW + i)
            text = brain.brief(c, NOW + 10)
        self.assertEqual(sum(ln.startswith("- Q") for ln in text.split("\n")), 5)
        self.assertIn("2 autres questions", text)

    def test_hook_works_without_the_server(self):
        with brain.connect(self.db) as c:
            c.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
            brain.set_meta(c, "manager", "boss")
            self.ask(c, "ÉTAT : QUESTION : quelle couleur veux-tu ?")
        env = dict(os.environ, OFFICE_DB=self.db, OFFICE_URL="http://127.0.0.1:9",
                   OFFICE_PORT="9", OFFICE_BRAIN_CONFIG=os.path.join(self.dir, "none.json"))
        for source, shown in (("startup", True), ("resume", True), ("compact", True)):
            r = subprocess.run([sys.executable, os.path.join(ROOT, "hook.py")], input=json.dumps(
                {"session_id": "boss", "hook_event_name": "SessionStart", "source": source,
                 "cwd": self.dir}).encode(), capture_output=True, env=env, timeout=30)
            self.assertEqual("Q1 : quelle couleur" in r.stdout.decode("utf-8"), shown, source)
            self.assertEqual(r.returncode, 0)


class Backup(Base):
    def test_one_a_day_fourteen_kept(self):
        with brain.connect(self.db) as c:
            self.ask(c, "ÉTAT : QUESTION : quelle couleur veux-tu ?")
        out = os.path.join(self.dir, "copies")
        for i in range(16):
            day = (datetime.date(2030, 1, 1) + datetime.timedelta(days=i)).isoformat()
            path = brain.backup(self.db, out, today=day)
            self.assertTrue(path)
            self.assertIsNone(brain.backup(self.db, out, today=day))
        files = sorted(os.listdir(out))
        self.assertEqual((len(files), files[0]), (14, "office-2030-01-03.db"))
        with brain.connect(path) as c:
            self.assertEqual(self.open(c), [1])

    def test_missing_source_leaves_no_copy(self):
        out = os.path.join(self.dir, "copies")
        with self.assertRaises(brain.sqlite3.Error):
            brain.backup(os.path.join(self.dir, "absent.db"), out, today="2030-01-01")
        self.assertFalse([f for f in os.listdir(out) if f.endswith(".db")])

    def test_take_over_only_into_an_empty_list(self):
        new = os.path.join(self.dir, "new.db")
        with brain.connect(self.db) as c:
            self.ask(c, "ÉTAT : QUESTION : quelle couleur veux-tu ?")
        with brain.connect(new) as c:
            self.assertEqual(brain.take_over(c, self.db), 1)
            with self.assertRaises(ValueError):
                brain.take_over(c, self.db)


class Excluded(Base):
    def test_a_course_folder_adds_nothing(self):
        cfg = {"exclude_folders": ["COURS"]}
        self.assertTrue(brain.excluded("C:\\x\\cours\\maths", cfg))
        self.assertFalse(brain.excluded("C:/x/site", cfg))
        with mock.patch.object(brain, "DB_PATH", self.db), \
                mock.patch.object(brain, "config", lambda path=None: cfg):
            brain.on_hook("Stop", "s9", "C:/x/COURS", None, "ÉTAT : QUESTION : et le 3 ?")
            with brain.connect() as c:
                self.assertEqual(brain.items(c)["autres"], [])


class Quoted(Base):
    """A yes or a no that quotes the question closes it, only when the operator sent it.
    Invented data, a database and a conversation apart."""
    Q = "quelle couleur veux-tu pour le site ?"
    HUMAN = {"kind": "human"}
    BAR = {"kind": "plugin", "name": "nexa-prompt-bar", "asUser": True}

    def setUp(self):
        super().setUp()
        for name, value in (("DB_PATH", self.db), ("config", lambda path=None: {})):
            patch = mock.patch.object(brain, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def put(self, text=Q, session="s1", origin="agent", at=NOW):
        with brain.connect() as c:
            return brain.add(c, "question", text, origin, at, session)

    def path(self, session):
        return os.path.join(self.dir, session + ".jsonl")

    def write(self, session, **entry):
        entry.setdefault("timestamp", datetime.datetime.fromtimestamp(
            NOW + 60, datetime.timezone.utc).isoformat())
        with open(self.path(session), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def hook(self, event, session="s1", last=None):
        brain.on_hook(event, session, "C:/x/site", self.path(session), last)

    def send(self, text, session="s1", origin=HUMAN, event="Stop", **entry):
        self.write(session, type="user", origin=origin,
                   message={"role": "user", "content": text}, **entry)
        self.hook(event, session)

    def row(self, num):
        with brain.connect() as c:
            return dict(c.execute("SELECT * FROM brain_items WHERE num=?", (num,)).fetchone())

    def yes(self, question=Q):
        return 'Yes, to your question: "%s"' % question

    def test_exact_yes_or_no_closes(self):
        for how, form in (("Yes", 'Yes, to your question: "%s"'),
                          ("No", 'No, to your question: "%s"'),
                          ("Yes", 'Yes, to your question Q{n}: "%s".'),
                          ("Oui", "Oui, à ta question : « %s »"),
                          ("Non", "Non, à ta question : « %s »."),
                          ("Oui", "Oui, à ta question Q{n} : « %s »."),
                          ("Non", "  Non, à ta question\u00a0: «\u00a0%s\u00a0»\n")):
            num = self.put()
            text = (form % self.Q).replace("{n}", str(num))
            self.send(text)
            got = self.row(num)
            self.assertEqual((got["state"], got["closed_by"], got["answer"]),
                             ("closed", "reponse", how), text)

    def test_the_bar_a_queued_message_and_the_next_prompt_close(self):
        num = self.put()
        self.send(self.yes(), origin=self.BAR)
        self.assertEqual(self.row(num)["state"], "closed")
        num = self.put()
        self.write("s1", type="attachment", attachment={
            "type": "queued_command", "commandMode": "prompt", "origin": self.HUMAN,
            "prompt": self.yes()})
        self.hook("Stop")
        self.assertEqual(self.row(num)["state"], "closed")
        num = self.put()
        self.send([{"type": "text", "text": self.yes()}, {"type": "image"}],
                  event="UserPromptSubmit")          # a turn stopped with Esc has no Stop
        self.assertEqual(self.row(num)["state"], "closed")

    def test_only_the_operator_closes(self):
        num = self.put()
        wrapped = ("Another Claude session sent a message:\n<cross-session-message from=\"x\">"
                   "\n%s\n</cross-session-message>" % self.yes())
        notice = "<task-notification>\n<result>%s</result>\n</task-notification>" % self.yes()
        peer, task = {"kind": "peer"}, {"kind": "task-notification"}
        for text in (wrapped, self.yes()):                        # another session
            self.send(text, origin=peer, isMeta=True)
            self.send(text, origin=peer)
        for text in (notice, self.yes()):                         # a notification
            self.send(text, origin=task)
        self.write("s1", type="system", subtype="scheduled_task_fire", prompt=self.yes())
        self.send(self.yes(), origin=None, isMeta=True)           # a scheduled prompt
        self.send(self.yes(), origin=None)
        self.send(self.yes(), origin=dict(self.BAR, name="another-mod"))
        self.send(self.yes(), origin=dict(self.BAR, asUser=False))
        self.send(self.yes(), isSidechain=True)
        for origin, mode in ((peer, "prompt"), (task, "task-notification")):
            self.write("s1", type="attachment", attachment={
                "type": "queued_command", "commandMode": mode, "origin": origin,
                "prompt": self.yes()})
            self.hook("Stop")
        for text in (wrapped, notice):                  # the envelope, whatever it says
            self.send(text)
        self.assertEqual(self.row(num)["state"], "open")

    def test_the_hook_prompt_alone_closes_nothing(self):
        num = self.put()
        self.hook("UserPromptSubmit")
        self.assertEqual(self.row(num)["state"], "open")

    def test_each_message_is_read_once(self):
        num = self.put()
        self.send(self.yes())
        with brain.connect() as c:
            brain.reopen(c, num)
        self.hook("Stop")
        self.assertEqual(self.row(num)["state"], "open")

    def test_asked_again_after_the_answer_stays_open(self):
        num = self.put(at=NOW + 120)
        self.send(self.yes())
        self.assertEqual(self.row(num)["state"], "open")

    def test_asked_again_in_the_same_words_stays_open(self):
        line = "Voici.\n\nÉTAT : QUESTION : " + self.Q
        self.write("s1", type="summary")
        self.hook("Stop", last=line)
        with brain.connect() as c:
            first = brain.items(c)["autres"][0]["num"]
        later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=1)
        self.write("s1", type="user", origin=self.HUMAN, timestamp=later.isoformat(),
                   message={"role": "user", "content": self.yes()})
        time.sleep(1.1)
        self.hook("Stop", last=line)
        with brain.connect() as c:
            left = [x["num"] for x in brain.items(c)["autres"]]
        self.assertEqual(self.row(first)["state"], "closed")
        self.assertEqual(len(left), 1)
        self.assertNotEqual(left[0], first)

    def test_an_error_reading_the_answer_does_not_lose_the_question(self):
        line = "ÉTAT : QUESTION : " + self.Q
        began = time.time()
        num = self.put(at=began - 100)
        self.write("s1", type="user", origin=self.HUMAN,
                   timestamp=datetime.datetime.fromtimestamp(
                       began - 50, datetime.timezone.utc).isoformat(),
                   message={"role": "user", "content": self.yes()})
        with mock.patch.object(brain, "close_quoted", side_effect=ValueError("panne")):
            self.hook("Stop", last=line)
        with brain.connect() as c:
            self.assertIsNone(brain.get_meta(c, "brain:quoted:s1"))   # read again later
        self.assertGreater(self.row(num)["last_asked"], began - 1)     # the Stop went on
        self.hook("UserPromptSubmit")
        self.assertEqual(self.row(num)["state"], "open")   # that Yes was for the time before

    def test_what_reply_compose_writes_closes(self):
        for how, numbered in (("oui", True), ("non", False)):
            num = self.put()
            self.send(reply.compose(how, self.row(num), "", numbered))
            self.assertEqual(self.row(num)["state"], "closed")

    def test_spaces_are_read_as_add_reads_them(self):
        num = self.put("on   part\nce soir ?")
        self.send(self.yes("on part   ce soir ?"))
        self.assertEqual(self.row(num)["state"], "closed")

    def test_marks_are_ignored_on_both_sides(self):
        for stored, quoted in (("je lance build.py ce soir ?", "je lance `build.py` ce soir ?"),
                               ("je lance build.py ce soir ?",
                                "je  **lance** __build.py__ ce soir ?"),
                               ("je lance **build.py** ce soir ?", "je lance build.py ce soir ?")):
            num = self.put(stored)
            self.send(self.yes(quoted))
            self.assertEqual(self.row(num)["state"], "closed", quoted)

    def test_nearly_the_same_stays_open_without_the_marks(self):
        num = self.put("je lance build.py ce soir ?")
        for quoted in ("je lance `build.py` ce soir", "je lance `build,py` ce soir ?",
                       "je **relance** build.py ce soir ?", "je lance *build.py* ce soir ?",
                       "je lance `build .py` ce soir ?"):
            self.send(self.yes(quoted))
            self.assertEqual(self.row(num)["state"], "open", quoted)

    def test_the_line_as_the_prompt_bar_sends_it(self):
        """nexa-prompt-bar (hooks/logic.ts) quotes what follows "ÉTAT : QUESTION :", raw."""
        raw = "veux-tu que je lance `build.py` sur **la copie** __de test__ ?"
        for how, sid in (("Yes", "s1"), ("No", "s2")):
            self.write(sid, type="summary")
            self.hook("Stop", sid, "Voici le plan.\n\nÉTAT : QUESTION : " + raw)
            with brain.connect() as c:
                num = brain.items(c)["autres"][0]["num"]
            later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=5)
            self.send('%s, to your question: "%s"' % (how, raw), sid, self.BAR,
                      timestamp=later.isoformat())
            self.assertEqual((self.row(num)["state"], self.row(num)["answer"]), ("closed", how))

    def test_floor_manager_question_closes(self):
        with brain.connect() as c:
            brain.set_meta(c, "manager", "boss")
        num = self.put(session="boss", origin="orchestrateur")
        self.send(self.yes(), "boss")
        self.assertEqual(self.row(num)["state"], "closed")

    def test_anything_else_stays_open(self):
        num = self.put()
        for text in (self.yes("quelle couleur veux-tu pour le logo ?"),
                     self.yes("quelle couleur veux-tu pour le site"),
                     self.yes("Quelle couleur veux-tu pour le site ?"),
                     'Yes, to your question Q999: "%s"' % self.Q,
                     self.yes() + " but not now",
                     "Oui, à ta question : « %s ». Précision : plus tard" % self.Q,
                     'Maybe, to your question: "%s"' % self.Q,
                     "Ma réponse à ta question : « %s ». Réponse : bleu" % self.Q,
                     "> Oui, à ta question : « %s »" % self.Q,
                     self.Q, "oui", ""):
            self.send(text)
            self.assertEqual(self.row(num)["state"], "open", text)

    def test_long_blank_text_is_read_fast(self):
        self.put()
        for start in ("Oui, à ta question : « ", 'Yes, to your question: "'):
            for blank in (" ", "\n", "» ", '" '):
                text = start + blank * 60000 + "x"
                began = time.monotonic()
                with brain.connect() as c:
                    self.assertIsNone(brain.close_quoted(c, text, "s1", NOW + 60))
                self.assertLess(time.monotonic() - began, 1, (start, blank))

    def test_another_session_is_left_alone(self):
        num = self.put()
        self.send(self.yes(), "s2")
        self.assertEqual(self.row(num)["state"], "open")

    def test_two_matches_close_nothing(self):
        first = self.put()
        second = self.put(origin="manuel")
        self.send(self.yes())
        self.assertEqual([self.row(n)["state"] for n in (first, second)], ["open", "open"])

    def test_closed_question_is_not_touched(self):
        num = self.put()
        with brain.connect() as c:
            brain.close(c, num, "clic", "plus tard", NOW)
        self.send(self.yes())
        got = self.row(num)
        self.assertEqual((got["closed_by"], got["answer"], got["closed"]),
                         ("clic", "plus tard", NOW))

    def test_a_database_error_does_not_stop_the_message(self):
        with open(self.db, "wb") as f:
            f.write(b"not a database " * 100)
        data = {"session_id": "s1", "hook_event_name": "UserPromptSubmit", "prompt": self.yes()}
        env = dict(os.environ, OFFICE_DB=self.db, OFFICE_PORT="1")
        got = subprocess.run([sys.executable, os.path.join(ROOT, "hook.py")], env=env,
                             input=json.dumps(data).encode("utf-8"), capture_output=True,
                             timeout=30)
        self.assertEqual((got.returncode, got.stdout, got.stderr), (0, b"", b""))


if __name__ == "__main__":
    unittest.main()


class Relays(Base):
    """A question of the floor manager that only sends the operator to another agent's
    window. Invented names, a database apart."""
    NAMES = {"chef jardin", "chef cuisine"}

    def setUp(self):
        super().setUp()
        for name, value in (("DB_PATH", self.db), ("config", lambda path=None: {})):
            patch = mock.patch.object(brain, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        with brain.connect() as c:
            c.execute("CREATE TABLE spawns (session_id TEXT, name TEXT)")
            c.executemany("INSERT INTO spawns VALUES (?, ?)",
                          [("s1", "Chef Jardin"), ("s2", "Chef Cuisine")])

    def test_what_sends_to_another_window(self):
        for text in ("réponds au Chef Jardin dans sa fenêtre pour les boutons",
                     "tape « go » dans la fenêtre Chef Jardin pour la mise en ligne (PR 3)",
                     "écris **go** dans la fenêtre du chef jardin",
                     "puis réponds à la Chef Jardin dans sa fenêtre"):
            self.assertEqual(brain.relay_target(text, self.NAMES), "chef jardin", text)
        for text in ("quelle couleur veux-tu pour le site ?",
                     "je tape « go » dans la fenêtre Chef Jardin ?",
                     "est-ce que je réponds au Chef Jardin que oui ?",
                     "réponds au Chef Piscine dans sa fenêtre",
                     "peux-tu fermer l'ancienne fenêtre de l'orchestrateur ?",
                     "Réponds à Chef Jardin : il attend ton choix",
                     "Tu réponds au Chef Jardin oui ou non ?",
                     "Réponds au Chef Jardin : on lance A ou B ? Je transmets.",
                     "Le build tourne dans la fenêtre du Chef Cuisine : je merge la PR #4 ?",
                     "Valides-tu le déploiement ? Il tourne dans la fenêtre du Chef Cuisine.",
                     "J'ouvre la PR dans la fenêtre du Chef Cuisine, ok ?",
                     "tape « go » dans la fenêtre Chef Jardin pour que je lance la suite",
                     "réponds au Chef Jardin dans sa fenêtre, puis dis-moi s'il faut A ou B ?",
                     "Écris ton prix dans la fenêtre du Chef Jardin, puis reviens me dire le"
                     " montant.",
                     "Clique Oui dans la fenêtre du Chef Cuisine seulement si le devis est"
                     " sous 500 $, sinon dis-le-moi.",
                     "tape « go » dans la fenêtre Chef Jardin et m'envoie le lien"):
            self.assertIsNone(brain.relay_target(text, self.NAMES), text)

    def stop(self, session, text, at):
        with mock.patch.object(brain.time, "time", lambda: at):
            brain.on_hook("Stop", session, "C:/x/site", None, text)

    def test_hidden_then_closed_with_the_question_of_that_agent(self):
        self.stop("s1", "ÉTAT : QUESTION : je garde les boutons ronds ?", NOW)
        with brain.connect() as c:
            self.ask(c, "ÉTAT : QUESTION : réponds au Chef Jardin dans sa fenêtre pour les"
                        " boutons", NOW + 60)
            self.ask(c, "ÉTAT : QUESTION : quelle couleur veux-tu ?", NOW + 70)
            got = brain.items(c, NOW + 80)
            self.assertEqual([x["num"] for x in got["questions"]], [3])
            self.assertEqual([x["num"] for x in got["autres"]], [1])
            self.assertNotIn("Q2", brain.brief(c, NOW + 80))
            self.assertEqual(brain.settle_relays(c), [])
            brain.close(c, 1, "reponse", "Oui", NOW + 90)
            self.assertEqual(brain.settle_relays(c), [2])
            row = c.execute("SELECT * FROM brain_items WHERE num=2").fetchone()
            self.assertEqual((row["state"], row["closed_by"], row["closed"]),
                             ("closed", "relais", NOW + 90))
            self.assertEqual([x["num"] for x in brain.items(c, NOW + 99)["decisions"]], [1])

    def test_closed_when_that_agent_next_ends_a_turn(self):
        self.stop("s1", "C'est fait.\n\nÉTAT : FINI : les boutons sont ronds.", NOW)
        with brain.connect() as c:
            self.ask(c, "ÉTAT : QUESTION : tape « go » dans la fenêtre Chef Jardin pour la"
                        " mise en ligne", NOW + 60)
            self.assertEqual(brain.settle_relays(c), [])     # its turn ended before
        self.stop("s2", "ÉTAT : FINI : le menu est prêt.", NOW + 90)     # another agent
        with brain.connect() as c:
            self.assertEqual(c.execute("SELECT state FROM brain_items WHERE num=1")
                             .fetchone()[0], "open")
            self.assertEqual(brain.items(c, NOW + 95)["questions"], [])
        self.stop("s1", "En ligne.\n\nÉTAT : FINI : le site est en ligne.", NOW + 120)
        with brain.connect() as c:
            row = c.execute("SELECT * FROM brain_items WHERE num=1").fetchone()
            self.assertEqual((row["state"], row["closed_by"]), ("closed", "relais"))

    def test_an_answer_before_the_relay_closes_nothing(self):
        self.stop("s1", "ÉTAT : QUESTION : je garde les boutons ronds ?", NOW)
        with brain.connect() as c:
            brain.close(c, 1, "reponse", "Oui", NOW + 30)
            self.ask(c, "ÉTAT : QUESTION : réponds au Chef Jardin dans sa fenêtre", NOW + 60)
            self.assertEqual(brain.settle_relays(c), [])
            self.assertEqual(brain.items(c, NOW + 70)["questions"], [])

    def test_a_question_for_the_operator_stays(self):
        self.stop("s1", "ÉTAT : FINI : les boutons sont ronds.", NOW - 10)
        with brain.connect() as c:
            self.ask(c, "ÉTAT : QUESTION : je tape « go » dans la fenêtre Chef Jardin ?")
            self.assertEqual(self.open(c), [1])

    def test_shown_again_after_a_day_without_news(self):
        self.stop("s1", "ÉTAT : FINI : les boutons sont ronds.", NOW - 10)
        with brain.connect() as c:
            self.ask(c, "ÉTAT : QUESTION : réponds au Chef Jardin dans sa fenêtre")
            self.assertEqual(self.open(c, NOW + 60), [])
            self.assertEqual(self.open(c, NOW + brain.RELAY_SECS + 60), [1])

    def test_reopened_by_hand_stays_in_sight(self):
        self.stop("s1", "ÉTAT : FINI : les boutons sont ronds.", NOW - 10)
        with brain.connect() as c:
            self.ask(c, "ÉTAT : QUESTION : réponds au Chef Jardin dans sa fenêtre")
        self.stop("s1", "ÉTAT : FINI : les boutons sont carrés.", NOW + 60)
        with brain.connect() as c:
            self.assertEqual(c.execute("SELECT closed_by FROM brain_items WHERE num=1")
                             .fetchone()[0], "relais")
            self.assertTrue(brain.reopen(c, 1))
            self.assertEqual(brain.settle_relays(c), [])
            self.assertEqual(self.open(c, NOW + 90), [1])


class Replaced(Base):
    """An agent waits for one thing at a time: once the operator wrote in its window, its
    next ÉTAT line replaces the question before. Never answered, a question stays open.
    Invented names, a database apart."""

    def setUp(self):
        super().setUp()
        for name, value in (("DB_PATH", self.db), ("config", lambda path=None: {})):
            patch = mock.patch.object(brain, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        with brain.connect() as c:
            c.execute("CREATE TABLE spawns (session_id TEXT, name TEXT)")
            c.executemany("INSERT INTO spawns VALUES (?, ?)",
                          [("s1", "Chef Jardin"), ("s2", "Chef Cuisine")])

    def stop(self, session, text, at, typed=0):
        """One end of turn; `typed`: when the operator last wrote in that window."""
        with mock.patch.object(brain.time, "time", lambda: at), \
                mock.patch.object(brain.transcripts, "typed_at", lambda path: typed), \
                mock.patch.object(brain.os.path, "isfile", lambda path: True), \
                mock.patch.object(brain, "read_typed", lambda *a: None):
            brain.on_hook("Stop", session, "C:/x/site", "t.jsonl", text)

    def state(self, num):
        with brain.connect() as c:
            r = c.execute("SELECT state, closed_by, answer FROM brain_items WHERE num=?",
                          (num,)).fetchone()
            return tuple(r)

    def others(self, now=NOW + 999):
        with brain.connect() as c:
            return [x["num"] for x in brain.items(c, now)["autres"]]

    def test_two_questions_without_an_answer_stay_open(self):
        self.stop("s1", "ÉTAT : QUESTION : j'efface les cinq vidéos ?", NOW)
        self.stop("s1", "ÉTAT : QUESTION : je mets le site en ligne ?", NOW + 60)
        self.stop("s1", "ÉTAT : FINI : le reste est prêt.", NOW + 90)
        self.assertEqual(self.others(), [2, 1])

    def test_answered_freely_then_a_new_question_closes_the_first(self):
        self.stop("s1", "ÉTAT : QUESTION : je garde les boutons ronds ?", NOW)
        self.stop("s1", "ÉTAT : QUESTION : je mets le menu en haut ?", NOW + 60, typed=NOW + 30)
        self.assertEqual(self.others(), [2])
        self.assertEqual(self.state(1)[:2], ("closed", "remplacee"))
        self.assertIn("Q2", self.state(1)[2])

    def test_an_answer_to_the_first_does_not_close_the_second(self):
        self.stop("s1", "ÉTAT : QUESTION : j'efface les cinq vidéos ?", NOW)
        self.stop("s1", "ÉTAT : QUESTION : je mets le site en ligne ?", NOW + 60)
        with brain.connect() as c:
            brain.close(c, 1, "reponse", "Oui", NOW + 100)
        self.stop("s1", "ÉTAT : FINI : les cinq vidéos sont effacées.", NOW + 120,
                  typed=NOW + 100)
        self.assertEqual(self.others(), [2])
        self.stop("s1", "ÉTAT : QUESTION : et le pied de page ?", NOW + 180, typed=NOW + 100)
        self.assertEqual(self.others(), [3, 2])

    def test_a_reply_before_the_question_does_not_count(self):
        self.stop("s1", "ÉTAT : QUESTION : je garde les boutons ronds ?", NOW, typed=NOW - 30)
        self.stop("s1", "ÉTAT : QUESTION : je mets le menu en haut ?", NOW + 60, typed=NOW - 30)
        self.assertEqual(self.others(), [2, 1])

    def test_fini_closes_only_after_the_operator_wrote(self):
        self.stop("s1", "ÉTAT : QUESTION : je garde les boutons ronds ?", NOW)
        self.stop("s1", "ÉTAT : FINI : autre chose.", NOW + 60)
        self.assertEqual(self.others(), [1])          # woken by someone else: still asked
        self.stop("s1", "C'est fait.\n\nÉTAT : FINI : les boutons sont ronds.", NOW + 120,
                  typed=NOW + 90)
        self.assertEqual(self.others(), [])
        self.assertEqual(self.state(1)[:2], ("closed", "remplacee"))
        self.assertIn("les boutons sont ronds", self.state(1)[2])

    def test_pause_never_closes(self):
        self.stop("s1", "ÉTAT : QUESTION : je supprime les 40 anciens produits ?", NOW)
        self.stop("s1", "ÉTAT : PAUSE : attend ta réponse sur la suppression", NOW + 60,
                  typed=NOW + 30)
        self.stop("s1", "ÉTAT : PAUSE : attend le Chef Cuisine", NOW + 90, typed=NOW + 30)
        self.assertEqual(self.others(), [1])

    def test_the_same_question_again_stays_open(self):
        for i in range(3):
            self.stop("s1", "ÉTAT : QUESTION : je garde les boutons ronds ?", NOW + 60 * i,
                      typed=NOW + 60 * i - 10)
        self.assertEqual(self.others(), [1])

    def test_no_etat_line_closes_nothing(self):
        self.stop("s1", "ÉTAT : QUESTION : je garde les boutons ronds ?", NOW)
        self.stop("s1", "Je regarde encore le fichier.", NOW + 60, typed=NOW + 30)
        self.assertEqual(self.others(), [1])

    def test_another_agent_and_the_floor_manager_are_left_alone(self):
        self.stop("s1", "ÉTAT : QUESTION : je garde les boutons ronds ?", NOW)
        with brain.connect() as c:
            self.ask(c, "ÉTAT : QUESTION : quelle couleur veux-tu ?", NOW + 30)
        self.stop("s2", "ÉTAT : FINI : le menu est prêt.", NOW + 60, typed=NOW + 50)
        self.stop("s2", "ÉTAT : QUESTION : je sers le dessert ?", NOW + 90, typed=NOW + 50)
        self.assertEqual(self.others(), [3, 1])
        with brain.connect() as c:
            self.assertEqual(self.open(c, NOW + 99), [2])

    def test_older_questions_are_left_for_the_operator(self):
        with brain.connect() as c:      # noted before this rule: no last line known
            brain.agent_question(c, "je garde les boutons ronds ?", "", "s1", "Chef Jardin",
                                 "C:/x/site", NAMES, at=NOW)
        self.stop("s1", "ÉTAT : QUESTION : je mets le menu en haut ?", NOW + 60, typed=NOW + 30)
        self.stop("s1", "ÉTAT : QUESTION : et le pied de page ?", NOW + 120, typed=NOW + 90)
        self.assertEqual(self.others(), [3, 1])
        self.assertEqual(self.state(2)[:2], ("closed", "remplacee"))

    def test_reopened_by_hand_stays_open(self):
        self.stop("s1", "ÉTAT : QUESTION : je garde les boutons ronds ?", NOW)
        self.stop("s1", "ÉTAT : QUESTION : je mets le menu en haut ?", NOW + 60, typed=NOW + 30)
        with brain.connect() as c:
            self.assertTrue(brain.reopen(c, 1))
        self.stop("s1", "ÉTAT : QUESTION : et le pied de page ?", NOW + 120, typed=NOW + 90)
        self.assertEqual(self.others(), [3, 1])
        self.assertEqual(self.state(2)[:2], ("closed", "remplacee"))

    def test_reopened_after_a_click_stays_open(self):
        self.stop("s1", "ÉTAT : QUESTION : je garde les boutons ronds ?", NOW)
        with brain.connect() as c:
            brain.close(c, 1, "clic", None, NOW + 30)
            self.assertTrue(brain.reopen(c, 1))
        self.stop("s1", "ÉTAT : QUESTION : je mets le menu en haut ?", NOW + 60, typed=NOW + 40)
        self.assertEqual(self.others(), [2, 1])

    def test_replaced_waits_in_a_verifier_not_in_decisions(self):
        self.stop("s1", "ÉTAT : QUESTION : je garde les boutons ronds ?", NOW)
        self.stop("s1", "ÉTAT : QUESTION : et le menu ?", NOW + 60, typed=NOW + 30)
        with brain.connect() as c:
            got = brain.items(c, NOW + 99)
            self.assertEqual(got["decisions"], [])
            self.assertEqual([x["num"] for x in got["a_verifier"]], [1])
            self.assertEqual(brain.items(c, NOW + brain.VERIFY_SECS + 120)["a_verifier"], [])
            self.assertTrue(brain.reopen(c, 1))
            self.assertEqual(brain.items(c, NOW + 99)["a_verifier"], [])


class Before(Base):
    """The lines of a message just before its ÉTAT line. Invented messages, a database apart."""
    FIVE = ("Il reste cinq points :\n\n1. **Relancer** les courriels\n2. Finir le devis\n"
            "3. Revoir le logo\n4. Envoyer la facture\n5. Ranger le dossier\n\n"
            "Je te conseille le 1 et le 4.\n\n"
            "ÉTAT : QUESTION : lequel de ces 5 points tu veux faire maintenant ?")

    def test_a_normal_reply_keeps_its_last_lines(self):
        self.assertEqual(brain.lines_before(self.FIVE, "Je te conseille le 1 et le 4."), [
            "Il reste cinq points :", "1. Relancer les courriels", "2. Finir le devis",
            "3. Revoir le logo", "4. Envoyer la facture", "5. Ranger le dossier",
            "Je te conseille le 1 et le 4."])

    def test_no_etat_line_no_lines(self):
        self.assertIsNone(brain.lines_before("Il reste cinq points.\n1. Relancer"))
        self.assertIsNone(brain.lines_before(None))
        self.assertIsNone(brain.lines_before("ÉTAT : QUESTION : on y va ?"))

    def test_a_long_reply_keeps_the_last_eight(self):
        text = "\n".join("- point %d" % i for i in range(1, 15)) + "\n\nÉTAT : QUESTION : lequel ?"
        got = brain.lines_before(text)
        self.assertEqual(len(got), brain.BEFORE_LINES)
        self.assertEqual((got[0], got[-1]), ("• point 7", "• point 14"))
        huge = "\n".join("x" * 1000 for _ in range(3)) + "\nÉTAT : QUESTION : et alors ?"
        got = brain.lines_before(huge)
        self.assertTrue(all(len(ln) <= brain.BEFORE_LINE for ln in got))
        self.assertLessEqual(sum(map(len, got)), brain.BEFORE_MAX)

    def test_only_the_context_already_kept_adds_nothing(self):
        self.assertIsNone(brain.lines_before("La page est prête.\n\nÉTAT : QUESTION : je publie ?",
                                             "La page est prête."))

    def test_code_quotes_secrets_and_paths_do_not_leave(self):
        key = "ghp_" + "a1B2" * 6
        text = ("Voici :\n```\nrm -rf build\n```\n> une citation\n| a | b |\n|---|---|\n"
                "| un | deux |\nLa clé %s est dans D:\\coffre\\cle.txt et /srv/app/.env\n"
                "Le lien https://github.com/exemple/site/pull/3 reste.\n"
                "RÉPONDU : Q4 | oui\n\nÉTAT : QUESTION : je continue ?" % key)
        got = brain.lines_before(text)
        self.assertEqual(got[:3], ["Voici :", "a · b", "un · deux"])
        whole = " ".join(got)
        for gone in (key, "rm -rf", "citation", "coffre", "/srv/app", "RÉPONDU"):
            self.assertNotIn(gone, whole)
        self.assertIn("https://github.com/exemple/site/pull/3", whole)

    def test_a_line_with_half_a_secret_or_path_goes_whole(self):
        key = "/".join(("Xq7", "Lm9+Rt2Pz8", "Kw3Nv5Bc1Yd6Hf0Jg4Ss2Ee9U"))   # made up, built here
        text = ("Voici :\nLe fichier est dans C:\\Users\\x\\Mon Dossier\\cle.txt\n"
                "Ou « C:/Program Files/App/reglage.ini »\nLa clé %s marche\n"
                "Lance `curl -H 'Authorization: Bearer abcdefghijklmnop'` puis regarde\n"
                "On passe le jeton abcdefghij au serveur\n"
                "    make deploy\n    - un point\n"
                "1. Relancer les devis\n\nÉTAT : QUESTION : lequel ?" % key)
        got = brain.lines_before(text)
        whole = " ".join(got)
        for gone in ("Dossier", "Files", "Rt2Pz8", "Bearer", "abcdefghij", "make deploy", "jeton"):
            self.assertNotIn(gone, whole)
        self.assertEqual(got, ["Voici :", "Lance … puis regarde", "• un point", "1. Relancer les devis"])

    def test_stored_with_the_question_and_read_by_the_list(self):
        with brain.connect(self.db) as c:
            self.ask(c, self.FIVE)
            brain.agent_question(c, "je publie ?", "Prêt :\n- page A\n- page B\n\n"
                                 "ÉTAT : QUESTION : je publie ?", "s1", "Essai", None, NAMES)
            got = {x["num"]: x["before"] for x in brain.items(c, NOW + 10)["questions"]
                   + brain.items(c, NOW + 10)["autres"]}
        self.assertEqual(len(got[1]), 7)
        self.assertEqual(got[2], ["Prêt :", "• page A", "• page B"])

    def test_missing_transcript(self):
        with mock.patch.object(brain, "DB_PATH", self.db), \
                mock.patch.object(brain, "config", lambda path=None: {}):
            brain.on_hook("Stop", "s1", "C:/x/site", os.path.join(self.dir, "absent.jsonl"))
            brain.on_hook("Stop", "s2", "C:/x/site", None,
                          "- page A\n- page B\n\nÉTAT : QUESTION : je publie ?")
            with brain.connect() as c:
                got = brain.items(c)["autres"]
        self.assertEqual([x["before"] for x in got], [["• page A", "• page B"]])

    def test_an_older_database_gets_the_column(self):
        import sqlite3
        old = sqlite3.connect(self.db)
        old.execute("CREATE TABLE brain_items (num INTEGER PRIMARY KEY AUTOINCREMENT,"
                    " kind TEXT NOT NULL, origin TEXT NOT NULL, text TEXT NOT NULL, detail TEXT,"
                    " session_id TEXT, agent TEXT, cwd TEXT, dept TEXT,"
                    " refs TEXT NOT NULL DEFAULT '[]', asked INTEGER NOT NULL DEFAULT 1,"
                    " created REAL NOT NULL, last_asked REAL NOT NULL, due TEXT,"
                    " state TEXT NOT NULL DEFAULT 'open', remind TEXT, closed REAL,"
                    " closed_by TEXT, answer TEXT)")
        old.execute("INSERT INTO brain_items (kind, origin, text, created, last_asked)"
                    " VALUES ('question', 'manuel', 'et le logo ?', 1, 1)")
        old.commit()
        old.close()
        with brain.connect(self.db) as c:
            self.assertEqual([x["before"] for x in brain.items(c)["autres"]], [[]])
            self.ask(c, self.FIVE)
            self.assertEqual(len(brain.items(c, NOW + 1)["questions"][0]["before"]), 7)

