"""phone.py: let one paired phone read the second brain's cards and answer them.

It runs inside the widget, and only when second_brain.json has a "phone" entry. It listens
on 127.0.0.1; `tailscale serve` (scripts/serve_phone.ps1) is what the phone reaches, over
the private tailnet. Four routes, and nothing else:

    POST /v1/pair        a code shown in the widget window -> the phone's two tokens
    GET  /v1/state       the cards, without the agents' long answers, and the departments:
                         names of the agents and whether they work, wait or rest
    GET  /v1/card/<num>  one card, with the answer it ends
    POST /v1/answer      one answer to one card

What looks like a password or a key is blanked out of everything that leaves (brain.hide).

An answer goes through Store.reply, like a click in the window: same checks, same waiting
line. There is no route to merge, to start or open a session, to run a command or to pair a
phone without the code from the window, and none of The Office's own routes.

Two tokens: the one that reads stays usable while the phone is locked, so its home screen
can refresh. The one that answers is needed for /v1/answer, and the phone can only decrypt
it after a fingerprint, a face or its PIN. Only their SHA-256 is kept here. One phone at a
time: pairing another replaces it, and removing it counts from the next request.

The limit is the same as for the window: a program running under your Windows account can
already type into a console, so it could also rewrite phone.json before the widget starts.
"""
import collections
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import brain
import tree

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "phone.json")       # git-ignored: two hashes and a name
PORT = 8795
BODY_MAX = 8192
CODE_TTL, CODE_TRIES = 600, 5                 # seconds, wrong codes before a new one is needed
LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # nothing that looks like something else
AT_ONCE = 8                                   # requests handled together
KEPT = 200                                    # answers remembered against a double send
_ID = re.compile(r"[0-9a-fA-F-]{16,64}")
GONE = "Ce téléphone n'est pas jumelé, ou il a été retiré."
_GROUPS = ("questions", "blocages", "echeances")
_GOING = ("waiting", "typing", "sent")
# A question about something only the PC shows: no answer from the phone can be a good one.
AT_THE_PC = re.compile(r"""
    \b(?:à|sur)\s(?:l['’]|ton\s|cet\s|un\s)écran\b
  | \b(?:dans|sur|ferme[rs]?|ouvre|ouvrir|clique[rs]?|regarde[rs]?)\s(?:\w+\s)?
        (?:la|ta|cette|une|le|ton|ce|un)\s(?:fenêtre|terminal|console|navigateur|onglet)\b
  | \bdevant\s(?:le|ton|ce)\s(?:pc|ordinateur)\b
  | \b(?:vois|voir|regarde[rs]?|lis|lire|affich\w*|clique[rs]?|ouvre|ouvrir)\s(?:\S+\s){0,4}?
        sur\s(?:le|ton|ce)\s(?:pc|ordinateur)\b
  | \bci-(?:dessus|dessous|contre)\b | \b(?:lis|relis|regarde|vois)\splus\shaut\b
  | \bcapture\sd['’]écran\b
    """, re.IGNORECASE | re.VERBOSE)
_STATES = {"travaille": "work", "decision": "wait", "permission": "wait"}
# Who closed a question that the operator may be reading: said on the phone.
_CLOSED = {"orchestrateur": "L'Orchestrateur a noté que c'est réglé.",
           "clic": "Elle a été réglée d'un clic sur le PC.",
           "retire": "Elle a été retirée de la liste sur le PC.",
           "pr": "GitHub a donné la réponse.",
           "doublon": "Elle posait la même question qu'une autre.",
           "reponse": "Ta réponse a été reçue.", "fait": "C'est noté comme fait.",
           "relais": "Elle a été réglée dans la fenêtre de l'agent.",
           "remplacee": "L'agent a posé une autre question, ou il a terminé après ta réponse."}


def _hash(text):
    return hashlib.sha256(str(text).encode("utf-8", "replace")).hexdigest()


