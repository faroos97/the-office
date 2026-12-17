package dev.theoffice.brain

import android.content.Context
import android.os.Build
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.security.GeneralSecurityException
import javax.crypto.Cipher

/** What this phone knows: its pairing, the last cards read, and answers without a receipt. */
class Brain private constructor(private val app: Context) {
    private val prefs = app.getSharedPreferences("brain", Context.MODE_PRIVATE)
    val vault = Vault(prefs)

    private val address get() = prefs.getString("address", null)
    val paired get() = address != null

    /** Why the last reading failed; empty when it worked. */
    val problem get() = prefs.getString("problem", "") ?: ""

    /** True once the PC said it does not know this phone any more. */
    val removed get() = prefs.getBoolean("removed", false)

    private fun api(to: String = address ?: "") = Api { Tailnet.open(app, to, it) }

    private fun token() = if (paired) vault.get("token") else null

    /** The last cards read. Kept open in memory: every drawing asks for them. */
    @Volatile private var kept: Board? = null

    /** Held while the pairing or what came with it changes, never during a request. */
    private val own = Any()

    fun board(): Board? = kept ?: synchronized(own) { kept ?: saved("board")?.let { Board.of(it.getJSONObject("data"), it.getLong("got")) }.also { kept = it } }

    private fun saved(name: String): JSONObject? = try {
        vault.get(name)?.let(::JSONObject)
    } catch (e: JSONException) {
        null
    }

    /** Reads every card again and draws the widget. Off the main thread only. */
    @Synchronized
    fun refresh() {
        val token = token()
        if (token != null) {
            val why = when (val got = api().state(token)) {
                is Reply.Ok -> {
                    val now = System.currentTimeMillis() / 1000
                    val was = kept?.cards.orEmpty()
                    synchronized(own) {
                        if (token() != token) return         // forgotten, or paired again, meanwhile
                        vault.put("board", JSONObject().put("got", now).put("data", got.data).toString())
                        kept = Board.of(got.data, now)
                    }
                    follow(now, was)
                    ""
                }
                is Reply.Refused -> if (got.code == 401) return gone(token) else got.text.ifEmpty { "Le PC a refusé." }
                is Reply.Silent -> got.why
            }
            if (paired) prefs.edit().putString("problem", why).commit()
        }
        BrainWidget.draw(app)
    }

    /** Where the answers given here have come to, and why an opened question is not there any more. */
    private fun follow(now: Long, was: List<Card>) {
        val b = board() ?: return
        for (g in given) {
            if (g.state == "got") continue
            val c = b.cards.firstOrNull { it.num == g.num } ?: (card(g.num) as? Reply.Ok)?.let { Card.of(it.data) } ?: continue
            val next = Given.next(g, c)
            given(g.num, next?.copy(at = if (next.state == "got") now else next.at))
            if (next?.state != "sent") drop(g.num)
        }
        val open = looks().mapNotNull { l -> l.open.lastOrNull()?.takeIf { it.startsWith("q:") }?.drop(2)?.toIntOrNull() }
        for (num in open.toSet()) {
            if (b.cards.any { it.num == num } || given.any { it.num == num }) continue
            val c = (card(num) as? Reply.Ok)?.let { Card.of(it.data) } ?: continue
            val why = c.why.ifEmpty { "${c.to.ifEmpty { "Son agent" }} est passé à autre chose. Ta réponse n'arriverait plus." }
            val text = c.text.ifEmpty { was.firstOrNull { it.num == num }?.text.orEmpty() }
            vault.put("shut", Shut(num, text, why, if (c.closed) c.closedAt else 0).json().toString())
        }
    }

    /** The last question that closed while it was open here. */
    fun shut(num: Int): Shut? = saved("shut")?.let(Shut::of)?.takeIf { it.num == num }

    /** Answers given here that are still followed, or whose end is recent. */
    val given: List<Given> get() = saved("given")?.optJSONArray("all").let { a ->
        val now = System.currentTimeMillis() / 1000
        (0 until (a?.length() ?: 0)).map { Given.of(a!!.getJSONObject(it)) }.filter { it.state != "got" || now - it.at < 600 }
    }

    /** Answers already read by their agent leave the tree. */
    fun letGo() = given.filter { it.state == "got" }.forEach { given(it.num, null) }

    fun given(num: Int, g: Given?) = synchronized(own) {
        val all = given.filter { it.num != num } + listOfNotNull(g)
        vault.put("given", if (all.isEmpty()) null else JSONObject().put("all", JSONArray(all.map { it.json() })).toString())
    }

    // -------- where each widget is
    fun look(id: Int) = Look.of(prefs.getString("look$id", null))

    fun look(id: Int, l: Look) = prefs.edit().putString("look$id", l.json().toString()).apply()

    fun lose(id: Int) = prefs.edit().remove("look$id").apply()

    private fun looks() = prefs.all.keys.filter { it.startsWith("look") }.map { Look.of(prefs.getString(it, null)) }

    /** Removed on the PC: what it had sent does not stay here. */
    private fun gone(used: String) {
        synchronized(own) {
            if (token() != used) return                      // a late reply about an older pairing
            vault.clear()
            kept = null
            prefs.edit().putBoolean("removed", true).commit()
        }
        BrainWidget.draw(app)
    }

    fun card(num: Int): Reply = heard { api().card(it, num) }

    private fun heard(ask: (String) -> Reply): Reply {
        val used = token() ?: return Reply.Refused(401, GONE, JSONObject())
        return ask(used).also { if (it is Reply.Refused && it.code == 401) gone(used) }
    }

    /** [opened] was opened by the operator just before: the answering token goes in with it. */
    fun pair(to: String, code: String, opened: Cipher): String =
        when (val got = api(to).pair(code, Build.MODEL)) {
            is Reply.Ok -> try {
                synchronized(own) {
                    vault.keepAnswer(opened, got.data.getString("answer"))
                    vault.put("token", got.data.getString("read"))
                    prefs.edit().putString("address", to).putBoolean("removed", false).commit()
                }
                refresh()
                RefreshJob.plan(app)
                ""
            } catch (e: GeneralSecurityException) {
                LOST
            } catch (e: JSONException) {
                LOST
            }
            is Reply.Refused -> got.text
            is Reply.Silent -> got.why
        }

    fun forget() {
        synchronized(own) {
            vault.clear()
            kept = null
        }
        RefreshJob.cancel(app)
        BrainWidget.draw(app)
    }

    // -------- answers the PC has not finished with, kept so that one is never counted twice
    fun pending(num: Int): Answer? = saved("pending$num")?.let(Answer::of)

    fun keep(a: Answer) = vault.put("pending${a.num}", a.json().toString())

    fun drop(num: Int) = vault.put("pending$num", null)

    fun draft(num: Int): String = vault.get("draft$num") ?: ""

    fun draft(num: Int, text: String) {
        if (paired) vault.put("draft$num", text.ifBlank { null })
    }

    fun send(token: String, a: Answer, confirm: String?): Reply = heard { api().answer(token, a, confirm) }

    companion object {
        const val GONE = "Ce téléphone a été retiré sur le PC. Jumelle-le de nouveau."
        private const val LOST = "Le téléphone n'a pas pu ranger son accès. Demande un nouveau code et recommence."

        @Volatile private var one: Brain? = null

        fun of(context: Context): Brain = one ?: synchronized(this) {
            one ?: Brain(context.applicationContext).also { one = it }
        }
    }
}
