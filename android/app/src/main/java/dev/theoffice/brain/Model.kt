package dev.theoffice.brain

import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.util.Calendar
import java.util.TimeZone

// What phone.py sends, read without trusting it: a missing field is empty, never a crash.
private fun JSONObject.text(k: String) = if (isNull(k)) "" else optString(k)
private fun JSONArray?.all() = (0 until (this?.length() ?: 0)).mapNotNull { this!!.optJSONObject(it) }

/** waiting, typing, sent, received or failed, as the PC knows it. */
data class Send(val state: String, val note: String, val say: String, val to: String) {
    val going get() = state == "waiting" || state == "typing" || state == "sent"

    val title get() = when (state) {
        "waiting" -> "En attente sur le PC"
        "typing" -> "Envoi en cours"
        "sent" -> "Envoyée à $to"
        "received" -> "Reçue par $to"
        else -> "Échouée"
    }
    val detail get() = if (state == "sent") "Le PC attend de la voir dans sa conversation." else note
}

data class Ref(val repo: String, val number: Int, val state: String)

data class Card(
    val num: Int, val kind: String, val text: String, val detail: String, val due: String,
    val to: String, val who: String, val yesNo: Boolean, val moved: Boolean,
    val twins: Int, val refs: List<Ref>, val seal: String, val send: Send?,
    val closed: Boolean, val answer: String, val dept: String, val created: Long,
    val why: String, val closedAt: Long,
    /** The last lines of the message that asks, before its ÉTAT line, and when it was asked. */
    val before: List<String> = emptyList(), val asked: Long = 0,
) {
    val question get() = kind == "question"

    /** Closed, or open on the PC but not on the phone (put off, left behind, only for the PC): [why] says which. */
    val shut get() = closed || why.isNotEmpty()

    /** The answers this card takes from a phone. A question that is open has only words. */
    val ways get() = if (!question) listOf("fait") else if (yesNo) listOf("oui", "non", "texte") else listOf("texte")

    companion object {
        /** The lines before a question, kept as the server caps them: no trust in what came. */
        fun lines(a: org.json.JSONArray?): List<String> {
            val out = (0 until (a?.length() ?: 0)).mapNotNull { i -> a!!.takeUnless { it.isNull(i) }?.optString(i)?.takeIf(String::isNotBlank)?.take(240) }
                .takeLast(8).toMutableList()
            while (out.sumOf { it.length } > 1200) out.removeAt(0)
            return out
        }

        fun of(d: JSONObject) = Card(
            d.optInt("num"), d.text("kind"), d.text("text"), d.text("detail"), d.text("due"),
            d.text("to"), d.text("who"), d.optBoolean("yes_no"),
            d.optBoolean("moved"), d.optInt("twins"),
            d.optJSONArray("prs").all().map { Ref(it.text("repo"), it.optInt("number"), it.text("state")) },
            d.text("seal"),
            d.optJSONObject("send")?.let { Send(it.text("state"), it.text("note"), it.text("say"), it.text("to")) },
            d.text("state") == "closed", d.text("answer"), d.text("dept"), d.optDouble("created", 0.0).toLong(),
            d.text("why"), d.optLong("closed"),
            lines(d.optJSONArray("before")),
            d.optDouble("asked", 0.0).toLong())
    }
}

data class Pull(
    val repo: String, val number: Int, val title: String, val ci: String, val draft: Boolean,
    val conflict: Boolean, val opened: String, val what: String, val why: String,
    val tested: String, val verified: Boolean,
) {
    val name get() = "${repo.substringAfter('/')} #$number"

    /** Built here from checked parts: a link sent by the PC is never opened. */
    val link get() = link(repo, number)

    val status get() = listOfNotNull(
        when (ci) { "ok" -> "Tests réussis"; "ko" -> "Tests échoués"; "run" -> "Tests en cours"; else -> "Aucun test" },
        "brouillon".takeIf { draft }, "en conflit".takeIf { conflict }).joinToString(", ")

    companion object {
        private val safe = Regex("[A-Za-z0-9][A-Za-z0-9-]*/(?=[^/]*[A-Za-z0-9_-])[A-Za-z0-9._-]+")

        fun link(repo: String, number: Int) =
            if (safe.matches(repo) && number > 0) "https://github.com/$repo/pull/$number" else null

        fun of(d: JSONObject) = Pull(
            d.text("repo"), d.optInt("number"), d.text("title"), d.text("ci"), d.optBoolean("draft"),
            d.optBoolean("conflict"), d.text("opened"), d.text("what"), d.text("why"),
            d.text("tested"), d.optBoolean("verified"))
    }
}

/** work, wait, pause, rest, or none for a role nobody holds yet. */
data class Agent(val name: String, val state: String, val chief: Boolean, val since: Long) {
    val says get() = when (state) {
        "work" -> "Travaille"
        "wait" -> "T'attend"
        "pause" -> "En pause"
        "none" -> "Rôle jamais créé"
        else -> "Au repos"
    }
}

data class Dept(val id: String, val label: String, val short: String, val agents: List<Agent>) {
    val busy get() = agents.count { it.state == "work" }
}