def seal(item):
    """What the phone shows of a question, in one value. An answer carries it back, and it
    is refused when any of it has changed. The same words asked again are another question:
    when it was asked counts and, for an agent, the whole answer it ends."""
    refs = item["refs"]
    refs = json.loads(refs) if isinstance(refs, str) else refs
    return _hash(json.dumps([item["num"], item["kind"], item["text"], item["detail"] or "",
                             item["due"] or "", [list(r) for r in refs], item["last_asked"],
                             item.get("said") if item["origin"] == "agent" else ""],
                            ensure_ascii=False))


def clean(value, key=""):
    """The same value with what looks like a secret blanked out, at any depth. The seal and
    the links are made here, not by an agent."""
    if isinstance(value, str):
        return value if key in ("seal", "url") else brain.hide(value)
    if isinstance(value, dict):
        return {k: clean(v, k) for k, v in value.items()}
    return [clean(v) for v in value] if isinstance(value, (list, tuple)) else value


def answerable(x):
    """Can the phone still answer this question? Not once its agent has moved on."""
    return not x.get("moved") or (x.get("send") or {}).get("state") in _GOING


def hidden(x, group):
    """Why the phone does not show this open card, said on the phone, or "" when it does."""
    if group == "plus_tard":
        return "Elle a été remise à plus tard sur le PC."
    if group == "depassees" or not answerable(x):
        return "%s est passé à autre chose. Ta réponse n'arriverait plus." % (x.get("to") or "Son agent")
    if x.get("kind") == "question" and group == "questions" and AT_THE_PC.search(x.get("text") or ""):
        return "Elle ne se règle que devant le PC."
    return ""


def short(did, label):
    """A department's name in one word, for a small drawing: the word of its label that its
    id comes from ("admin" of "Administration" gives "Admin"), else the first one."""
    words = label.split()
    for w in words:
        if tree._key(_bare(w)).startswith(_bare(did)) and len(did) > 2:
            return w[:len(did)][:1].upper() + w[:len(did)][1:]
    return words[0] if words else did


def _bare(text):
    flat = unicodedata.normalize("NFD", str(text).casefold())
    return "".join(c for c in flat if not unicodedata.combining(c))


def departments(s):
    """Each department: its names, and its agents with their state. Titles and states only:
    no session, no folder, nothing an agent wrote. The first one is the center, with whoever
    has no department."""
    known = [d["id"] for d in s["departments"]]
    center = s["center"] if s["center"] in known else ""

    def person(a, chief=False):
        state = _STATES.get(a.get("status")) or ("pause" if a.get("note") == "en pause" else "rest")
        return {"name": a.get("title") or "Agent", "state": state, "chief": chief,
                "since": int(a.get("since") or 0)}
    teams = {k: [] for k in ["", *known]}
    for a in s["agents"]:
        if not a.get("out"):
            teams[a["dept"] if a["dept"] in teams else ""].append(a)
    out = []
    for d in s["departments"]:
        lead, team = d["lead"] or {}, teams[d["id"]]
        if d["id"] == center:
            continue
        people = [person(a, a["sid"] == lead.get("sid")) for a in team]
        if not any(p["chief"] for p in people) and (lead or d["to_create"]):
            people.append({"name": lead.get("name") or "Chef à créer", "chief": True, "since": 0,
                           "state": "rest" if lead else "none"})
        out.append({"id": d["id"], "label": d["label"], "short": short(d["id"], d["label"]),
                    "agents": sorted(people, key=lambda p: not p["chief"])})
    boss = dict(s["boss"], title="Orchestrateur")
    label = next((d["label"] for d in s["departments"] if d["id"] == center), "")
    lost = teams[""]
    return [{"id": "", "label": (label + " et sans équipe" if lost else label) or "Sans équipe",
             "short": short(center, label) if label else "Sans équipe",
             "agents": [person(boss, True)] * bool(boss.get("here"))
             + [person(a) for a in teams.get(center if center else None, []) + lost]}] + out


