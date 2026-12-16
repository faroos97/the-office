"""prs.py: the open pull requests as the widget shows them. Read only.

Every title, description and check name comes from GitHub and is untrusted text: it is
only ever shown, never interpreted. Links are built here from the repository and the
number, so a description cannot bring its own address. Nothing here can merge anything.
Standard library only; `gh` must be logged in.
"""
import datetime
import fnmatch
import json
import re
import subprocess
import unicodedata

import transcripts

FIELDS = ("number,title,isDraft,mergeable,mergeStateStatus,headRefOid,headRefName,"
          "baseRefName,createdAt,updatedAt,state,statusCheckRollup,reviewDecision,"
          "latestReviews,changedFiles,body")
STALE_SECS = 300             # older than this, a pull request cannot be merged from here
UNSORTED = "non-classe"
_HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+")


def gh(args, timeout=40):
    """(exit code, stdout, stderr) of one gh command, never through a shell."""
    r = subprocess.run(["gh"] + args, capture_output=True, timeout=timeout,
                       stdin=subprocess.DEVNULL, creationflags=_HIDDEN)
    return (r.returncode, r.stdout.decode("utf-8", "replace"),
            r.stderr.decode("utf-8", "replace"))


def valid(repo, number):
    return isinstance(repo, str) and bool(_REPO.fullmatch(repo)) and type(number) is int \
        and 0 < number < 10 ** 7


def link(repo, number):
    if not valid(repo, number):
        raise ValueError("adresse de PR invalide")
    return "https://github.com/%s/pull/%d" % (repo, number)


def fetch_all(repo, run=gh):
    """The open pull requests of one repository, as gh gives them."""
    code, out, err = run(["pr", "list", "-R", repo, "--state", "open", "--limit", "100",
                          "--json", FIELDS + ",files"])
    if code:
        raise OSError(" ".join(err.split())[:200] or "gh a échoué")
    return json.loads(out)


def fetch_one(repo, number, run=gh):
    if not valid(repo, number):
        raise ValueError("PR invalide")
    code, out, err = run(["pr", "view", str(number), "-R", repo, "--json",
                          FIELDS + ",files"])
    if code:
        raise OSError(" ".join(err.split())[:200] or "gh a échoué")
    return json.loads(out)


# ---------------------------------------------------------------- checks
def checks(rollup):
    """{"state": ok|ko|run|none, "passed", "failed": [names], "running": [names], "names"}.
    Only the latest run of each check counts. No check, or only skipped ones, is `none`:
    nothing was tested."""
    last = {}
    for c in rollup or []:
        if not isinstance(c, dict):
            continue
        name = clean(c.get("name") or c.get("context") or "?", 80)
        key = (str(c.get("workflowName") or ""), name)
        at = str(c.get("startedAt") or "")
        if key in last and last[key][0] > at:
            continue
        if "state" in c and "status" not in c:
            s = str(c["state"]).upper()
            got = "ok" if s == "SUCCESS" else "run" if s in ("PENDING", "EXPECTED") else "ko"
        elif str(c.get("status")).upper() != "COMPLETED":
            got = "run"
        else:
            s = str(c.get("conclusion")).upper()
            got = "ok" if s == "SUCCESS" else "skip" if s in ("SKIPPED", "NEUTRAL") else "ko"
        last[key] = (at, name, got)
    by = {g: [n for _, n, x in last.values() if x == g] for g in ("ok", "ko", "run", "skip")}
    state = "ko" if by["ko"] else "run" if by["run"] else "ok" if by["ok"] else "none"
    return {"state": state, "passed": len(by["ok"]), "names": by["ok"], "failed": by["ko"],
            "running": by["run"]}


_SECRETS = re.compile(r"secret|gitleaks|trufflehog", re.IGNORECASE)
_CODE_SCAN = re.compile(r"codeql|semgrep|bandit|\bsast\b|snyk|trivy|security|s[ée]curit[ée]",
                        re.IGNORECASE)


