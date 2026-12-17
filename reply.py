"""reply.py: carry the operator's answer from the widget to the session that asked.

The text is typed into that session's own console, so it arrives as the operator's own
message. The console is reached by the process id of the session, never by the window in
front, and the clipboard is not used. Before Enter, the screen must show the empty prompt
of Claude Code, then exactly this text in it. A permission prompt or a startup warning has
no such prompt, so nothing can be typed there. A text the operator was writing is put back
as it was.

Nothing here starts by itself: no command and no route of The Office, and nothing is read
from a file to be sent. widget.py calls it after a click in its window, or after an answer
of the paired phone (phone.py), which needs its token. As for merging, a program running
under the same Windows account could type into a console without this file.
"""
import ctypes
import json
import re
import sys
import threading
import time
import unicodedata

import transcripts

SAY_MAX = 450                # characters of an answer
MESSAGE_MAX = 760            # Claude Code folds a longer paste, which could not be checked
RECEIPT_WAIT = 45            # seconds for the text to show up in the conversation
LOCK = threading.Lock()      # a process is attached to one console at a time


# ---------------------------------------------------------------- the words
def one_line(text):
    """Plain text on one line: no control character can leave the prompt."""
    text = " ".join(str(text or "").split())
    return "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co")
                   and ord(c) < 0x10000).strip()


def _fold(text):
    flat = unicodedata.normalize("NFD", str(text or "").casefold().replace("’", "'"))
    return "".join(c for c in flat if not unicodedata.combining(c))


_CHOICE = re.compile(r"\b(?:ou|or|quel(?:le)?s?|lequel|laquelle|lesquel(?:le)?s|combien|quoi|"
                     r"which|what)\b|qu'est-ce|que (?:veux|faut|dois|preferes|choisis)")
_OPEN = re.compile(r"(?:^|[,:;(]\s*)(?:(?:et|alors|donc|a|de|pour|avec|par|depuis|jusqu'a)\s+)?"
                   r"(?:comment|quand|qui|ou|pourquoi|how|when|who|where|why)\b|"
                   r"\b(?:comment|quand|qui|pourquoi)\s*\?")


def yes_no(question):
    """False only when the question clearly asks for a choice or for a piece of
    information. In doubt True: the field to write an answer is always there too."""
    text = _fold(question).replace("oui ou non", "").rstrip(" \"'»”)*_`.")
    last = re.split(r"[.!?]\s+", text)[-1].strip(" «\"'*_`")
    return not _CHOICE.search(last) and not _OPEN.search(last)


_RISK = re.compile(
    r"[$€]|\b(?:argent|pai(?:e|er|ements?)|paye\w*|payment\w*|factur\w*|rembours\w*|achat\w*|"
    r"achet\w*|prix|budget\w*|abonnement\w*|couts?|coute\w*|euros?|cad|usd|"
    r"supprim\w*|suppression\w*|effac\w*|ecras\w*|detrui\w*|vide[rs]?|delet\w*|remov\w*|reset|"
    r"purge\w*|client\w*|prospect\w*|courriel\w*|e-?mails?|sms|envo[iy]\w*|relanc\w*|send\w*|sent|"
    r"publi\w*|post(?:e|er|s|ons)?|diffus\w*|deplo\w*|en ligne|push\w*|pousse\w*|"
    r"fusion\w*|merg\w*|dns|prod|production)\b")


def risky(*texts):
    """Does it talk about money, deleting, sending to someone, publishing or merging?"""
    return any(_RISK.search(_fold(t)) for t in texts)


KIND = {"blocage": "le blocage", "echeance": "l'échéance", "rencontre": "la rencontre"}


def compose(how, item, text, numbered):
    """The message. It always quotes what it answers, so a yes cannot serve for anything
    else. `how` is oui, non, texte or fait."""
    text = one_line(text)
    ref = " Q%d" % item["num"] if numbered else ""
    room = MESSAGE_MAX - len(text) - 70
    quoted = one_line(item["text"])
    quoted = "« %s »" % (quoted if len(quoted) <= room else quoted[:room - 1].rstrip() + "…")
    if how == "fait":
        what = "pour ta question%s : %s" % (ref, quoted) if item["kind"] == "question" \
            else "%s%s : %s" % (KIND[item["kind"]], ref, quoted)
        return "C'est fait, %s.%s" % (what, " Commentaire : " + text if text else "")
    if how == "texte":
        return "Ma réponse à ta question%s : %s. Réponse : %s" % (ref, quoted, text)
    return "%s, à ta question%s : %s.%s" % ({"oui": "Oui", "non": "Non"}[how], ref, quoted,
                                            " Précision : " + text if text else "")


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def received(path, offset, message):
    """Does the conversation, after `offset`, hold this message from the operator?"""
    want = _bare(message)
    with open(path, "rb") as f:
        f.seek(offset)
        for line in f:
            if b'"user"' not in line and b'"queued_command"' not in line:
                continue
            try:
                o = json.loads(line.decode("utf-8", "replace"))
            except (ValueError, RecursionError):
                continue
            if isinstance(o, dict) and o.get("type") in ("user", "attachment") \
                    and not o.get("isSidechain") \
                    and any(want in _bare(s) for s in _strings(
                        o.get("message") or o.get("attachment"))):
                return True
    return False