def card(x):
    """One card for the phone: named fields only, so nothing new leaves by accident."""
    out = {k: x.get(k) for k in ("num", "kind", "text", "detail", "due", "created", "remind",
                                 "old", "to", "yes_no", "confirm", "moved", "twins", "send")}
    out["who"] = x.get("agent") if x["origin"] == "agent" else \
        "Orchestrateur" if x["origin"] == "orchestrateur" else ""
    out["prs"] = [{"repo": c["repo"], "number": c["number"], "state": c["state"]}
                  for c in x.get("cards") or []]
    out["seal"] = seal(x)
    before = [str(ln)[:240] for ln in (x.get("before") or [])][-8:]  # brain.BEFORE_LINE(S)
    while sum(map(len, before)) > 1200:                                # brain.BEFORE_MAX
        before.pop(0)
    out["before"] = before
    out["asked"] = x.get("last_asked")
    return out


def pull(p):
    return dict({k: p.get(k) for k in ("repo", "number", "title", "url", "draft", "opened",
                                       "what", "why", "tested", "after", "blockers")},
                ci=p["ci"]["state"], conflict=p["mergeable"] == "CONFLICTING",
                verified=bool(p["security"]["verified"]))


class Phone:
    """The paired phone and what it may do. `sent()` wakes the widget's waiting line."""

    def __init__(self, store, sent=lambda: None, path=None):
        cfg = store.cfg.get("phone")
        cfg = cfg if isinstance(cfg, dict) else {}
        self.host = str(cfg.get("host") or "").strip().lower()
        self.name = self.host.partition(":")[0]
        self.port = int(cfg.get("port") or PORT)
        self.on = bool(re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+){2,}", self.name))
        self.store, self.sent, self.path = store, sent, path or FILE
        self.lock, self.answering = threading.RLock(), threading.Lock()
        self.code, self.until, self.tries = None, 0, 0
        self.seen, self.done = 0, collections.OrderedDict()
        self.server = None
        self.device = self._load()

    # -------- the paired phone
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            ok = all(re.fullmatch(r"[0-9a-f]{64}", d[k]) for k in ("read", "answer"))
            return d if ok else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _save(self, device):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(device, f)
        os.replace(tmp, self.path)
        self.device = device

    def status(self):
        """For the widget window. The code itself is only given by new_code()."""
        with self.lock:
            d = self.device
            return {"on": self.on and self.server is not None, "set": self.on,
                    "host": self.host, "paired": d and {"name": d["name"], "at": d["at"],
                                                        "seen": self.seen}}

    def new_code(self):
        """A code for one phone, after a click in the window. A new one cancels the last."""
        with self.lock:
            self.code = "".join(secrets.choice(LETTERS) for _ in range(8))
            self.until, self.tries = time.time() + CODE_TTL, 0
            return {"code": self.code, "host": self.host, "minutes": CODE_TTL // 60}

    def remove(self):
        """Nothing more from this phone, its waiting answers included. False when its file
        stays on the disk: it would be paired again at the next start."""
        with self.answering:
            with self.lock:
                self.code = None
                self.device, self.seen = None, 0
                self.done.clear()
            self.store.withdraw()
            for gone in (lambda: os.remove(self.path), lambda: open(self.path, "w").close()):
                try:
                    gone()
                    return True
                except FileNotFoundError:
                    return True
                except OSError:
                    pass
            return False

    def pair(self, code, name):
        """The two tokens, once. None when the code is wrong, used or too old."""
        code = re.sub(r"[^A-Z0-9]", "", str(code).upper())
        with self.answering, self.lock:
            if not self.code or time.time() > self.until:
                return None
            if not hmac.compare_digest(code.encode(), self.code.encode()):
                self.tries += 1
                if self.tries >= CODE_TRIES:
                    self.code = None
                return None
            self.code = None
            name = "".join(c for c in str(name) if unicodedata.category(c)[0] not in "CZ"
                           or c == " ").strip()[:40] or "Téléphone"
            read, answer = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self._save({"name": name, "read": _hash(read), "answer": _hash(answer),
                        "at": int(time.time())})
            self.seen = time.time()
            self.done.clear()
            self.store.withdraw()                # the phone it replaces
            return {"read": read, "answer": answer}

    def allowed(self, token, what):
        with self.lock:
            d = self.device
            if not d or not token or not hmac.compare_digest(_hash(token), d[what]):
                return False
            self.seen = time.time()
            return True

    # -------- reading
    def state(self):
        with self.store.lock:
            s, at = self.store.snapshot, self.store.refreshed
        if not s:
            return None
        items, ids = s["items"], {d["id"] for d in s["departments"]} - {s["center"]}
        asked = [x for x in items["questions"] if answerable(x)]
        there = [x for x in asked if AT_THE_PC.search(x["text"])]
        groups = dict({k: items[k] for k in _GROUPS},
                      questions=[x for x in asked if x not in there])
        return clean({
            "now": int(time.time()), "at": int(at), "pr_at": int(s["pr_at"]),
            "pr_error": bool(s["pr_error"]),
            **{k: [dict(card(x), dept=x["dept"] if x["dept"] in ids else "") for x in v]
               for k, v in groups.items()},
            "later": len(items["plus_tard"]),
            "on_pc": len(there) + len(s["asks"]),        # waits, but only the PC can answer
            "board": bool(s["board"]), "departments": departments(s),
            "prs": [pull(p) for p in s["prs"] if not p["wait"]]})

    def one(self, num):
        """One card as it is now: open, or closed with its answer. None when unknown."""
        with self.store.lock:
            items, at = (self.store.snapshot or {}).get("items") or {}, self.store.refreshed
        for k, x in [(k, x) for k in (*_GROUPS, "plus_tard", "depassees") for x in items.get(k) or []]:
            if x["num"] == num:
                why = hidden(x, k)
                if why:                  # not on the phone: only why, never what it asks
                    return clean({"num": num, "kind": x["kind"], "state": "hidden", "why": why,
                                  "to": x.get("to") or "", "at": int(at)})
                return clean(dict(card(x), state="open", said=x.get("said") or "", at=int(at)))
        for x in (items.get("decisions") or []) + (items.get("a_verifier") or []):
            if x["num"] == num:
                return clean({"num": num, "kind": x["kind"], "text": x["text"],
                              "state": "closed", "answer": x["answer"],
                              "closed_by": x["closed_by"], "closed": int(x["closed"] or 0),
                              "why": _CLOSED.get(x["closed_by"], "Elle est réglée."),
                              "send": x.get("send"), "at": int(at)})
        return None

    def hidden(self, num):
        """Why the phone may not answer this card now, or "" when it may."""
        with self.store.lock:
            items = (self.store.snapshot or {}).get("items") or {}
        for k in (*_GROUPS, "plus_tard", "depassees"):
            for x in items.get(k) or []:
                if x["num"] == num:
                    return hidden(x, k)
        return ""

    # -------- answering
    def answer(self, d, token):
        """(http status, reply). The same request sent twice counts once."""
        num, how, text = d.get("num"), d.get("how"), d.get("text", "")
        rid, given = d.get("id"), d.get("confirm")
        if type(num) is not int or not isinstance(how, str) or not isinstance(text, str) \
                or not isinstance(rid, str) or not _ID.fullmatch(rid):
            return 400, {"text": "Cette réponse n'est pas valide."}
        same = _hash(json.dumps([num, d.get("seal"), how, text]))
        with self.answering:
            if not self.allowed(token, "answer"):    # removed while the request came in
                return 401, {"text": GONE}
            x, boss = self.store._item(num)
            if rid in self.done:
                was, got = self.done[rid]
                if was != same:
                    return 409, {"text": "Cet envoi a déjà servi pour une autre réponse."}
                if x and x["state"] == "open" and self.store.sends.get(num, {}).get("state") \
                        not in ("waiting", "typing", "sent"):
                    del self.done[rid]
                    return 409, {"text": "Cette réponse n'est plus en route sur le PC. Relis la"
                                         " fiche avant de recommencer."}
                return 200, got
            if x and x["origin"] == "agent":
                x["said"] = self.store.answerable(x, boss)["said"]
            why = x and x["state"] == "open" and self.hidden(num)
            if why:                              # not on the phone: its own seal is not enough
                return 409, {"text": why, "closed": True}
            if not x or x["state"] != "open" or not hmac.compare_digest(
                    seal(x).encode(), str(d.get("seal")).encode("utf-8", "replace")):
                return 409, {"text": "Cette question a changé depuis l'affichage. Relis la"
                                     " fiche.", "changed": True}
            asked = []

            def confirm(message):            # the PC's own question, shown on the phone
                asked.append(brain.hide(message))
                return given == asked[-1]
            got = self.store.reply(num, x["text"], how, text, confirm)
            if not got["ok"]:
                if asked and given != asked[0]:
                    return 428, {"confirm": asked[0]}
                return 409, {"text": got["text"]}
            send = self.store.sends.get(num)
            if send:
                send["phone"] = True
            taken = {"text": got["text"], "num": num}
            self.done[rid] = same, taken
            while len(self.done) > KEPT:
                self.done.popitem(last=False)
        self.sent()
        try:
            self.store.refresh()
        except Exception:                        # it is taken all the same: say so
            pass
        return 200, taken

    # -------- the little server
    def start(self):
        """Listen on this PC only. False when it is not set up."""
        if not self.on:
            return False
        self.server = Server(("127.0.0.1", self.port), _handler(self))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return True

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False               # on Windows it would let a second program in

    def __init__(self, *a):
        self.room = threading.BoundedSemaphore(AT_ONCE)
        super().__init__(*a)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, address):
        if not self.room.acquire(blocking=False):
            return self.shutdown_request(request)
        try:
            super().process_request(request, address)
        except Exception:
            self.room.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.room.release()

    def handle_error(self, request, address):
        pass                                  # a phone that leaves is not an error