/** Every card, as the PC knew it. [time] is in this phone's own clock. */
data class Board(
    val time: Long, val late: Boolean, val questions: List<Card>, val blocks: List<Card>,
    val dues: List<Card>, val pulls: List<Pull>, val prError: Boolean,
    val depts: List<Dept>, val known: Boolean, val onPc: Int, val shift: Long,
) {
    /** What waits for an answer from here, the oldest first. One on its way no longer waits. */
    val waiting get() = (questions + blocks).filter { it.send?.going != true }.sortedWith(compareBy({ it.created }, { it.num }))
    val cards get() = questions + blocks + dues
    val center get() = depts.firstOrNull { it.id.isEmpty() } ?: Dept("", "Entreprise", "Entreprise", emptyList())
    val around get() = depts.filter { it.id.isNotEmpty() }

    companion object {
        fun of(d: JSONObject, got: Long): Board {
            val old = (d.optLong("now") - d.optLong("at")).coerceAtLeast(0)
            return Board(got - old, old > 120,
                d.optJSONArray("questions").all().map(Card::of),
                d.optJSONArray("blocages").all().map(Card::of),
                d.optJSONArray("echeances").all().map(Card::of),
                d.optJSONArray("prs").all().map(Pull::of), d.optBoolean("pr_error"),
                d.optJSONArray("departments").all().map { x ->
                    Dept(x.text("id"), x.text("label"), x.text("short"), x.optJSONArray("agents").all().map {
                        Agent(it.text("name"), it.text("state"), it.optBoolean("chief"), it.optLong("since"))
                    })
                }, d.optBoolean("board", true), d.optInt("on_pc"), got - d.optLong("now", got))
        }
    }
}

/**
 * What became of an answer given here. [state]: "sent" until the agent's conversation shows it,
 * "got" after, "unsure" when the PC did not say whether it took it.
 */
data class Given(val num: Int, val say: String, val text: String, val dept: String, val who: String,
                 val kind: String, val created: Long, val state: String, val at: Long) {
    val title get() = when (state) { "got" -> "Reçu"; "unsure" -> "Pas confirmé"; else -> "Envoyé" }

    fun json(): JSONObject = JSONObject().put("num", num).put("say", say).put("text", text).put("dept", dept)
        .put("who", who).put("kind", kind).put("created", created).put("state", state).put("at", at)

    companion object {
        fun of(d: JSONObject) = Given(d.optInt("num"), d.text("say"), d.text("text"), d.text("dept"), d.text("who"),
            d.text("kind"), d.optLong("created"), d.text("state"), d.optLong("at"))

        /**
         * The state after a reading, or null when there is nothing left to follow: the PC let go
         * of it (failed, taken back), and the question waits again. [card] is null when unread.
         */
        fun next(g: Given, card: Card?): Given? = when {
            g.state == "got" || card == null -> g
            card.closed -> g.copy(state = "got")
            card.send?.going == true -> g.copy(state = "sent")
            else -> null
        }
    }
}

/** A question that closed while it was open on the widget. */
data class Shut(val num: Int, val text: String, val why: String, val at: Long) {
    fun json(): JSONObject = JSONObject().put("num", num).put("text", text).put("why", why).put("at", at)

    companion object {
        fun of(d: JSONObject) = Shut(d.optInt("num"), d.text("text"), d.text("why"), d.optLong("at"))
    }
}

/** Where one widget is: its view, what is open over it, and the chosen question or department. */
data class Look(val view: String = "moi", val open: List<String> = emptyList(), val q: Int = 0, val d: String? = null) {
    fun go(k: String): Look = when {
        k == "moi" || k == "ent" -> copy(view = k, open = emptyList())
        k == "back" -> copy(open = open.dropLast(1))
        k == "home" -> copy(open = emptyList())
        k == "read" -> this
        k == "next" -> copy(view = "moi", open = emptyList(), q = 0)
        k.startsWith("sel:") -> copy(q = k.drop(4).toIntOrNull() ?: 0, open = emptyList())
        k.startsWith("dsel:") -> copy(d = k.drop(5), open = emptyList())
        k.startsWith("dep:") && open.isEmpty() -> copy(d = k.drop(4), open = listOf(k))
        // "dq:<department>:<num>", a question read from the department the brain shows:
        // it opens over that department's page, so Retour leads there.
        k.startsWith("dq:") -> ("q:" + k.substringAfterLast(':')).let { q ->
            val id = k.drop(3).substringBeforeLast(':')
            if (open.isEmpty()) copy(d = id, open = listOf("dep:$id", q)) else go(q)
        }
        open.lastOrNull() == k || k.isEmpty() -> this
        else -> copy(open = open + k)
    }

    /** Where the widget is once question [num] is answered: on the brain, still where the answer left
     *  from, under the department it came from; anywhere else, on the tree with that question chosen. */
    fun answered(num: Int): Look =
        if (view == "ent" && open.lastOrNull().let { it == "q:$num" || it == "qd:$num" }) this else copy(view = "moi", open = emptyList(), q = num)

