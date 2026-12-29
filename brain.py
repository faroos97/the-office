#!/usr/bin/env python3
"""brain.py: what waits on the operator, kept in office.db until it is settled.

One table, `brain_items`: the numbered questions (Q12) the floor manager and the other
agents ask with their ÉTAT line, plus blockers and deadlines. An open item is closed by
exactly four things, never by just any next message or by silence:

  1. the floor manager writes a line   RÉPONDU : Q12 | the answer
     (or   REPORTÉ : Q12 | 2026-12-18   to bring it back later);
  2. the operator clicks in the widget;
  3. a checked fact: the question asks ONLY to merge pull requests it names with their
     repository, and GitHub says every one of them is merged or closed;
  4. the operator's message is a yes or a no that quotes, word for word, one question of
     the session that receives it (read_typed, close_quoted);
  5. a question of the floor manager that only sends the operator to another agent's
     window (« réponds au Chef Jardin dans sa fenêtre ») is never shown: it closes when a
     question of that agent closes, or when that agent next ends a turn (settle_relays).

Forgetting to mark an answer therefore leaves one question too many on the screen, never
one that disappeared. No model is called. Standard library only. Nothing in this file can
merge a pull request, see widget.py.

    python brain.py status              what is open, in text
    python brain.py backup              one copy of office.db now
    python brain.py import <old.db>     take over the items of another office.db
"""
import contextlib
import datetime
import difflib
import json
import os
import re
import sqlite3
import sys
import time
import unicodedata

import transcripts
import tree

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("OFFICE_DB") or os.path.join(HERE, "office.db")
CONFIG = os.environ.get("OFFICE_BRAIN_CONFIG") or os.path.join(HERE, "second_brain.json")
FRONT = 5                    # questions put forward; the others are counted
OLD_SECS = 7 * 86400         # not asked again for this long: listed last, still counted
KEEP_BACKUPS = 14
TEXT_MAX = 600
KINDS = ("question", "blocage", "echeance", "rencontre")

_DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS brain_items (
  num INTEGER PRIMARY KEY AUTOINCREMENT,   -- shown as Q12
  kind TEXT NOT NULL,                      -- question|blocage|echeance|rencontre
  origin TEXT NOT NULL,                    -- orchestrateur|agent|manuel
  text TEXT NOT NULL, detail TEXT,
  session_id TEXT, agent TEXT, cwd TEXT, dept TEXT,
  refs TEXT NOT NULL DEFAULT '[]',         -- JSON [[repository or null, number], ...]
  asked INTEGER NOT NULL DEFAULT 1,        -- how many times it was asked
  created REAL NOT NULL, last_asked REAL NOT NULL,
  due TEXT,                                -- local time, YYYY-MM-DD[ HH:MM]
  state TEXT NOT NULL DEFAULT 'open',      -- open|closed
  remind TEXT,                             -- postponed until this local date
  closed REAL, closed_by TEXT, answer TEXT, -- closed_by: orchestrateur|clic|pr|remplacee|...
  before TEXT                              -- JSON: the lines of the message before its ÉTAT line
);
CREATE INDEX IF NOT EXISTS ix_brain_state ON brain_items(state);
-- "Attendre" on one pull request
CREATE TABLE IF NOT EXISTS brain_pr_wait (
  repo TEXT NOT NULL, number INTEGER NOT NULL, until TEXT NOT NULL,
  PRIMARY KEY (repo, number)
);
"""


@contextlib.contextmanager
def connect(path=None, timeout=10):
    """A connection whose block is one transaction, closed at the end (an open handle
    keeps the file locked on Windows)."""
    conn = sqlite3.connect(path or DB_PATH, timeout=timeout)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(_DDL)
        if "before" not in {r[1] for r in conn.execute("PRAGMA table_info(brain_items)")}:
            try:                                                # older databases
                conn.execute("ALTER TABLE brain_items ADD COLUMN before TEXT")
            except sqlite3.OperationalError as e:               # another program added it first
                if "duplicate column" not in str(e):
                    raise
        with conn:
            yield conn
    finally:
        conn.close()


def get_meta(conn, key):
    r = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return r["value"] if r else None


def set_meta(conn, key, value):
    conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE"
                 " SET value=excluded.value", (key, str(value)))


def config(path=None):
    """The local settings (see examples/second_brain.json). Missing or broken: empty."""
    try:
        with open(path or CONFIG, encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def excluded(cwd, cfg):
    """Sessions in these folders (courses, say) never put anything on the list."""
    parts = {p.casefold() for p in re.split(r"[\\/]+", str(cwd or "")) if p}
    return any(str(f).casefold() in parts for f in cfg.get("exclude_folders") or [])


# ---------------------------------------------------------------- dates
def parse_date(text):
    """'2026-12-18' or '2026-12-18 14:30' (also with a T) as stored, else None."""
    m = re.fullmatch(r"\s*(\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}):(\d{2}))?\s*", str(text or ""))
    if not m:
        return None
    try:
        day = datetime.date.fromisoformat(m.group(1))
        if not m.group(2):
            return day.isoformat()
        return "%s %s" % (day, datetime.time(int(m.group(2)), int(m.group(3))).strftime("%H:%M"))
    except ValueError:
        return None


def date_epoch(text):
    """Local epoch of a stored date. A day without an hour starts at 00:00."""
    try:
        return datetime.datetime.fromisoformat(str(text)).timestamp()
    except (ValueError, OSError, OverflowError):
        return None


def postponed(remind, now):
    at = date_epoch(remind) if remind else None
    return bool(at and at > now)


# ---------------------------------------------------------------- pull requests named in a text
def aliases(cfg):
    """{lowercase word: 'owner/name'} for the repositories in the settings."""
    out = {}
    for r in cfg.get("repos") or []:
        full = r.get("repo") if isinstance(r, dict) else r
        if not isinstance(full, str) or full.count("/") != 1:
            continue
        for a in [full, full.split("/")[1]] + list((r.get("aliases") or [])
                                                   if isinstance(r, dict) else []):
            out[str(a).casefold()] = full
    return out


_REF = re.compile(r"https://github\.com/(?P<url>[\w.-]+/[\w.-]+)/pull/(?P<un>\d{1,6})"
                  r"|(?:(?P<word>[\w./-]+)\s+)?(?:\bPR\s*)?#(?P<n>\d{1,6})\b"
                  r"(?:\s*\((?P<after>[\w./-]+)\))?"
                  r"|(?:(?P<word2>[\w./-]+)\s+)?\bPR\s+(?P<n2>\d{1,6})\b", re.IGNORECASE)
_AND = re.compile(r"[\s,]*(?:et|and|,|puis|\+|/)?\s*(?:la|les)?\s*(?:PR)?\s*", re.IGNORECASE)


def refs_in(text, names):
    """[[repository or None, number], ...] in a text. A repository is kept only when the
    text ties it to the number: "marketing #40", "#2 (the-office)", a GitHub address, or a
    plain list after it ("marketing #40 et #42")."""
    out, repo, end = [], None, None
    for m in _REF.finditer(text or ""):
        if m.group("url"):
            full = names.get(m.group("url").casefold(), m.group("url"))
            ref, repo, end = [full, int(m.group("un"))], None, None
        else:
            number = int(m.group("n") or m.group("n2"))
            before = names.get((m.group("word") or m.group("word2") or "").casefold())
            after = names.get((m.group("after") or "").casefold())
            start = m.start("n") - 1 if m.group("n") else m.start("n2")
            if before:
                repo = before
            elif end is None or not _AND.fullmatch(text[end:start]):
                repo = None
            ref, end = [after or repo, number], m.end()
            if after:
                repo = None
        if ref not in out:
            out.append(ref)
    return out


def resolve_refs(question, whole, names):
    """The pull requests of a question. A number without a repository takes the one the
    same message ties it to, only when there is exactly one."""
    said = {}
    for repo, n in refs_in(whole, names):
        if repo:
            said.setdefault(n, set()).add(repo)
    out = []
    for repo, n in refs_in(question, names):
        if not repo and len(said.get(n, ())) == 1:
            repo = next(iter(said[n]))
        if [repo, n] not in out:
            out.append([repo, n])
    return out


_MERGE = re.compile(r"\b(?:fusionn\w*|merge\w*)\b", re.IGNORECASE)
_EMPTY_WORDS = set("""je j tu on nous peux peut puis veux veut vas va faut il elle est ce que
    qu la le les l un une de des du d dans main pr prs pull request requests et ou oui non
    ok go d'accord accord ton ta tes pour avec maintenant aujourd hui ce soir approuver
    approuves autorises autoriser m s y en a à sur branche dépôt depot repo question""".split())


def only_merges(text, names):
    """True when a question asks for nothing but a merge: no other word is left once the
    pull requests and the small words are out. Anything else stays open, on purpose."""
    if not _MERGE.search(text or ""):
        return False
    rest = _REF.sub(" ", _MERGE.sub(" ", text)).casefold()
    words = [w for w in re.findall(r"[^\W\d_]+", rest) if w not in _EMPTY_WORDS]
    known = {p for a in names for p in re.findall(r"[^\W\d_]+", a)}
    return not [w for w in words if w not in known]


# ---------------------------------------------------------------- why a question is asked
CONTEXT_MAX = 600
# What looks like a secret, or a private address: an e-mail or user@machine, an IPv4 or IPv6, a tailnet name, a path
# under a user's folder (in any case, as Windows reads them) or on another PC of the network. A false alarm only hides a word, or leaves a question without its
# context: the operator reads it on the PC. So when in doubt, it is one.
_SECRET = re.compile(r"""
    -----BEGIN[ ][A-Z ]*PRIVATE[ ]KEY-----[^-]*(?:-----END[ ][A-Z ]*-----)?
  | \b(?:sk|pk|rk|whsec|ghp|gho|ghu|ghs|ghr|github_pat|glpat|xox[a-z]|shp[a-z]{2}|tskey|npm)
        [-_][A-Za-z0-9_-]{10,}
  | \bre_[A-Za-z0-9_]{10,}
  | [\w.+-]+@[\w-]+(?:\.[\w-]+)*
  | \b(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}(?::\d+)?\b
  | (?i:\b[\w-]+(?:\.[\w-]+)*\.ts\.net\b)(?::\d+)?
  | (?i:(?<![\w:])(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}(?![\w:]))
  | (?i:(?<![\w:])(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*::(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*)?
                    |::[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*)(?:%\w+)?(?![\w:]))
  | (?i:(?:\b[a-z]:)?(?:[\\/]|%5c|%2f)(?:users|home|documents[ ]and[ ]settings)(?:[\\/]|%5c|%2f))
        [^\s"'`«»<>|]+
  | (?<![\w~])~[\\/][^\s"'`«»<>|]*
  | (?i:%(?:userprofile|homepath|homedrive|home|appdata|localappdata|onedrive)%)[^\s"'`«»<>|]*
  | (?<![\w:\\/])\\\\[\w.$-]+(?:\\[^\s"'`«»<>|]*)?
  | \b(?:AKIA|ASIA)[A-Z0-9]{12,}\b | \bAIza[\w-]{20,} | \beyJ[\w-]{10,}(?:\.[\w-]+)*
  | (?<=://)[^\s/@:]{1,80}:[^\s/@]{1,200}(?=@)
  | \b[0-9a-fA-F]{32,}\b
  | \b\d(?:[ -]?\d){12,18}\b
    """, re.VERBOSE)
_NAMED = re.compile(r"\b((?:mots?\sde\spasse|password|passwd|pwd|token|jeton|secret|api[ _-]?key"
                    r"|cl[ée](?:\s(?:secr[èe]te|priv[ée]e|api|d'api))?|pin|nip|code)"
                    r"(?:\sest)?\s?[:=]?\s?[«\"'`]?\s?)([^\s»\"'`]{4,})", re.IGNORECASE)
_LONG = re.compile(r"[A-Za-z0-9_+=-]{20,}")
HIDDEN = "[masqué]"


def _random(word):
    """Does a long word look drawn at random? Capitals, small letters and digits, mixed."""
    kinds = ["d" if c.isdigit() else "U" if c.isupper() else "l" for c in word if c.isalnum()]
    return kinds.count("d") >= 2 and len(set(kinds)) == 3 \
        and sum(a != b for a, b in zip(kinds, kinds[1:])) >= 6


def hide(text):
    """The text with everything that looks like a secret blanked out."""
    text = _SECRET.sub(HIDDEN, str(text or ""))
    text = _NAMED.sub(lambda m: m.group(1) + (
        HIDDEN if m.group(2) != HIDDEN and (re.search(r"[:=]", m.group(1))
                                           or re.search(r"\d", m.group(2))) else m.group(2)), text)
    return _LONG.sub(lambda m: HIDDEN if _random(m.group()) else m.group(), text)


def context(whole, question):
    """Why an agent asks: the paragraph its answer has just before the ÉTAT line, word for
    word. None when there is none, when it only repeats the question or announces something
    that is not plain text (code, a table, a quote), or when it holds what looks like a
    secret. A long one keeps its last whole sentences, after a "…"."""
    body = tree._compose(tree._end_of(whole)).rstrip().rpartition("\n")[0]
    if not body.strip() or tree.declared(whole) is None:
        return None
    body = "\n".join(ln for ln in body.split("\n") if not marks(ln))
    for block in reversed(tree._blocks(body)):
        lines = [" ".join(tree._clean(ln).split()) for ln in block.split("\n")]
        text = transcripts.plain("\n".join(ln for ln in lines if ln))
        if text and not same_question(question, text, [], []):
            break
    else:
        return None
    if text.endswith(":") or hide(text) != text:
        return None
    if len(text) > CONTEXT_MAX:
        cut = next((at for at in tree._stops(tree._mask(text))
                    if len(text) - at < CONTEXT_MAX - 2 and text[at:].strip()), None)
        return "… " + text[cut:].strip() if cut else None
    return text


BEFORE_LINES = 8             # lines of a message kept before its ÉTAT line
BEFORE_LINE = 240            # characters a line keeps
BEFORE_MAX = 1200            # characters all of them keep
_RULE = re.compile(r"\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*")
# Any absolute path, where hide() masks only those of a user's folder: a phone shows none.
_PATH = re.compile(r"(?<![\w])[A-Za-z]:[\\/][^\s«»\"'`<>|()]*|(?<![\w.:/\\])/(?:[\w.-]+/)+[\w.-]*")
# A long word that may hold a key, slashes included (hide() reads it in pieces).
_KEYISH = re.compile(r"[A-Za-z0-9_+=/.-]{20,}")
_WARY = re.compile(r"\b(?:bearer|authori[sz]ation|password|passwd|mot de passe|token|jeton|secret"
                   r"|api[ _-]?key|private key|cl[ée] (?:priv[ée]e|secr[èe]te|d'api))\b", re.IGNORECASE)


def _unsafe(words):
    """Could this line give away a secret or a private path? Then the phone gets none of it:
    a masked half of a key or of a path is still half of it."""
    return hide(words) != words or bool(_PATH.search(words)) or bool(_WARY.search(words)) \
        or any(_random(w) for w in _KEYISH.findall(words) if "://" not in w)


def lines_before(whole, detail=None):
    """The last lines of a message just before its ÉTAT line, as a person reads them: what
    a question like « lequel de ces 5 points ? » points to. Lists keep their number or get a
    bullet, a table row its cells; code blocks, quotes and marks are left out, and anything
    that looks like a secret or a private path is masked. None when the message has no
    ÉTAT line, nothing before it, or only the context already kept (`detail`)."""
    whole = tree._compose(str(whole or "")).replace("\r", "").rstrip()
    if tree.declared(whole) is None:
        return None
    out, fenced = [], False
    for ln in whole.rpartition("\n")[0].split("\n"):
        words = ln.strip()
        if words.startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced or not words or words.startswith(">") or _RULE.fullmatch(words) or marks(words) \
                or (ln[:1] == "\t" or ln.startswith("    ")) and not re.match(r"([-*•+]|\d+[.)])\s", words):
            continue                                            # indented lines are code too
        if words.startswith("|"):
            words = " · ".join(c.strip() for c in words.strip("|").split("|") if c.strip())
        bullet = re.match(r"[-*•+]\s+", words)
        words = re.sub(r"^#{1,6}\s+", "", words[bullet.end():] if bullet else words)
        words = re.sub(r"`[^`]*`", "…", words)                 # inline code: never shown
        words = " ".join(transcripts.plain(words.replace("**", "").replace("__", "")
                                           .replace("`", "")).split())
        if words.strip(" …:") and not _unsafe(words):
            out.append(("• " if bullet else "") + _short(words, BEFORE_LINE))
    out = out[-BEFORE_LINES:]
    while out and sum(map(len, out)) > BEFORE_MAX:
        out.pop(0)
    if not out or " ".join(out) == " ".join(str(detail or "").split()):
        return None
    return out


# ---------------------------------------------------------------- the same question again
def _words(text):
    flat = unicodedata.normalize("NFD", str(text or "").casefold())
    flat = "".join(c for c in flat if not unicodedata.combining(c))
    return re.findall(r"[^\W_]+", flat)


def same_question(old, new, old_refs, new_refs):
    """Is `new` the question `old` asked again? Same numbers and nearly the same words; a
    merge question that only names more pull requests is the same one, grown."""
    a, b = _words(old), _words(new)
    if a == b:
        return True
    pa, pb = {n for _, n in old_refs}, {n for _, n in new_refs}
    na = {w for w in a if w.isdigit()} - {str(n) for n in pa}
    nb = {w for w in b if w.isdigit()} - {str(n) for n in pb}
    if na != nb or not pa <= pb or (pa != pb and not pa):
        return False
    wa, wb = ([w for w in x if not w.isdigit()] for x in (a, b))
    skip = _EMPTY_WORDS | {"the", "office"}
    wa, wb = [w for w in wa if w not in skip], [w for w in wb if w not in skip]
    if len(wa) < 2 or len(wb) < 2:
        return wa == wb and bool(pa)
    return difflib.SequenceMatcher(None, sorted(wa), sorted(wb)).ratio() >= 0.85


def same_merge(old, new, old_refs, new_refs):
    """Two questions about merging exactly the same pull requests, however worded."""
    def key(refs):
        return sorted(n for _, n in refs)
    repos = {n: r for r, n in old_refs if r}
    return bool(new_refs) and key(old_refs) == key(new_refs) \
        and all(not r or repos.get(n, r) == r for r, n in new_refs) \
        and bool(_MERGE.search(old or "")) and bool(_MERGE.search(new or ""))


def regroup(conn):
    """Fold the open questions of one session that ask to merge the same pull requests.
    The newest stays, with the date of the first one."""
    kept, gone = [], []
    for r in conn.execute("SELECT * FROM brain_items WHERE state='open' AND kind='question'"
                          " AND refs!='[]' ORDER BY last_asked DESC, num DESC").fetchall():
        refs = json.loads(r["refs"])
        twin = next((k for k in kept if k["session_id"] == r["session_id"]
                     and k["origin"] == r["origin"]
                     and same_merge(r["text"], k["text"], refs, json.loads(k["refs"]))), None)
        if not twin:
            kept.append(r)
            continue
        conn.execute("UPDATE brain_items SET created=MIN(created, ?), asked=asked+?,"
                     " refs=? WHERE num=?", (r["created"], r["asked"], json.dumps(
                         _merge_refs(refs, json.loads(twin["refs"]))), twin["num"]))
        close(conn, r["num"], "doublon", "Même question que Q%d" % twin["num"])
        gone.append(r["num"])
    return gone


def _merge_refs(old, new):
    """Every pull request of both lists; a known repository wins over an unknown one."""
    out = [r for r in new if r[0]]
    known = {n for _, n in out}
    for r in old + [r for r in new if not r[0]]:
        if r not in out and (r[0] or r[1] not in known):
            out.append(r)
            if r[0]:
                known.add(r[1])
    return [r for r in out if r[0] or r[1] not in known]


def add(conn, kind, text, origin, at=None, session_id=None, agent=None, cwd=None,
        detail=None, due=None, refs=None, dept=None, before=None):
    """Put one item on the list, or note that an open one was asked again. The number."""
    text = transcripts.plain(" ".join(str(text or "").split()))[:TEXT_MAX]
    if not text or kind not in KINDS:
        return None
    at, refs = at or time.time(), refs or []
    before = json.dumps(before, ensure_ascii=False) if before else None
    if kind == "question":
        for r in conn.execute("SELECT * FROM brain_items WHERE state='open' AND"
                              " kind='question' AND origin=? AND (origin='orchestrateur' OR"
                              " session_id IS ?) ORDER BY num DESC", (origin, session_id)):
            old = json.loads(r["refs"])
            if same_question(r["text"], text, old, refs) or r["session_id"] == session_id \
                    and same_merge(r["text"], text, old, refs):
                if at > r["last_asked"]:
                    conn.execute("UPDATE brain_items SET text=?, detail=?, refs=?,"
                                 " asked=asked+1, last_asked=?, session_id=?,"
                                 " agent=COALESCE(?, agent), before=? WHERE num=?",
                                 (text, detail, json.dumps(_merge_refs(old, refs)), at,
                                  session_id, agent, before, r["num"]))
                return r["num"]
    return conn.execute(
        "INSERT INTO brain_items (kind, origin, text, detail, session_id, agent, cwd, dept,"
        " refs, created, last_asked, due, before) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (kind, origin, text, detail, session_id, agent, cwd, dept, json.dumps(refs),
         at, at, due, before)).lastrowid


def close(conn, num, by, answer=None, at=None):
    """Settle one open item. False when it is not open."""
    answer = transcripts.plain(" ".join(str(answer or "").split()))[:300] or None
    return conn.execute("UPDATE brain_items SET state='closed', closed=?, closed_by=?,"
                        " answer=?, remind=NULL WHERE num=? AND state='open'",
                        (at or time.time(), by, answer, int(num))).rowcount == 1


def reopen(conn, num):
    row = conn.execute("SELECT closed_by FROM brain_items WHERE num=? AND state='closed'",
                       (int(num),)).fetchone()
    if row:                    # the operator wants to see it: never hidden or replaced again
        set_meta(conn, SHOWN + str(int(num)), "1")
    return conn.execute("UPDATE brain_items SET state='open', closed=NULL, closed_by=NULL,"
                        " answer=NULL WHERE num=? AND state='closed'",
                        (int(num),)).rowcount == 1


def postpone(conn, num, until):
    """Hide an item until a date. None brings it back now."""
    if until is not None and not parse_date(until):
        return False
    return conn.execute("UPDATE brain_items SET remind=? WHERE num=? AND state='open'",
                        (parse_date(until) if until else None, int(num))).rowcount == 1


# ---------------------------------------------------------------- reading the floor manager
_MARK = re.compile(r"(?P<what>R[ÉE]PONDU|REPORT[ÉE])\s*:\s*"
                   r"(?P<nums>Q\s?\d+(?:\s*(?:,|et|\+)\s*Q\s?\d+)*)"
                   r"\s*(?:\|\s*(?P<rest>.*))?", re.IGNORECASE)


def marks(text):
    """[(num, 'closed'|'later', rest)] from the RÉPONDU / REPORTÉ lines of an answer.
    Code blocks and quoted lines do not count; neither does a postponement without a
    date, since the question would come back at no known time."""
    out, fenced = [], False
    for line in tree._compose(str(text or "")).split("\n"):
        line = line.strip()
        if line.startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced or line.startswith((">", "`")):
            continue
        m = _MARK.fullmatch(tree._clean(line).replace("*", "").strip())
        if not m:
            continue
        rest = (m.group("rest") or "").strip()
        later = m.group("what").upper().startswith("REPORT")
        if later and not parse_date(rest):
            continue
        out += [(int(n), "later" if later else "closed", rest)
                for n in re.findall(r"\d+", m.group("nums"))]
    return out


def _answers(line):
    """(epoch, text) of each text an assistant entry of the main conversation holds."""
    if b'"assistant"' not in line:
        return []
    try:
        o = json.loads(line.decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        return []
    if not isinstance(o, dict) or o.get("type") != "assistant" or o.get("isSidechain") \
            or o.get("isApiErrorMessage"):
        return []
    content = (o.get("message") or {}).get("content")
    at = transcripts._epoch(o.get("timestamp")) or time.time()
    return [(at, str(b.get("text") or "")) for b in content if isinstance(b, dict)
            and b.get("type") == "text"] if isinstance(content, list) else []


def read_answer(conn, text, at, session_id, names):
    """What one answer of the floor manager changes: its marks first, then its question."""
    for num, what, rest in marks(text):
        if what == "closed":
            close(conn, num, "orchestrateur", rest, at)
        else:
            postpone(conn, num, rest)
    said = tree.declared(text)
    if said and said[0] == "question":
        why = context(text, said[1])
        add(conn, "question", said[1], "orchestrateur", at, session_id, "Orchestrateur",
            detail=why, refs=resolve_refs(said[1], text, names), before=lines_before(text, why))


def scan(conn, session_id, path, names, since=None):
    """Read what the floor manager wrote since last time. The position is stored with the
    items, so a crash neither loses nor repeats anything. The first time, only what is
    newer than `since` (epoch) is read, or only the latest answer when it is None: an old
    conversation holds hundreds of questions nobody marked as answered."""
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")    # the widget and the hook both read this
    key = "brain:cursor:" + session_id
    size = os.path.getsize(path)
    stored = get_meta(conn, key)
    if stored is None or int(stored) > size:
        found, end = [], None
        for at, line in transcripts.lines_from_end(path, 64 * 1024 * 1024):
            if end is None:
                end = at + len(line) + 1
            got = _answers(line)
            if got and since is not None and got[0][0] < since:
                break
            found += reversed(got)
            if got and since is None:
                break
        for at, text in reversed(found):
            read_answer(conn, text, at, session_id, names)
        set_meta(conn, key, min(end or 0, size))
        return
    at = int(stored)
    if size == at:
        return
    with open(path, "rb") as f:
        f.seek(at)
        for line in f:
            if not line.endswith(b"\n"):
                break              # still being written
            at += len(line)
            for when, text in _answers(line):
                read_answer(conn, text, when, session_id, names)
    set_meta(conn, key, at)


def agent_question(conn, text, whole, session_id, agent, cwd, names, at=None, ended=False):
    """The question another agent ends on. Its marks are ignored: only the floor manager
    closes a question with a line. `ended`: its turn just ended, so this is a new asking
    and not an old answer read again."""
    last = conn.execute("SELECT * FROM brain_items WHERE session_id=? AND kind='question'"
                        " ORDER BY num DESC LIMIT 1", (session_id,)).fetchone()
    if last and last["text"] == " ".join(text.split())[:TEXT_MAX] \
            and (at <= max(last["last_asked"], last["closed"] or 0) if at
                 else not (ended and last["state"] == "closed")):
        if last["state"] == "open" and not last["detail"]:     # noted before contexts were kept
            conn.execute("UPDATE brain_items SET detail=? WHERE num=?",
                         (context(whole, text), last["num"]))
        if last["state"] == "open" and not last["before"] and whole:
            got = lines_before(whole, last["detail"] or context(whole, text))
            if got:
                conn.execute("UPDATE brain_items SET before=? WHERE num=?",
                             (json.dumps(got, ensure_ascii=False), last["num"]))
        if ended:                  # so that the answer to the asking before cannot close it
            conn.execute("UPDATE brain_items SET last_asked=? WHERE num=? AND state='open'",
                         (time.time(), last["num"]))
        return last["num"]         # the same answer, seen again
    why = context(whole, text)
    return add(conn, "question", text, "agent", at, session_id, agent, cwd,
               detail=why, refs=resolve_refs(text, whole or text, names),
               before=lines_before(whole, why))


def pr_facts(conn, states, names):
    """Close the questions a checked fact settles. `states` is {(repo, number):
    'OPEN'|'MERGED'|'CLOSED'} as GitHub answered; an unknown one settles nothing."""
    done = []
    for r in conn.execute("SELECT * FROM brain_items WHERE state='open' AND"
                          " kind='question' AND refs!='[]'").fetchall():
        refs = json.loads(r["refs"])
        seen = [states.get((repo, n)) if repo else None for repo, n in refs]
        if all(s in ("MERGED", "CLOSED") for s in seen) and only_merges(r["text"], names):
            word = {"MERGED": "fusionnée", "CLOSED": "fermée sans fusion"}
            answer = ", ".join("%s #%d %s" % (repo.split("/")[1], n, word[s])
                               for (repo, n), s in zip(refs, seen))
            if close(conn, r["num"], "pr", answer):
                done.append(r["num"])
    return done


# ---------------------------------------------------------------- relayed questions
# « réponds au Chef Jardin dans sa fenêtre … », « tape « go » dans la fenêtre Chef Jardin … »:
# the question itself waits in that agent's window, so the copy is not shown twice.
_RELAY = re.compile(r"""
    ^(?:puis\s+|alors\s+)?(?:
      r[ée]ponds\s+(?:aux\s+|au\s+|à\s+la\s+|à\s+l['’]|à\s+)(?P<b>[^?:]+?)\s+dans\s+sa\s+fen[êe]tre\b
    | (?:tape|écris|ecris|entre|mets|clique|r[ée]ponds)\b[^?:]{0,40}?\bdans\s+la\s+fen[êe]tre\s+
      (?:du\s+|de\s+la\s+|de\s+l['’]|des\s+|de\s+|d['’])?(?P<a>.+))""", re.IGNORECASE | re.VERBOSE)
_ME = re.compile(r"\b(?:je|on|nous|me|moi)\b|\b[jm]['’]", re.IGNORECASE)
SAID = "brain:said:"         # + an agent's name: when its last turn ended
SHOWN = "brain:shown:"       # + a number: reopened by hand, shown from then on
RELAY_SECS = 86400           # hidden this long at most, in case that agent never comes back


def name_key(name):
    """A name compared without case, accents or signs: 'chef strategie'."""
    plain = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", plain.lower()))


def relay_target(text, names):
    """The name, among `names` (keys of name_key), whose window this question sends the
    operator to; None when it asks the operator something. Only an order to the operator,
    from its first word: « réponds au X dans sa fenêtre », « tape « go » dans la fenêtre X ».
    A question mark, or the floor manager speaking of itself (je, j', on, nous, me, m',
    moi), anywhere,
    makes it a question of its own: hiding a real question is the worse mistake."""
    text = _unmarked(text)
    m = _RELAY.match(text)
    if not m or "?" in text or _ME.search(text):
        return None
    if m.group("b") is not None:
        key = name_key(m.group("b"))
        return key if key in names else None
    words = name_key(m.group("a")).split()
    found = [n for n in names if n and words[:len(n.split())] == n.split()]
    return max(found, key=len) if found else None


def agent_names(conn):
    """The keys of the agents known here: those that asked something, or ended a turn."""
    got = {name_key(r[0]) for r in conn.execute(
        "SELECT DISTINCT agent FROM brain_items WHERE origin='agent' AND agent IS NOT NULL")}
    got |= {r[0][len(SAID):] for r in conn.execute(
        "SELECT key FROM meta WHERE key LIKE ?", (SAID + "%",))}
    return got - {""}


def relays(conn, now=None):
    """{num: agent key} of the open questions of the floor manager that only send the
    operator to another agent's window. With `now`, only those to hide: asked less than
    RELAY_SECS ago, and not reopened by hand."""
    names = agent_names(conn)
    shown = {r[0][len(SHOWN):] for r in conn.execute(
        "SELECT key FROM meta WHERE key LIKE ?", (SHOWN + "%",))}
    out = {}
    for r in conn.execute("SELECT num, text, last_asked FROM brain_items WHERE state='open'"
                          " AND kind='question' AND origin='orchestrateur'"):
        if str(r["num"]) in shown or now and now - r["last_asked"] > RELAY_SECS:
            continue
        who = relay_target(r["text"], names)
        if who:
            out[r["num"]] = who
    return out


VERIFY_SECS = 14 * 86400      # how long a replaced question stays in « À vérifier »
LAST = "brain:last:"         # + a session: the number its last ÉTAT line asked


def replaced(conn, session_id, keep, said, typed=0, at=None):
    """Close the question an agent asked at the end of its turn before, when its new ÉTAT
    line no longer asks it. An agent waits for one thing at a time (team.md: « the one
    thing you need from the operator »). Only once the operator wrote in that window since
    it was asked (`typed`, epoch): then another question, or a FINI, means it was answered.
    Never answered, it stays open, even when a second question follows: a Chef often asks
    two real decisions in a row. A PAUSE never closes it.
    `keep` is the number of the question it ends on now, None for FINI or PAUSE. Only that
    one question: older ones it left open, and the floor manager's, are not touched; one
    reopened by hand stays open. The answer says what replaced it. The numbers closed."""
    if not session_id or not said:
        return []
    prev = get_meta(conn, LAST + session_id)
    row = prev and conn.execute(
        "SELECT num, last_asked FROM brain_items WHERE num=? AND state='open' AND"
        " kind='question' AND origin='agent' AND session_id=?",
        (int(prev), session_id)).fetchone()
    if keep:
        set_meta(conn, LAST + session_id, keep)
    if not row or row["num"] == keep or get_meta(conn, SHOWN + str(row["num"])):
        return []
    if not (typed and typed > row["last_asked"]):
        return []              # never answered: it stays open, whatever comes next
    if conn.execute("SELECT 1 FROM brain_items WHERE session_id=? AND num!=? AND"
                    " kind='question' AND state='closed' AND closed>=? AND"
                    " COALESCE(closed_by, '') != 'remplacee' LIMIT 1",
                    (session_id, row["num"], row["last_asked"])).fetchone():
        return []              # what was written since answered another question of it
    if keep:
        why = "Tu as écrit dans sa fenêtre, puis l'agent a posé Q%d" % keep
    elif said[0] == "fini":
        why = "Tu as écrit dans sa fenêtre, puis l'agent a terminé : %s" % said[1]
        set_meta(conn, LAST + session_id, "")
    else:
        return []
    return [row["num"]] if close(conn, row["num"], "remplacee", why, at) else []


def agent_said(conn, name, at=None):
    """Note that this agent ended a turn."""
    key = name_key(name)
    if key:
        set_meta(conn, SAID + key, repr(at or time.time()))


def settle_relays(conn, now=None):
    """Close each relayed question its agent has settled since it was asked: one of that
    agent's questions closed, or it ended a turn (the operator answered in its window, or it
    had nothing open and went on). The numbers closed. One shown again after RELAY_SECS
    closes the same way, at that agent's next turn."""
    done = []
    for num, who in relays(conn).items():
        asked = conn.execute("SELECT last_asked FROM brain_items WHERE num=?",
                             (num,)).fetchone()[0]
        closed = [r["closed"] for r in conn.execute(
            "SELECT agent, closed FROM brain_items WHERE origin='agent' AND"
            " kind='question' AND state='closed' AND closed>?", (asked,))
            if name_key(r["agent"]) == who]
        said = get_meta(conn, SAID + who)
        when = min(closed) if closed else float(said) if said and float(said) > asked else None
        if when is not None and close(conn, num, "relais", "Réglé dans sa fenêtre", when):
            done.append(num)
    return done


# ---------------------------------------------------------------- reading the list
def items(conn, now=None):
    """Everything the widget and the hook show: open questions of the floor manager in
    order (asked last first, the old ones at the end), the rest by kind."""
    now = now or time.time()
    out = {"questions": [], "autres": [], "blocages": [], "echeances": [], "plus_tard": [],
           "decisions": [], "a_verifier": []}
    hidden = relays(conn, now)     # they wait in another agent's window
    for r in conn.execute("SELECT * FROM brain_items WHERE state='open'"
                          " ORDER BY last_asked DESC, num DESC"):
        if r["num"] in hidden:
            continue
        x = dict(r, refs=json.loads(r["refs"]), old=now - r["last_asked"] > OLD_SECS,
                 before=_before(r["before"]))
        if postponed(x["remind"], now):
            out["plus_tard"].append(x)
        elif x["kind"] == "question":
            out["questions" if x["origin"] == "orchestrateur" else "autres"].append(x)
        else:
            out["blocages" if x["kind"] == "blocage" else "echeances"].append(x)
    for k in ("questions", "autres"):      # back from a postponement first, old ones last
        out[k].sort(key=lambda x: (not x["remind"], x["old"], -x["last_asked"]))
    out["echeances"].sort(key=lambda x: (x["due"] is None, x["due"] or ""))
    out["plus_tard"].sort(key=lambda x: x["remind"])
    out["decisions"] = [dict(r, refs=json.loads(r["refs"])) for r in conn.execute(
        "SELECT * FROM brain_items WHERE state='closed'"
        " AND COALESCE(closed_by, '') NOT IN ('relais', 'remplacee')"
        " ORDER BY closed DESC LIMIT 100")]
    out["a_verifier"] = [dict(r, refs=json.loads(r["refs"])) for r in conn.execute(   # one click reopens
        "SELECT * FROM brain_items WHERE state='closed' AND closed_by='remplacee' AND closed>?"
        " ORDER BY closed DESC LIMIT 50", (now - VERIFY_SECS,))]
    return out


def _before(stored):
    """The stored lines before a question, as a list: [] when there are none or they do not read."""
    try:
        got = json.loads(stored) if stored else []
    except ValueError:
        return []
    return [str(x) for x in got][:BEFORE_LINES] if isinstance(got, list) else []


def _short(text, n):
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def brief(conn, now=None):
    """The text hook.py gives the floor manager: at most five questions, at the top of its
    context. '' when nothing is open."""
    got = items(conn, now)
    qs = got["questions"]
    if not qs and not got["blocages"]:
        return ""
    how = ("Quand l'opérateur répond, écris avant ta ligne ÉTAT : « RÉPONDU : Q12 | sa réponse » "
           "ou « REPORTÉ : Q12 | AAAA-MM-JJ ». Sans cette ligne, la question reste ouverte.")
    lines = ["[Second brain] %d question%s de ta part attend%s l'opérateur :" % (
        len(qs), *(("s", "ent") if len(qs) > 1 else ("", "")))]
    lines += ["- Q%d : %s" % (x["num"], _short(x["text"], 160))
              for x in qs[:FRONT]]
    more = []
    if len(qs) > FRONT:
        more.append("%d autres questions" % (len(qs) - FRONT))
    for k, one in (("blocages", "blocage(s)"), ("autres", "question(s) d'autres agents"),
                   ("plus_tard", "élément(s) reporté(s)")):
        if got[k]:
            more.append("%d %s" % (len(got[k]), one))
    if more:
        lines.append("Aussi en attente : %s. Liste : agent.py questions" % ", ".join(more))
    return "\n".join(lines + [how])


# ---------------------------------------------------------------- a yes or a no that quotes
# The forms of reply.compose (French) and of the prompt bar (English), as the whole message:
# one with a precision, or with anything else around it, is left to whoever reads it.
_QUOTED = re.compile(r'(?:(?P<en>Yes|No),\s+to\s+your\s+question(?:\s+Q(?P<n>\d+))?\s*:\s*"(?P<q>.+)"'
                     r"|(?P<fr>Oui|Non),\s+à\s+ta\s+question(?:\s+Q(?P<n2>\d+))?\s*:\s*"
                     r"«(?P<q2>.+)»)\s*\.?", re.DOTALL)


def _unmarked(text):
    """A question without the bold, underline and code signs, on single spaces: the prompt
    bar quotes the ÉTAT line as written, the list keeps it without them."""
    return " ".join(transcripts.plain(text).replace("**", "").replace("__", "")
                    .replace("`", "").split())


def close_quoted(conn, message, session_id, at):
    """Close the question this message, sent at `at`, answers by quoting it. Only an open
    question of the same session, with exactly that text, asked before the message, and only
    when there is one; a Qnn, when there is one, must be its number. The number closed,
    else None."""
    m = _QUOTED.fullmatch(tree._compose(str(message or "")).strip())
    if not m or not session_id:
        return None
    text = _unmarked(m.group("q") or m.group("q2"))
    said = m.group("n") or m.group("n2")
    found = [r["num"] for r in conn.execute(
        "SELECT num, text FROM brain_items WHERE state='open' AND kind='question'"
        " AND session_id=? AND last_asked<=?", (session_id, at))
        if _unmarked(r["text"]) == text]
    if len(found) != 1 or said and int(said) != found[0]:
        return None
    answer = m.group("en") or m.group("fr")
    return found[0] if close(conn, found[0], "reponse", answer, at) else None


BAR = "nexa-prompt-bar"      # its buttons submit the operator's click
TYPED_MAX = 16 * 1024 * 1024  # how far back the first reading of a conversation goes


def _typed(line):
    """(epoch, text) of a message of the operator, else None. The conversation says where
    each prompt comes from, the hook's input does not: only what was typed, or clicked in
    the prompt bar, counts. A message of another session, a notification, a scheduled
    prompt, and anything that says nothing about its origin do not."""
    try:
        o = json.loads(line.decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        return None
    if not isinstance(o, dict) or o.get("isSidechain") or o.get("isMeta"):
        return None
    a = o.get("attachment")
    if o.get("type") == "user" and isinstance(o.get("message"), dict):
        origin, text = o.get("origin"), o["message"].get("content")
    elif o.get("type") == "attachment" and isinstance(a, dict) \
            and a.get("type") == "queued_command" and not a.get("isMeta") \
            and a.get("commandMode") == "prompt":             # typed while the agent worked
        origin, text = a.get("origin"), a.get("prompt")
    else:
        return None
    if not isinstance(origin, dict) or not (origin.get("kind") == "human" or (
            origin.get("kind") == "plugin" and origin.get("name") == BAR
            and origin.get("asUser") is True)):
        return None
    if isinstance(text, list):                                # with an image, say
        if any(not isinstance(b, dict) or b.get("type") == "tool_result" for b in text):
            return None
        text = "\n".join(str(b.get("text") or "") for b in text if b.get("type") == "text")
    at = transcripts._epoch(o.get("timestamp"))
    return (at, text) if at and isinstance(text, str) else None


def read_typed(conn, session_id, path):
    """Close what the operator answered by quoting, from what the conversation holds since
    last time. Each message is read once, so a question reopened by hand stays open."""
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    key = "brain:quoted:" + session_id
    size = os.path.getsize(path)
    stored = get_meta(conn, key)
    at = int(stored) if stored is not None and int(stored) <= size else max(0, size - TYPED_MAX)
    with open(path, "rb") as f:
        f.seek(at)
        for line in f:
            if not line.endswith(b"\n"):
                break              # still being written
            at += len(line)
            got = _typed(line) if b"question" in line else None
            if got:
                close_quoted(conn, got[1], session_id, got[0])
    set_meta(conn, key, at)


# ---------------------------------------------------------------- called by hook.py
def on_hook(event, session_id, cwd, transcript, last_message=None, source=None):
    """What one hook event does here, before and without the server. Returns the text to
    add to the context, '' for none. Only the floor manager is told anything."""
    if event not in ("SessionStart", "UserPromptSubmit", "Stop"):
        return ""
    cfg = config()
    with connect(timeout=1) as conn:
        boss = get_meta(conn, "manager")
        names = aliases(cfg)
        # before the question this turn ends on is noted: asked again, it is open again
        if event != "SessionStart" and session_id and transcript and os.path.isfile(transcript):
            try:
                read_typed(conn, session_id, transcript)
                conn.commit()
            except Exception:          # what follows must run all the same
                conn.rollback()        # and the same messages are read next time
        if session_id == boss:
            if transcript and os.path.isfile(transcript):
                scan(conn, session_id, transcript, names)
            settle_relays(conn)
            if event == "SessionStart" and source in (None, "startup", "resume", "compact"):
                return brief(conn)
            return ""
        if event == "Stop" and not excluded(cwd, cfg):
            text = last_message or transcripts.facts(transcript)["text"]
            said = tree.declared(text)
            row = None
            with contextlib.suppress(sqlite3.Error):     # no office tables yet
                row = conn.execute("SELECT name FROM spawns WHERE session_id=?",
                                   (session_id,)).fetchone()
            name = (row and row["name"]) or transcripts.title(transcript)
            if said:
                keep = agent_question(conn, said[1], text, session_id, name, cwd, names,
                                      ended=True) if said[0] == "question" else None
                replaced(conn, session_id, keep, said, transcripts.typed_at(transcript)
                         if transcript and os.path.isfile(transcript) else 0)
            agent_said(conn, name)
        settle_relays(conn)
    return ""


# ---------------------------------------------------------------- backup
def backup(source, folder, keep=KEEP_BACKUPS, today=None):
    """One copy of a live database per day with SQLite's own backup, checked before it
    gets its name; the `keep` newest stay. Its path, or None when today's exists."""
    today = today or datetime.date.today().isoformat()
    target = os.path.join(folder, "office-%s.db" % today)
    if os.path.exists(target):
        return None
    os.makedirs(folder, exist_ok=True)
    part = target + ".part"
    with contextlib.suppress(FileNotFoundError):
        os.remove(part)
    uri = "file:%s?mode=ro" % os.path.abspath(source).replace("\\", "/").replace(
        "%", "%25").replace("?", "%3f").replace("#", "%23")
    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=10)) as src, \
            contextlib.closing(sqlite3.connect(part)) as dst:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("the copy did not pass quick_check")
    os.replace(part, target)
    copies = sorted(f for f in os.listdir(folder)
                    if re.fullmatch(r"office-\d{4}-\d{2}-\d{2}\.db", f))
    for f in copies[:-keep]:
        os.remove(os.path.join(folder, f))
    return target


def backup_if_due(cfg=None):
    """The daily copy, when second_brain.json names a "backup_dir"."""
    cfg = config() if cfg is None else cfg
    folder = cfg.get("backup_dir")
    if not folder:
        return None
    return backup(cfg.get("backup_db") or DB_PATH, folder)


def take_over(conn, old):
    """Copy the items of another office.db into this one, only when this one has none."""
    if conn.execute("SELECT 1 FROM brain_items LIMIT 1").fetchone():
        raise ValueError("cette base contient déjà des éléments : rien n'est copié")
    with contextlib.closing(sqlite3.connect(old)) as src:
        src.row_factory = sqlite3.Row
        for table in ("brain_items", "brain_pr_wait"):
            for r in src.execute("SELECT * FROM " + table).fetchall():
                conn.execute("INSERT INTO %s (%s) VALUES (%s)" % (
                    table, ",".join(r.keys()), ",".join("?" * len(r.keys()))), tuple(r))
        for r in src.execute("SELECT * FROM meta WHERE key LIKE 'brain:%'").fetchall():
            set_meta(conn, r["key"], r["value"])
    return conn.execute("SELECT COUNT(*) FROM brain_items").fetchone()[0]


def main(argv):
    with contextlib.suppress(AttributeError):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cmd = argv[0] if argv else ""
    if cmd == "status":
        with connect() as conn:
            got = items(conn)
        for k, label in (("questions", "Questions de l'orchestrateur"),
                         ("autres", "Questions des autres agents"), ("blocages", "Blocages"),
                         ("echeances", "Échéances"), ("plus_tard", "Reportées")):
            print("%s : %d" % (label, len(got[k])))
            for x in got[k]:
                when = x["remind"] if k == "plus_tard" else x["due"]
                print("  Q%d %s%s" % (x["num"], x["text"], "  (%s)" % when if when else ""))
        return 0
    if cmd == "backup":
        print(backup_if_due() or "Copie du jour déjà faite, ou aucun backup_dir.")
        return 0
    if cmd == "import" and len(argv) == 2 and os.path.isfile(argv[1]):
        with connect() as conn:
            try:
                print("%d éléments repris." % take_over(conn, argv[1]))
            except ValueError as e:
                print(e)
                return 1
        return 0
    print(__doc__.strip())
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
