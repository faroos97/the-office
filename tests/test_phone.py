"""The phone's own small API, over real HTTP on this PC. No session is ever typed into:
the console is replaced, as in test_reply.py."""
import http.client
import json
import os
import re
import threading
import unittest
import uuid
from unittest import mock

import test_reply
from test_widget import ROOT
import brain  # noqa: E402
import phone  # noqa: E402
import widget  # noqa: E402

HOST = "pc.exemple.ts.net"


class Phone(test_reply.Answer):
    """One paired phone in front of the cards of test_reply.Answer."""

    def setUp(self):
        super().setUp()
        self.file = os.path.join(self.dir, "phone.json")
        self.s.cfg["phone"] = {"host": HOST + ":8445", "port": 0}
        self.woken = threading.Event()
        self.p = self.open(self.s)
        self.s.refresh()
        self.read, self.key = self.pair()

    def open(self, store):
        p = phone.Phone(store, self.woken.set, self.file)
        p.port = 0                                       # any free port
        self.assertTrue(p.start())
        self.addCleanup(p.stop)
        return p

    def pair(self, p=None):
        p = p or self.p
        code, got = self.call("POST", "/v1/pair", {"code": p.new_code()["code"], "name": "S"},
                              p=p)
        self.assertEqual(code, 200, got)
        return got["read"], got["answer"]

    def call(self, method, path, body=None, token=None, p=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", (p or self.p).port, timeout=5)
        self.addCleanup(c.close)
        head = {"Host": HOST + ":8445", "Content-Type": "application/json"}
        if token:
            head["Authorization"] = "Bearer " + token
        head.update({k.replace("_", "-"): v for k, v in headers.items()})
        c.request(method, path, None if body is None else body if isinstance(body, bytes)
                  else json.dumps(body).encode(), head)
        r = c.getresponse()
        return r.status, json.loads(r.read().decode("utf-8"))

    def cards(self):
        code, got = self.call("GET", "/v1/state", token=self.read)
        self.assertEqual(code, 200, got)
        return got

    def card(self, num=None):
        return self.call("GET", "/v1/card/%d" % (num or self.q), token=self.read)[1]

    def send(self, how="oui", text="", num=None, token=None, **kw):
        num = num or self.q
        d = dict({"id": str(uuid.uuid4()), "num": num, "how": how, "text": text,
                  "seal": self.card(num).get("seal")}, **kw)
        return self.call("POST", "/v1/answer", d, token or self.key)


# The tests of test_reply.Answer belong to their own file.
for _name in dir(test_reply.Answer):
    if _name.startswith("test_"):
        setattr(Phone, _name, None)


class Door(Phone):
    """Who gets in."""

    def test_no_token(self):
        for method, path in (("GET", "/v1/state"), ("GET", "/v1/card/1"),
                             ("POST", "/v1/answer")):
            for token in (None, "x", self.read[:-1]):
                self.assertEqual(self.call(method, path, {} if method == "POST" else None,
                                           token)[0], 401)
        self.assertEqual(self.s.sends, {})

    def test_the_reading_token_cannot_answer(self):
        self.assertEqual(self.send(token=self.read)[0], 401)
        self.assertEqual(self.call("GET", "/v1/state", token=self.key)[0], 401)
        self.assertEqual(self.s.sends, {})

    def test_removed(self):
        self.p.remove()
        self.assertFalse(os.path.exists(self.file))
        self.assertEqual(self.call("GET", "/v1/state", token=self.read)[0], 401)
        self.assertEqual(self.send(seal="x")[0], 401)
        self.assertEqual(self.s.sends, {})

    def test_another_phone_replaces_it(self):
        old = self.read, self.key
        self.read, self.key = self.pair()
        self.assertEqual(self.call("GET", "/v1/state", token=old[0])[0], 401)
        self.assertEqual(self.send(token=old[1])[0], 401)
        self.assertEqual(self.send()[0], 200)

    def test_still_paired_after_a_restart_and_no_token_on_disk(self):
        again = self.open(self.s)
        self.assertEqual(self.call("GET", "/v1/state", token=self.read, p=again)[0], 200)
        with open(self.file, encoding="utf-8") as f:
            kept = f.read()
        self.assertNotIn(self.read, kept)
        self.assertNotIn(self.key, kept)

    def test_code(self):
        def tries(code):
            return self.call("POST", "/v1/pair", {"code": code, "name": "x"})[0]
        self.assertEqual(tries(""), 403)                 # no code asked for in the window
        code = self.p.new_code()["code"]
        self.assertEqual(tries(code[:4].lower() + " " + code[4:]), 200)
        self.assertEqual(tries(code), 403)               # only once
        code = self.p.new_code()["code"]
        for _ in range(phone.CODE_TRIES):
            self.assertEqual(tries("AAAAAAAA"), 403)
        self.assertEqual(tries(code), 403)               # too many wrong ones
        code = self.p.new_code()["code"]
        with mock.patch.object(phone.time, "time", return_value=phone.time.time() + 601):
            self.assertIsNone(self.p.pair(code, "x"))

    def test_only_by_its_name_and_never_from_a_page_or_from_funnel(self):
        def state(**h):
            return self.call("GET", "/v1/state", token=self.read, **h)[0]
        self.assertEqual(state(), 200)
        for host in ("127.0.0.1", "localhost:8795", "evil.example", ""):
            self.assertEqual(state(Host=host), 421)
        self.assertEqual(state(Origin="https://" + HOST), 403)
        self.assertEqual(state(Sec_Fetch_Site="cross-site"), 403)
        self.assertEqual(state(Tailscale_Funnel_Request="?1"), 403)

    def test_odd_requests(self):
        t = self.key
        self.assertEqual(self.call("POST", "/v1/answer", b"x" * 9000, t)[0], 413)
        self.assertEqual(self.call("POST", "/v1/answer", b"[]", t)[0], 400)
        self.assertEqual(self.call("POST", "/v1/answer", b"\xff", t)[0], 400)
        self.assertEqual(self.call("POST", "/v1/answer", {}, t, Content_Type="text/plain")[0],
                         415)
        for wrong in ({"num": True}, {"num": "1"}, {"how": None}, {"text": 3}, {"id": "x"},
                      {"how": "fusionner"}):
            self.assertIn(self.send(**wrong)[0] if "num" not in wrong else self.call(
                "POST", "/v1/answer", dict({"id": "a" * 20, "how": "oui"}, **wrong), t)[0],
                (400, 409), wrong)
        self.assertEqual(self.s.sends, {})

    def test_nothing_else_is_served(self):
        for path in ("/", "/api/agents", "/v1/merge", "/v1/card/1/x", "/v1/state?x=1",
                     "/v1/card/../state", "/v1/spawn"):
            self.assertEqual(self.call("GET", path, token=self.read)[0], 404, path)
            self.assertEqual(self.call("POST", path, {}, self.key)[0], 404, path)
        with open(os.path.join(ROOT, "phone.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertNotRegex(src, r"\.merge\(|start_boss|subprocess|import office|\.cancel\(")
        self.assertEqual(self.p.server.server_address[0], "127.0.0.1")

    def test_off_unless_set_up(self):
        for cfg in (None, {}, {"host": ""}, {"host": "pc"}, "x"):
            self.s.cfg["phone"] = cfg
            p = phone.Phone(self.s, path=self.file)
            self.assertFalse(p.start())
            self.assertIsNone(p.server)


class Reading(Phone):
    def test_cards(self):
        got = self.cards()
        self.assertEqual([x["num"] for x in got["questions"]], [self.q])
        self.assertEqual([x["num"] for x in got["blocages"]], [self.b])
        x = got["questions"][0]
        self.assertEqual((x["text"], x["who"], x["yes_no"]), (self.QUESTION, "Essai", True))
        for private in ("session_id", "cwd", "said", "draft"):
            self.assertNotIn(private, x)
        self.assertNotIn("agents", got)
        self.assertNotIn(self.dir, json.dumps(got))

    def test_one_card_with_the_answer_it_ends(self):
        self.assertIn("Voilà.", self.card()["said"])
        self.assertEqual(self.call("GET", "/v1/card/999", token=self.read)[0], 404)

    def test_pull_requests_have_a_link_and_nothing_to_merge(self):
        self.s.read_prs()
        self.s.refresh()
        p = self.cards()["prs"][0]
        self.assertEqual((p["url"], p["ci"]), ("https://github.com/exemple/site/pull/7", "ok"))
        self.assertNotIn("sha", p)

    def test_age_is_the_age_of_the_data(self):
        at = self.cards()["at"]
        with mock.patch.object(phone.time, "time", return_value=at + 900):
            got = self.p.state()
        self.assertEqual((got["at"], got["now"]), (at, at + 900))


class Context(Phone):
    """What the phone shows of a question, and which questions it shows."""

    def ask(self, question, sid="agent"):
        with brain.connect() as c:
            return brain.add(c, "question", question, "agent", session_id=sid, agent="Essai")

    def test_the_context_comes_with_the_question_and_changes_its_seal(self):
        seal = self.card()["seal"]
        self.says("agent", "La page est prête.\n\nÉTAT : QUESTION : " + self.QUESTION)
        with brain.connect() as c:
            brain.agent_question(c, self.QUESTION, "La page est prête.\n\nÉTAT : QUESTION : "
                                 + self.QUESTION, "agent", "Essai", None, {})
        self.s.refresh()
        x = self.cards()["questions"][0]
        self.assertEqual((x["num"], x["detail"]), (self.q, "La page est prête."))
        self.assertNotEqual(x["seal"], seal)

    def test_the_lines_before_the_question_come_with_it(self):
        self.assertEqual(self.cards()["questions"][0]["before"], [])
        with brain.connect() as c:
            c.execute("UPDATE brain_items SET before=? WHERE num=?",
                      (json.dumps(["1. Relancer", "2. Finir le devis"]), self.q))
        self.s.refresh()
        for x in (self.cards()["questions"][0], self.card()):
            self.assertEqual(x["before"], ["1. Relancer", "2. Finir le devis"])
            self.assertTrue(x["asked"])

    def test_nothing_that_looks_like_a_secret_leaves(self):
        key = "ghp_" + "a1B2" * 6
        with brain.connect() as c:
            c.execute("UPDATE brain_items SET text=?, detail=? WHERE num=?",
                      ("J'utilise %s ?" % key, "Le mot de passe est Abc123!", self.q))
        self.says("agent", "Voilà %s.\nÉTAT : QUESTION : J'utilise %s ?" % (key, key))
        self.s.refresh()
        for got in (self.cards(), self.card()):
            self.assertNotIn(key, json.dumps(got))
            self.assertNotIn("Abc123", json.dumps(got))
        self.assertEqual(self.card()["text"], "J'utilise [masqué] ?")
        self.assertEqual(self.send()[0], 200)            # the seal is the PC's own words

    def test_no_private_address_reaches_the_phone(self):
        shown = ("https://PC-BOB.TAIL1234.TS.NET:443/v1", "c:\\users\\bob\\x", "C:/USERS/bob/projet",
                 "~/Documents/x", "%USERPROFILE%\\Documents", "\\\\PC-BOB\\partage", "bob@exemple.com",
                 "100.64.12.7", "fd7a:115c:a1e0::1234:abcd", "fe80::1c2b:3d4e", "bob@PC-BOB",
                 "C:%5CUsers%5Cbob", "C:/Documents and Settings/bob")
        with brain.connect() as c:
            c.execute("UPDATE brain_items SET text=?, detail=? WHERE num=?",
                      ("On copie dans %s ?" % shown[0], " ".join(shown[1:]), self.q))
        self.says("agent", "Voilà : %s.\nÉTAT : QUESTION : On copie dans %s ?" % (" ".join(shown), shown[0]))
        self.s.refresh()
        for got in (self.cards(), self.card()):
            told = json.dumps(got, ensure_ascii=False)
            for x in shown:
                self.assertNotIn(x, told)
            for x in ("TS.NET", "USERS", "Documents", "PC-BOB", "partage", "115c", "fe80", "%5C"):
                self.assertNotIn(x, told)
        self.assertIn("[masqué]", self.card()["text"])

    def test_the_confirmation_hides_it_too(self):
        text = "paie avec le code : 998877"
        code, got = self.send("texte", text)
        self.assertEqual(code, 428)
        self.assertNotIn("998877", got["confirm"])
        self.assertEqual(self.send("texte", text, confirm=got["confirm"])[0], 200)

    def assertShut(self, why, seal):
        got = self.card()
        self.assertEqual((got["state"], got["why"]), ("hidden", why))
        for shown in ("text", "seal", "detail", "said"):    # why, never what it asks
            self.assertNotIn(shown, got)
        code, got = self.send(seal=seal)
        self.assertEqual((code, got["text"], got["closed"]), (409, why, True))
        self.assertEqual(self.typed, [])

    def test_a_question_left_behind_is_not_shown(self):
        seal = self.card()["seal"]
        self.says("agent", "Je continue autrement.\nÉTAT : FINI : rangé")
        self.s.refresh()
        self.assertEqual(self.cards()["questions"], [])
        self.assertShut("Essai est passé à autre chose. Ta réponse n'arriverait plus.", seal)

    def test_a_question_put_off_says_so(self):
        seal = self.card()["seal"]
        with brain.connect() as c:
            brain.postpone(c, self.q, "2099-01-01")
        self.s.refresh()
        self.assertEqual((self.cards()["questions"], self.cards()["later"]), ([], 1))
        self.assertShut("Elle a été remise à plus tard sur le PC.", seal)

    def test_a_question_for_someone_at_the_pc_is_only_counted(self):
        for q in ("Tu vois le message à l'écran ?", "Je garde le texte ci-dessus ?",
                  "Tu peux fermer la fenêtre noire ?", "Laquelle des deux versions sur ton écran ?"):
            self.assertRegex(q, phone.AT_THE_PC)
        for q in ("On publie la page ce soir ?", "Le PC de test coûte 300 $, on l'achète ?",
                  "La fenêtre de livraison est de 2 heures, ça va ?", "Quel titre pour la vidéo ?"):
            self.assertNotRegex(q, phone.AT_THE_PC)
        with brain.connect() as c:
            c.execute("UPDATE brain_items SET text='Tu vois le message à l''écran ?' WHERE num=?",
                      (self.q,))
        self.says("agent", "Bon.\nÉTAT : QUESTION : Tu vois le message à l'écran ?")
        self.s.refresh()
        got = self.cards()
        self.assertEqual((got["questions"], got["on_pc"]), ([], 1))
        self.assertShut("Elle ne se règle que devant le PC.", None)

    def test_doing_something_on_the_pc_is_answered_from_the_phone(self):
        for q in ("Je lance le test sur ton PC ?", "J'installe la mise à jour sur ce PC ?",
                  "On garde le PC allumé cette nuit ?"):
            self.assertNotRegex(q, phone.AT_THE_PC)
        for q in ("Tu es devant ton PC ?", "Tu vois l'erreur affichée sur ton PC ?",
                  "Tu peux cliquer sur le bouton bleu sur ton PC ?"):
            self.assertRegex(q, phone.AT_THE_PC)

    def test_why_it_closed(self):
        for by in ("orchestrateur", "clic", "retire", "pr", "doublon", "autre"):
            with brain.connect() as c:
                brain.reopen(c, self.q)
                brain.close(c, self.q, by, at=1_900_000_000)
            self.s.refresh()
            got = self.card()
            self.assertEqual((got["state"], got["closed"]), ("closed", 1_900_000_000))
            self.assertTrue(got["why"].endswith("."), by)


class Departments(Phone):
    def board(self, *agents):
        self.s.board = {"agents": [dict({"session_id": "s%d" % i, "cwd": os.path.join(self.dir, "x"),
                                         "text": "un texte privé", "wait_secs": 60}, **a)
                                   for i, a in enumerate(agents)], "manager": "boss"}
        self.s.board_at = 9e9
        self.s.refresh()
        return self.cards()

    def test_names_and_states_only(self):
        got = self.board(
            {"title": "Infolettre de mai", "status": "travaille"},
            {"title": "Autre chose", "status": "repos", "source": "declared", "note": "en pause"},
            {"title": "Patron", "status": "decision", "source": "declared", "is_manager": True})
        self.assertTrue(got["board"])
        center, atelier, acq = got["departments"]
        self.assertEqual((center["id"], center["label"]), ("", "État-major et sans équipe"))
        self.assertEqual([(a["name"], a["state"], a["chief"]) for a in center["agents"]],
                         [("Orchestrateur", "wait", True), ("Autre chose", "pause", False)])
        self.assertEqual([(a["name"], a["state"]) for a in atelier["agents"]],
                         [("Chef à créer", "none")])
        self.assertEqual([(a["name"], a["state"], a["chief"]) for a in acq["agents"]],
                         [("Infolettre de mai", "work", False)])
        self.assertEqual({k for d in got["departments"] for a in d["agents"] for k in a},
                         {"name", "state", "chief", "since"})
        for private in ("un texte privé", self.dir, '"s0"', '"boss"'):
            self.assertNotIn(private, json.dumps(got, ensure_ascii=False))

    def test_the_lead_comes_first_open_or_not(self):
        got = self.board({"title": "Infolettre de mai", "status": "repos"},
                         {"title": "Chef infolettre", "status": "decision"})["departments"][2]
        self.assertEqual([(a["name"], a["state"], a["chief"]) for a in got["agents"]],
                         [("Chef infolettre", "wait", True), ("Infolettre de mai", "rest", False)])
        got = self.board({"title": "Infolettre de mai", "status": "repos"})["departments"][2]
        self.assertEqual([(a["name"], a["state"]) for a in got["agents"]],
                         [("Chef infolettre", "rest"), ("Infolettre de mai", "rest")])

    def test_a_folder_left_out_stays_out(self):
        self.s.cfg["exclude_folders"] = ["cours"]
        got = self.board({"title": "Devoir", "status": "travaille",
                          "cwd": os.path.join(self.dir, "cours")})
        self.assertNotIn("Devoir", json.dumps(got))

    def test_the_department_of_a_question(self):
        with brain.connect() as c:
            c.execute("UPDATE brain_items SET dept='acquisition' WHERE num=?", (self.q,))
        self.s.refresh()
        got = self.cards()
        self.assertEqual((got["questions"][0]["dept"], got["blocages"][0]["dept"]),
                         ("acquisition", ""))

    def test_the_board_is_off(self):
        self.s.board = None
        self.s.refresh()
        got = self.cards()
        self.assertFalse(got["board"])
        self.assertEqual([d["id"] for d in got["departments"]], ["", "atelier", "acquisition"])

    def test_one_word(self):
        for did, label, want in (("admin", "Administration", "Admin"), ("site", "Site maison", "Site"),
                                 ("outils", "Automatisation et outils", "Outils"),
                                 ("strategie", "Stratégie", "Stratégie"),
                                 ("rh", "Ressources humaines", "Ressources"), ("x", "", "x")):
            self.assertEqual(phone.short(did, label), want)


class Sending(Phone):
    def test_same_waiting_line_as_the_window(self):
        self.assertEqual(self.send("texte", "demain")[0], 200)
        self.assertTrue(self.woken.is_set())
        self.assertEqual(self.typed, [])
        self.assertEqual(self.card()["send"]["state"], "waiting")
        self.s.pump()
        self.s.refresh()
        self.assertEqual(self.card()["send"]["state"], "sent")
        self.s.pump()
        self.s.refresh()
        got = self.card()
        self.assertEqual((got["state"], got["answer"], got["send"]["state"]),
                         ("closed", "demain", "received"))
        self.assertEqual(len(self.typed), 1)

    def test_the_text_changed(self):
        seal = self.card()["seal"]
        for change in ("text='on part demain ?'", "detail='avec le chat'"):
            with brain.connect() as c:
                c.execute("UPDATE brain_items SET %s WHERE num=?" % change, (self.q,))
            code, got = self.send(seal=seal)
            self.assertEqual((code, got["changed"]), (409, True))
        for other in (None, "", "é", 3):
            self.assertEqual(self.send(seal=other)[0], 409)
        self.assertEqual((self.s.sends, self.typed), ({}, []))

    def test_closed_meanwhile(self):
        seal = self.card()["seal"]
        with brain.connect() as c:
            brain.close(c, self.q, "clic")
        self.assertEqual(self.send(seal=seal)[0], 409)
        self.assertEqual(self.s.sends, {})

    def test_sent_twice_counts_once(self):
        rid, seal = str(uuid.uuid4()), self.card()["seal"]
        first = self.send(id=rid, seal=seal)
        for _ in range(3):                               # the phone never got the reply
            self.assertEqual(self.send(id=rid, seal=seal), first)
        self.s.pump()
        self.s.pump()
        self.assertEqual(self.item()["state"], "closed")
        self.assertEqual(self.send(id=rid, seal=seal), first)
        self.assertEqual(self.send(id=rid, seal=seal, how="non")[0], 409)
        self.assertEqual(self.send(seal=seal)[0], 409)   # a new request, after the fact
        self.s.pump()
        self.assertEqual(len(self.typed), 1)

    def test_two_taps_at_once(self):
        seal, got = self.card()["seal"], []
        runs = [threading.Thread(target=lambda: got.append(self.send(seal=seal)[0]))
                for _ in range(5)]
        for t in runs:
            t.start()
        for t in runs:
            t.join()
        self.assertEqual(sorted(got), [200, 409, 409, 409, 409])
        self.s.pump()
        self.assertEqual(len(self.typed), 1)

    def test_sensitive_asks_first_with_the_exact_message(self):
        code, got = self.send("texte", "paie la facture")
        self.assertEqual(code, 428)
        self.assertIn("paie la facture", got["confirm"])
        self.assertEqual(self.s.sends, {})
        self.assertEqual(self.send("texte", "paie 2 factures", confirm=got["confirm"])[0], 428)
        self.assertEqual(self.s.sends, {})
        self.assertEqual(self.send("texte", "paie la facture", confirm=got["confirm"])[0], 200)

    def test_no_card_is_answered_the_wrong_way(self):
        self.assertEqual(self.send("oui", num=self.b)[0], 409)
        self.assertEqual(self.send("texte", "  ")[0], 409)
        self.assertEqual(self.send("texte", "x" * 451)[0], 409)
        self.assertEqual(self.send("fait", num=self.b)[0], 200)

    def test_a_failure_is_shown_as_one(self):
        self.result = "stuck"
        self.send()
        self.s.pump()
        self.s.refresh()
        self.assertEqual(self.card()["send"]["state"], "failed")

    def test_restart_before_the_receipt_never_types_twice(self):
        for arrived in (True, False):
            with self.subTest(arrived=arrived):
                self.setUp() if not arrived else None
                rid, seal = str(uuid.uuid4()), self.card()["seal"]
                self.assertEqual(self.send(id=rid, seal=seal)[0], 200)
                if not arrived:
                    self.s.type = lambda *a: self.typed.append(a) or "sent"
                self.s.pump()
                self.assertEqual(len(self.typed), 1)
                s = self.s = self.store(orchestrator={"session_id": "boss"})   # a new widget
                s.cfg["phone"] = {"host": HOST + ":8445", "port": 0}
                s.type = self.type
                self.p = self.open(s)
                s.refresh()
                self.assertEqual(self.card()["send"]["state"], "sent")
                self.assertEqual(self.send(id=rid, seal=seal)[0], 409)
                s.sends[self.q]["at"] -= 60
                s.pump()
                s.refresh()
                self.assertEqual(self.card()["send"]["state"], "received" if arrived else "failed")
                s.pump()
                self.assertEqual(len(self.typed), 1)

    def test_the_same_words_about_something_else(self):
        seal = self.card()["seal"]
        self.says("agent", "Tout autre chose.\nÉTAT : QUESTION : " + self.QUESTION)
        self.s.refresh()
        self.assertEqual(self.send(seal=seal)[0], 409)
        self.assertEqual(self.send()[0], 200)
        self.says("agent", "Encore autre chose.\nÉTAT : QUESTION : " + self.QUESTION)
        self.s.pump()                                    # it was waiting: not for this one
        self.assertEqual((self.typed, self.s.sends[self.q]["state"]), ([], "failed"))
        seal = self.card()["seal"]
        with brain.connect() as c:
            c.execute("UPDATE brain_items SET last_asked=last_asked+5 WHERE num=?", (self.q,))
        self.assertEqual(self.send(seal=seal)[0], 409)

    def test_removed_with_an_answer_waiting_or_coming_in(self):
        d = {"id": str(uuid.uuid4()), "num": self.q, "how": "oui", "text": "",
             "seal": self.card()["seal"]}
        self.assertEqual(self.p.answer(d, self.key)[0], 200)
        self.p.remove()
        self.assertEqual(self.s.sends, {})
        self.assertEqual(self.p.answer(dict(d, id=str(uuid.uuid4())), self.key)[0], 401)
        self.read, self.key = self.pair()
        self.send()
        self.pair()                                      # another phone takes its place
        self.s.pump()
        self.assertEqual((self.s.sends, self.typed), ({}, []))

    def test_removing_leaves_the_answers_of_the_window(self):
        self.assertTrue(self.reply()["ok"])
        self.p.remove()
        self.assertEqual(self.s.sends[self.q]["state"], "waiting")

    def test_removed_for_good_when_the_file_resists(self):
        with mock.patch.object(phone.os, "remove", side_effect=PermissionError):
            self.assertTrue(self.p.remove())
        self.assertIsNone(self.open(self.s).device)
        self.pair()
        with mock.patch.object(phone.os, "remove", side_effect=PermissionError), \
                mock.patch("builtins.open", side_effect=PermissionError):
            self.assertFalse(self.p.remove())

    def test_taken_is_said_even_when_the_page_cannot_be_rebuilt(self):
        seal = self.card()["seal"]
        with mock.patch.object(self.s, "_refresh", side_effect=RuntimeError("locked")):
            self.assertEqual(
                self.call("POST", "/v1/answer", {"id": str(uuid.uuid4()), "num": self.q,
                          "how": "oui", "text": "", "seal": seal}, self.key)[0], 200)
        self.assertEqual(self.s.sends[self.q]["state"], "waiting")

    def test_taken_back_on_the_pc_then_sent_again(self):
        rid, seal = str(uuid.uuid4()), self.card()["seal"]
        self.send(id=rid, seal=seal)
        self.assertTrue(self.s.cancel(self.q))
        self.assertEqual(self.send(id=rid, seal=seal)[0], 409)
        self.assertEqual(self.s.sends, {})
        self.assertEqual(self.send(seal=seal)[0], 200)


class Window(unittest.TestCase):
    def test_a_code_needs_the_window(self):
        """No route, command or file makes a pairing code: only the window's bridge."""
        for name in ("office.py", "agent.py", "hook.py", "brain.py", "reaper.py", "runner.py"):
            with open(os.path.join(ROOT, name), encoding="utf-8") as f:
                self.assertNotRegex(f.read(), r"import phone|new_code", name)
        with open(widget.__file__, encoding="utf-8") as f:
            self.assertEqual(f.read().count("new_code"), 1)
        with open(widget.PAGE, encoding="utf-8") as f:
            self.assertTrue(re.search(r'd\.do==="phonecode"\)\{if\(!e\.isTrusted\)return', f.read()))


del Phone                                    # a base, not a test of its own

if __name__ == "__main__":
    unittest.main()