def security(raw, ci):
    """What proves anything about security: an approving review of this very commit, or a
    scan that passed on it. `verified` stays False without one; a scan for secrets alone
    says nothing about the rest of the code."""
    proofs, verified = [], False
    for r in raw.get("latestReviews") or []:
        if not isinstance(r, dict) or r.get("state") != "APPROVED":
            continue
        oid = (r.get("commit") or {}).get("oid") if isinstance(r.get("commit"), dict) else None
        who = str((r.get("author") or {}).get("login") or "?")
        if oid and oid == raw.get("headRefOid"):
            proofs.append("Revue approuvée par %s sur cette version" % who)
            verified = True
        else:
            proofs.append("Revue de %s sur une version plus ancienne ou inconnue : elle ne"
                          " compte pas" % who)
    for n in ci["names"]:
        if _SECRETS.search(n):
            proofs.append("Scan de secrets réussi (%s) : il ne vérifie pas le reste du code" % n)
        elif _CODE_SCAN.search(n):
            proofs.append("Analyse de sécurité réussie (%s)" % n)
            verified = True
    return {"verified": verified, "proofs": proofs}


# ---------------------------------------------------------------- the description
_FOOTER = re.compile(r"generated with|claude\.ai/code|^co-authored-by|^claude-session", re.I)
_HEADS = (
    ("why", re.compile(r"why|pourquoi|probl|context|contexte|cause|r[èe]gle|fixes", re.I)),
    ("tested", re.compile(r"test|verif|v[ée]rif|essai|preuve|proof|check", re.I)),
    ("after", re.compile(r"after|apr[èe]s|reste|todo|next|suite|not done|limit", re.I)),
    ("what", re.compile(r"what|quoi|summary|r[ée]sum|change|contenu|ce qu", re.I)),
)


def clean(text, size=200):
    """One line of untrusted text: no line break, control or invisible direction mark, so
    it cannot imitate another line of a confirmation."""
    text = " ".join(str(text or "").split())
    return transcripts.plain("".join(
        c for c in text if unicodedata.category(c) not in ("Cc", "Cf")))[:size]


