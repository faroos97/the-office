package dev.theoffice.brain

import org.json.JSONArray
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
    val closed: Boolean, val answer: String, val said: String,
) {
    val question get() = kind == "question"
    val name get() = when (kind) {
        "question" -> "Question"
        "blocage" -> "Blocage"
        "rencontre" -> "Rencontre"
        else -> "Échéance"
    }

    companion object {
        fun of(d: JSONObject) = Card(
            d.optInt("num"), d.text("kind"), d.text("text"), d.text("detail"), d.text("due"),
            d.text("to"), d.text("who"), d.optBoolean("yes_no"),
            d.optBoolean("moved"), d.optInt("twins"),
            d.optJSONArray("prs").all().map { Ref(it.text("repo"), it.optInt("number"), it.text("state")) },
            d.text("seal"),
            d.optJSONObject("send")?.let { Send(it.text("state"), it.text("note"), it.text("say"), it.text("to")) },
            d.text("state") == "closed", d.text("answer"), d.text("said"))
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
        when (ci) { "ok" -> "CI réussie"; "ko" -> "CI échouée"; "run" -> "CI en cours"; else -> "aucune CI" },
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

/** Every card, as the PC knew it. [time] is in this phone's own clock. */
data class Board(
    val time: Long, val late: Boolean, val questions: List<Card>, val blocks: List<Card>,
    val dues: List<Card>, val pulls: List<Pull>, val prError: Boolean,
) {
    /** The PC's own order: asked again first, then the newest. Blockers come after. */
    val first get() = (questions + blocks).take(3)

    companion object {
        fun of(d: JSONObject, got: Long): Board {
            val old = (d.optLong("now") - d.optLong("at")).coerceAtLeast(0)
            return Board(got - old, old > 120,
                d.optJSONArray("questions").all().map(Card::of),
                d.optJSONArray("blocages").all().map(Card::of),
                d.optJSONArray("echeances").all().map(Card::of),
                d.optJSONArray("prs").all().map(Pull::of), d.optBoolean("pr_error"))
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

    /** How old the data is. [problem] is why the last reading failed, or "". */
    fun age(board: Board?, problem: String, now: Long, zone: TimeZone = TimeZone.getDefault()): String {
        if (board == null) return problem.ifEmpty { "Pas encore de données." }
        val at = at(board.time, now, zone)
        return when {
            problem.isNotEmpty() -> "PC injoignable. Données de $at"
            board.late -> "Le widget du PC ne suit plus. Données de $at"
            else -> "À jour à $at"
        }
    }

    fun rest(b: Board): String = listOfNotNull(
        count(b.blocks.size, "blocage").takeIf { b.blocks.isNotEmpty() },
        count(b.dues.size, "échéance"),
        "${b.pulls.size} PR").joinToString(", ")
}