# ---------------------------------------------------------------- the screen
def _bare(text):
    return re.sub(r"\s+", "", transcripts.plain(str(text)))


_RULE = re.compile("─{10}")
# The sign in front of the prompt: ❯, or > in a plain Windows console. The space after it
# does not break, unlike the one after the same sign in a menu or a permission.
_SIGN = re.compile("[❯>]\xa0")


def prompt_box(lines, x, y):
    """(text before the cursor, text after it, cursor at the start) of the prompt of Claude
    Code around the cursor, or None when the screen shows anything else there. Spaces are
    left out: the prompt wraps its lines."""
    if not 0 <= y < len(lines):
        return None
    top = y
    while top >= 0 and not _RULE.search(lines[top]):
        top -= 1
    end = y
    while end < len(lines) and not _RULE.search(lines[end]):
        end += 1
    if top < 0 or end >= len(lines) or not (top < y < end) \
            or not _SIGN.match(lines[top + 1]):
        return None
    rows = [" " + ln[1:] if i == 0 else ln for i, ln in enumerate(lines[top + 1:end])]
    at = y - top - 1
    return (_bare("".join(rows[:at]) + rows[at][:x]), _bare(rows[at][x:] + "".join(rows[at + 1:])),
            at == 0 and x <= 2)


# The line under the prompt that names the main conversation while another one is shown.
_NOT_MAIN = re.compile(r"\s*[❯>]?\s*(?:[(\[] [)\]]|[○◯⚪☐])\s+main(?!\S)")


# The main conversation in the list under the prompt, whichever one is shown.
_MAIN = re.compile(r"\s*[❯>]?\s*(?:[●◉⏺]|[(\[][^)\]][)\]]|[○◯⚪☐])\s+main(?!\S)")
_AT = re.compile("[❯>] ")                   # a plain space, unlike the prompt


def in_list(lines, x, y):
    """Is the cursor in the list of conversations under the prompt? It stays there after
    one is chosen, and the prompt cannot be read until it comes back."""
    if x or not 0 <= y < len(lines) or not _AT.match(lines[y]):
        return False
    rule = y
    while rule >= 0 and not _RULE.search(lines[rule]):
        rule -= 1
    return prompt_box(lines, 0, rule - 1) is not None \
        and any(_MAIN.match(ln) for ln in lines[rule + 1:])


def elsewhere(lines, x, y):
    """Does the window show the conversation of one of the session's own agents? Its prompt
    looks the same, but what is typed there goes to that agent."""
    if in_list(lines, x, y):
        while not _RULE.search(lines[y]):
            y -= 1
        return any(_NOT_MAIN.match(ln) for ln in lines[y + 1:])
    box = prompt_box(lines, x, y)
    return bool(box) and (box[2] and box[1].startswith("Message@")
                          or any(_NOT_MAIN.match(ln) for ln in lines[y + 1:]))


def _name(lines, x, y):
    """What is written in the rule above the prompt: the conversation that is shown."""
    while y >= 0 and not _RULE.search(lines[y]):
        y -= 1
    return lines[y].strip("─ ") if y >= 0 else ""


def type_into(con, message, still_good, pause=time.sleep):
    """Type `message` at the prompt of an open console and press Enter. Returns "sent", or
    why not: "busy" (no prompt on the screen), "elsewhere" (it shows one of the session's
    agents), "draft" (the operator is writing there),
    "changed" (`still_good` said no), "mixed" (something else was typed at the same moment:
    both texts stay there, not sent) or "stuck" (the text may be in the window, not sent)."""
    want = _bare(message)
    seen = con.read()
    if in_list(*seen):
        if elsewhere(*seen):
            return "elsewhere"
        if not still_good():
            return "changed"
        seen = con.read()                  # nothing between this look and the key
        if not in_list(*seen):
            return "busy"                  # it moved, or a permission opened: no key
        if elsewhere(*seen):
            return "elsewhere"
        con.write("\x1b", 27)              # back to the prompt, whose text does not change
        pause(0.3)
    box = _steady(con, pause)
    seen = _readable(con, pause)
    if not box or not seen:
        return "busy"
    if elsewhere(*seen):
        return "elsewhere"
    name = _name(*seen)
    there = box[0] == want and not box[1]  # this very answer, left by an earlier try
    if not box[2] and not there:
        return "draft"
    if not still_good():
        return "changed"
    if not there:
        con.write("\x1b[200~" + message + "\x1b[201~")

    def wait(test):
        for _ in range(50):
            pause(0.1)
            got = prompt_box(*con.read())
            if got and test(got):
                return got
        return None

    def undo(why):
        """Take back exactly what was typed. The cursor is right after it."""
        con.write("\b" * len(message), 8)
        return why if wait(lambda b: b[2]) else "stuck"

    box = wait(lambda b: b[0] == want)
    if not box:
        got = _steady(con, pause)
        if got and got[2] and want not in got[1]:
            return "busy"                  # nothing arrived
        return "mixed" if got and want in got[0] + got[1] else "stuck"
    if box[1]:                             # a real draft; a suggestion would have gone
        return undo("draft")
    if not still_good():
        return undo("changed")
    _steady(con, pause)
    seen = _readable(con, pause)           # one reading for every check, just before Enter
    if not seen:
        return "stuck"
    last = prompt_box(*seen)
    if last[0] != want or last[1]:
        return "mixed"                     # the operator typed just now: leave it all
    if elsewhere(*seen) or _name(*seen) != name:
        return undo("elsewhere")
    con.write("\r", 13)
    return "sent" if _left(con, want, pause) else "stuck"