def _handler(phone):
    class Handler(BaseHTTPRequestHandler):
        timeout, server_version, sys_version = 10, "SecondBrain", ""

        def log_message(self, *a):
            pass

        def say(self, code, data):
            body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(code)
            for k, v in (("Content-Type", "application/json; charset=utf-8"),
                         ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                         ("X-Content-Type-Options", "nosniff")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def refused(self):
            """Before any token: only the phone's own app, by the tailnet name. A browser
            page always sends Origin or Sec-Fetch-*; Funnel marks what comes from outside."""
            host = (self.headers.get("Host") or "").strip().lower().partition(":")[0]
            if host != phone.name:
                return self.say(421, {"text": "Adresse inconnue."}) or True
            if any(self.headers.get(h) for h in ("Origin", "Sec-Fetch-Site",
                                                 "Tailscale-Funnel-Request")):
                return self.say(403, {"text": "Refusé."}) or True
            return False

        def may(self, what):
            kind, _, token = (self.headers.get("Authorization") or "").partition(" ")
            if kind == "Bearer" and phone.allowed(token.strip(), what):
                return True
            self.say(401, {"text": GONE})
            return False

        def do_GET(self):
            if self.refused():
                return
            card = re.fullmatch(r"/v1/card/(\d{1,9})", self.path)
            if self.path != "/v1/state" and not card:
                return self.say(404, {"text": "Inconnu."})
            if not self.may("read"):
                return
            got = phone.one(int(card[1])) if card else phone.state()
            if got is None:
                return self.say(404 if card else 503, {
                    "text": "Cette fiche n'existe plus." if card else "Le PC démarre."})
            self.say(200, got)

        def do_POST(self):
            if self.refused():
                return
            if self.path not in ("/v1/pair", "/v1/answer"):
                return self.say(404, {"text": "Inconnu."})
            if self.path == "/v1/answer" and not self.may("answer"):
                return
            if (self.headers.get("Content-Type") or "").partition(";")[0] != "application/json":
                return self.say(415, {"text": "Refusé."})
            size = self.headers.get("Content-Length") or ""
            if not size.isdecimal() or int(size) > BODY_MAX:
                return self.say(413, {"text": "Trop long."})
            try:
                data = json.loads(self.rfile.read(int(size)).decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError
            except (ValueError, RecursionError):
                return self.say(400, {"text": "Illisible."})
            if self.path == "/v1/answer":
                token = self.headers["Authorization"].partition(" ")[2].strip()
                return self.say(*phone.answer(data, token))
            got = phone.pair(data.get("code"), data.get("name") or "")
            self.say(200 if got else 403, got or {
                "text": "Ce code n'est pas bon, ou il a expiré. Demande un nouveau code dans"
                        " le widget du PC."})
    return Handler