def _flat(text, size):
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\*\*|__|`", "", text)
    lines = []
    for ln in text.split("\n"):
        ln = re.sub(r"^\s*(?:[-*+]\s+(?:\[[ xX]\]\s*)?)", "• ", ln.rstrip())
        if ln.strip() and not re.fullmatch(r"\s*[-|: ]+\s*", ln):
            lines.append(transcripts.plain(ln.strip()))
    out = "\n".join(lines)
    return out if len(out) <= size else out[:size - 1].rsplit(" ", 1)[0] + "…"


def describe(body):
    """{"what", "why", "tested", "after"} taken from the description by its headings. A
    sentence that says it was tested is found without a heading. '' when not said."""
    parts, key = {"what": [], "why": [], "tested": [], "after": []}, "what"
    for ln in str(body or "").replace("\r", "").split("\n"):
        if _FOOTER.search(ln.strip()):
            continue
        m = re.match(r"\s*(?:#{1,6}\s+(.*)|\*\*([^*]{2,60})\*\*:?\s*$)", ln)
        if m:
            head = m.group(1) or m.group(2)
            key = next((k for k, rx in _HEADS if rx.search(head)), "what")
            continue
        parts[key].append(ln)
    out = {k: _flat("\n".join(v), 700) for k, v in parts.items()}
    if not out["tested"]:
        said = [s.strip() for s in re.split(r"(?<=[.!])\s+|\n", out["what"])
                if re.search(r"\b(?:tested|test[ée]e?s?|tests? pass|verified|v[ée]rifi[ée]e?s?)\b",
                             s, re.I)]
        out["tested"] = " ".join(said)[:500]
    return out


# ---------------------------------------------------------------- which department
def department(repo, files, departments):
    """(id, basis), the id being "department" or "department/topic". Path rules first
    ("owner/name:folder/*"): the department that holds more than half of the files any rule
    matches, and its topic when one holds more than half too. Then the one that takes the
    whole repository ("owner/name"). Otherwise unsorted; the title is never read."""
    votes, topics = {}, {}
    for path in files:
        hit = {d["id"] for d in departments for rule in d.get("prs") or []
               if rule.startswith(repo + ":")
               and fnmatch.fnmatchcase(path, rule[len(repo) + 1:])}
        if len({h.partition("/")[0] for h in hit}) == 1:
            full = hit.pop() if len(hit) == 1 else ""
            d = (full or hit.pop()).partition("/")[0]
            votes[d] = votes.get(d, 0) + 1
            topics[full] = topics.get(full, 0) + 1
    total = sum(votes.values())
    for d, n in votes.items():
        if n * 2 > total:
            topic = [t for t, k in topics.items() if t.startswith(d + "/") and k * 2 > total]
            return (topic or [d])[0], "%d des %d fichiers reconnus" % (n, total)
    whole = [d["id"] for d in departments if repo in (d.get("prs") or [])]
    if len(whole) == 1 and not votes:
        return whole[0], "tout le dépôt"
    return UNSORTED, "aucune règle de dossier ou de dépôt ne tranche"


# ---------------------------------------------------------------- may it be merged?
def scopes(run=gh):
    """The rights of the token `gh` uses, or None when it does not say. Read only."""
    _, out, err = run(["auth", "status"])
    m = re.search(r"Token scopes:(.*)", out + "\n" + err)
    return set(re.findall(r"[a-z_:]+", m.group(1))) if m else None


_NO_WORKFLOW = re.compile(r"workflow.{0,40}scope|scope.{0,40}workflow", re.I | re.S)


def refusal(err):
    """(plain sentence, only GitHub's own page can do it) for what gh answered."""
    if _NO_WORKFLOW.search(err or ""):
        return ("GitHub a refusé : cette PR modifie un test automatique de GitHub, et l'accès"
                " utilisé par ce PC n'a pas ce droit. Fusionne-la sur GitHub.", True)
    if re.search(r"head (?:branch|sha)|modified", err or "", re.I):
        return "La PR a changé pendant la fusion. Relis la fiche, puis recommence.", False
    if re.search(r"conflict", err or "", re.I):
        return "GitHub a refusé : la PR est en conflit.", False
    return "GitHub a refusé la fusion. La PR est encore ouverte.", False


def blockers(pr, now):
    """Why this pull request cannot be merged from the widget now. [] when it can."""
    out = []
    if now - pr["fetched"] > STALE_SECS or pr["fetched"] > now + 60:
        out.append("Les données ont plus de %d minutes : actualise d'abord."
                   % (STALE_SECS // 60))
    if pr["state"] != "OPEN":
        out.append("Cette PR n'est plus ouverte.")
    if pr["draft"]:
        out.append("C'est un brouillon.")
    if pr["mergeable"] == "CONFLICTING" or pr["merge_state"] == "DIRTY":
        out.append("Elle est en conflit avec %s." % pr["base"])
    elif pr["mergeable"] != "MERGEABLE":
        out.append("GitHub n'a pas encore dit si elle est en conflit.")
    elif pr["merge_state"] in ("BLOCKED", "BEHIND"):
        out.append("GitHub bloque la fusion : une règle du dépôt n'est pas remplie.")
    if pr["ci"]["state"] == "ko":
        out.append("La CI échoue : %s." % ", ".join(pr["ci"]["failed"])[:160])
    if pr["ci"]["state"] == "run":
        out.append("La CI tourne encore.")
    if re.search(r"do not merge|don'?t merge|ne pas fusionner|\bwip\b", pr["title"], re.I):
        out.append("Son titre dit de ne pas la fusionner.")
    if not re.fullmatch(r"[0-9a-f]{40}", pr["sha"]):
        out.append("Sa version exacte est inconnue.")
    return out


def _day(stamp):
    try:
        return datetime.datetime.fromisoformat(
            str(stamp).replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")
    except ValueError:
        return ""


def shape(raw, repo, fetched, departments=()):
    """One pull request as the page gets it: plain values only."""
    ci = checks(raw.get("statusCheckRollup"))
    files = [str(f.get("path")) for f in raw.get("files") or [] if isinstance(f, dict)]
    dept, basis = department(repo, files, departments)
    number = int(raw["number"])
    pr = {"repo": repo, "number": number, "url": link(repo, number),
          "title": clean(raw.get("title")),
          "state": str(raw.get("state") or "OPEN"), "draft": bool(raw.get("isDraft")),
          "mergeable": str(raw.get("mergeable") or "UNKNOWN"),
          "merge_state": str(raw.get("mergeStateStatus") or "UNKNOWN"),
          "sha": str(raw.get("headRefOid") or ""), "branch": clean(raw.get("headRefName")),
          "base": clean(raw.get("baseRefName"), 60), "opened": _day(raw.get("createdAt")),
          "updated": _day(raw.get("updatedAt")), "files": int(raw.get("changedFiles") or 0),
          "ci": ci, "security": security(raw, ci), "dept": dept, "basis": basis,
          "workflow": any(f.startswith(".github/workflows/") for f in files),
          "fetched": fetched}
    pr.update(describe(raw.get("body")))
    return pr