    fun json(): JSONObject = JSONObject().put("view", view).put("open", JSONArray(open)).put("q", q).put("d", d)

    companion object {
        /** The question a page shows, itself or its detail: "q:12" and "qd:12" are 12. */
        fun asked(open: String?): Int? =
            open?.takeIf { it.startsWith("q:") || it.startsWith("qd:") }?.substringAfter(':')?.toIntOrNull()

        fun of(text: String?): Look = try {
            val d = JSONObject(text ?: "{}")
            Look(if (d.optString("view") == "ent") "ent" else "moi",
                d.optJSONArray("open").let { a -> (0 until (a?.length() ?: 0)).map { a!!.getString(it) } },
                d.optInt("q"), if (d.isNull("d")) null else d.optString("d"))
        } catch (e: JSONException) {
            Look()
        }
    }
}

/** One answer on its way. The id stays the same when it is sent again: the PC counts it once. */
data class Answer(val id: String, val num: Int, val seal: String, val how: String, val text: String) {
    val say get() = when (how) { "oui" -> "Oui"; "non" -> "Non"; "fait" -> "C'est fait"; else -> "" }
        .let { s -> listOf(s, text).filter { it.isNotEmpty() }.joinToString(". ") }

    fun same(o: Answer) = copy(id = o.id) == o

    fun json(): JSONObject = JSONObject().put("id", id).put("num", num).put("seal", seal).put("how", how).put("text", text)

    companion object {
        fun of(d: JSONObject) = Answer(d.text("id"), d.optInt("num"), d.text("seal"), d.text("how"), d.text("text"))
    }
}

object Words {
    private val months = listOf("janv.", "févr.", "mars", "avr.", "mai", "juin", "juill.", "août",
        "sept.", "oct.", "nov.", "déc.")

    fun count(n: Int, one: String) = "$n $one${if (n > 1) "s" else ""}"

    /** "14 h 05", or "15 déc. à 14 h 05" on another day. Always true, however old the widget is. */
    fun at(time: Long, now: Long, zone: TimeZone = TimeZone.getDefault()): String {
        val t = Calendar.getInstance(zone).apply { timeInMillis = time * 1000 }
        val n = Calendar.getInstance(zone).apply { timeInMillis = now * 1000 }
        val hour = "%d h %02d".format(t[Calendar.HOUR_OF_DAY], t[Calendar.MINUTE])
        val today = t[Calendar.YEAR] == n[Calendar.YEAR] && t[Calendar.DAY_OF_YEAR] == n[Calendar.DAY_OF_YEAR]
        return if (today) hour else "${t[Calendar.DAY_OF_MONTH]} ${months[t[Calendar.MONTH]]} à $hour"
    }

    fun span(secs: Long): String {
        val m = (secs / 60).coerceAtLeast(1).toInt()
        return if (m < 60) count(m, "minute") else if (m < 2880) count(m / 60, "heure") else count(m / 1440, "jour")
    }

    /** "2030-01-31 09:00" as "31 janv. à 9 h 00". */
    fun due(text: String): String {
        val m = Regex("\\d{4}-(\\d\\d)-(\\d\\d)(?: (\\d\\d):(\\d\\d))?").matchEntire(text) ?: return text
        val (month, d, h, min) = m.destructured
        val name = months.getOrNull(month.toInt() - 1) ?: return text
        return "${d.toInt()} $name" + if (h.isEmpty()) "" else " à ${h.toInt()} h $min"
    }

    /** "2030-01-31 09:00" as "Jeudi 31 janvier à 9 h 00". */
    fun day(text: String): String {
        val m = Regex("(\\d{4})-(\\d\\d)-(\\d\\d)(?: (\\d\\d):(\\d\\d))?").matchEntire(text) ?: return text
        val (year, month, d, h, min) = m.destructured
        val name = long.getOrNull(month.toInt() - 1) ?: return text
        val at = Calendar.getInstance(TimeZone.getTimeZone("UTC")).apply { clear(); set(year.toInt(), month.toInt() - 1, d.toInt()) }
        return "${week[at.get(Calendar.DAY_OF_WEEK) - 1]} ${d.toInt()} $name" + if (h.isEmpty()) "" else " à ${h.toInt()} h $min"
    }

    private val week = listOf("Dimanche", "Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi")
    private val long = listOf("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
        "octobre", "novembre", "décembre")

    /** When the PC was last read: "lu à 21 h 40", and the day when it is another one. */
    fun read(time: Long, now: Long, long: Boolean, zone: TimeZone = TimeZone.getDefault()): String {
        val at = at(time, now, zone)
        return "lu " + if (" à " in at) (if (long) "le $at" else "le ${at.substringBefore(" à ")}") else "à $at"
    }

    /** French spacing: a line never starts with a sign, nor splits an hour. */
    fun nb(s: String): String = s.replace(Regex(" ([?!:;»])"), "\u00a0$1").replace("« ", "«\u00a0")
        .replace(Regex("(\\d) h (\\d\\d)"), "$1\u00a0h\u00a0$2").replace(Regex("(\\d) h\\b"), "$1\u00a0h")
}