def _steady(con, pause):
    """The prompt once two readings in a row agree: one alone may fall in the middle of a
    redraw, with the cursor elsewhere."""
    old = prompt_box(*con.read())
    for _ in range(20):
        pause(0.05)
        got = prompt_box(*con.read())
        if got == old:
            break
        old = got
    return got


def _readable(con, pause):
    """The whole screen, once its prompt can be read; None when it never can."""
    for _ in range(20):
        seen = con.read()
        if prompt_box(*seen):
            return seen
        pause(0.05)
    return None


def _left(con, want, pause):
    for _ in range(30):
        pause(0.1)
        got = prompt_box(*con.read())
        if not got or got[0] != want:
            return True
    return False


if sys.platform == "win32":
    from ctypes import wintypes as _w
    _k = ctypes.WinDLL("kernel32", use_last_error=True)

    class _Coord(ctypes.Structure):
        _fields_ = [("X", _w.SHORT), ("Y", _w.SHORT)]

    class _Info(ctypes.Structure):
        _fields_ = [("size", _Coord), ("cursor", _Coord), ("attr", _w.WORD),
                    ("window", _w.SHORT * 4), ("most", _Coord)]

    class _Key(ctypes.Structure):
        _fields_ = [("down", _w.BOOL), ("repeat", _w.WORD), ("vk", _w.WORD),
                    ("scan", _w.WORD), ("char", _w.WCHAR), ("state", _w.DWORD)]

    class _Record(ctypes.Structure):
        _fields_ = [("type", _w.WORD), ("key", _Key)]

    _k.CreateFileW.restype = _w.HANDLE
    _k.CreateFileW.argtypes = (_w.LPCWSTR, _w.DWORD, _w.DWORD, _w.LPVOID, _w.DWORD, _w.DWORD,
                               _w.HANDLE)
    _k.CloseHandle.argtypes = (_w.HANDLE,)
    _k.GetConsoleScreenBufferInfo.argtypes = (_w.HANDLE, ctypes.POINTER(_Info))
    _k.ReadConsoleOutputCharacterW.argtypes = (_w.HANDLE, _w.LPWSTR, _w.DWORD, _Coord,
                                               ctypes.POINTER(_w.DWORD))
    _k.WriteConsoleInputW.argtypes = (_w.HANDLE, ctypes.POINTER(_Record), _w.DWORD,
                                      ctypes.POINTER(_w.DWORD))


class Console:
    """The console of one process, for the time of a `with`. Raises OSError."""

    def __init__(self, pid):
        self.pid = int(pid)

    def __enter__(self):
        LOCK.acquire()
        self.handles = []
        _k.FreeConsole()
        if not _k.AttachConsole(self.pid):
            LOCK.release()
            raise OSError("console introuvable")
        try:
            for name in ("CONOUT$", "CONIN$"):
                h = _k.CreateFileW(name, 0xC0000000, 3, None, 3, 0, None)
                if h in (None, _w.HANDLE(-1).value):
                    raise OSError("console illisible")
                self.handles.append(h)
        except OSError:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        for h in self.handles:
            _k.CloseHandle(h)
        _k.FreeConsole()
        LOCK.release()

    def read(self):
        """(lines around the cursor, cursor column, its line among them)"""
        info, n = _Info(), _w.DWORD()
        if not _k.GetConsoleScreenBufferInfo(self.handles[0], ctypes.byref(info)):
            raise OSError("console illisible")
        first, lines = max(0, info.cursor.Y - 30), []
        for y in range(first, min(info.size.Y, info.cursor.Y + 31)):
            b = ctypes.create_unicode_buffer(info.size.X + 1)
            _k.ReadConsoleOutputCharacterW(self.handles[0], b, info.size.X, _Coord(0, y),
                                           ctypes.byref(n))
            lines.append(b.value)
        return lines, info.cursor.X, info.cursor.Y - first

    def write(self, text, vk=0):
        records, n = (_Record * (2 * len(text)))(), _w.DWORD()
        for i, c in enumerate(text):
            for up in (0, 1):
                records[2 * i + up].type = 1
                records[2 * i + up].key = _Key(not up, 1, vk, 0x1C if vk == 13 else 0, c, 0)
        if not _k.WriteConsoleInputW(self.handles[1], records, len(records), ctypes.byref(n)) \
                or n.value != len(records):
            raise OSError("la console n'a pas pris le texte")


def send(pid, message, still_good):
    with Console(pid) as con:
        return type_into(con, message, still_good)
