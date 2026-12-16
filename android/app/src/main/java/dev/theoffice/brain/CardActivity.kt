package dev.theoffice.brain

import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputFilter
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.LinearLayout
import java.security.GeneralSecurityException
import java.util.UUID
import kotlin.concurrent.thread

/** One card: the whole question, the answer, and where that answer really is. */
class CardActivity : Screen() {
    private val num by lazy { intent.getIntExtra("num", 0) }
    private val clock = Handler(Looper.getMainLooper())
    private var card: Card? = null
    private var fresh = false                    // the card on screen is what the PC has now
    private var stage = ""                       // what happens between the tap and the PC's reply
    private val busy get() = stage.isNotEmpty()
    private var offline = ""
    private var trouble = ""
    private var field: EditText? = null
    private var shown: Any? = null
    private var reads = 0

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        card = brain.board()?.let { b -> (b.questions + b.blocks + b.dues).firstOrNull { it.num == num } }
        draw()
    }

    override fun onResume() {
        super.onResume()
        read()
    }

    override fun onPause() {
        clock.removeCallbacksAndMessages(null)
        field?.let { brain.draft(num, it.text.toString()) }
        super.onPause()
    }

    override fun onWindowFocusChanged(on: Boolean) {
        super.onWindowFocusChanged(on)
        if (on) later(1500)
    }

    private fun later(wait: Long) {
        clock.removeCallbacksAndMessages(null)
        clock.postDelayed(::read, wait)
    }

    /** Asks the PC again, every 3 seconds while an answer is on its way. */
    private fun read() {
        val mine = ++reads
        thread {
            val got = brain.card(num)
            runOnUiThread {
                if (isDestroyed || mine != reads) return@runOnUiThread
                fresh = got is Reply.Ok
                when (got) {
                    is Reply.Ok -> { offline = ""; take(Card.of(got.data)) }
                    is Reply.Refused -> if (got.code == 401) return@runOnUiThread up() else offline = got.text
                    is Reply.Silent -> offline = got.why
                }
                draw()
                if (hasWindowFocus()) later(if (card?.send?.going == true) 3000 else 15000)
            }
        }
    }

    private fun take(c: Card) {
        card = c
        if (busy) return
        val p = brain.pending(num)
        // Finished, failed, or replaced by an answer given on the PC. A new try gets a new id.
        if (p != null && (c.closed || c.send != null && (!c.send.going || c.send.say != p.say))) brain.drop(num)
        if (c.closed) brain.draft(num, "")
    }

    private fun draw() {
        val c = card
        val p = brain.pending(num)
        val now = listOf(c, p, fresh, stage, offline, trouble)
        if (now == shown) return                 // the keyboard stays where it is
        shown = now
        val typed = field?.text?.toString() ?: brain.draft(num)
        val at = field?.takeIf { it.hasFocus() }?.selectionEnd
        field = null
        page.removeAllViews()
        button("‹ Toutes les fiches", android.R.color.transparent, R.color.ink, ::up)
            .apply { textSize = 16f; setPadding(0, 0, dp(16), 0); minimumHeight = dp(48) }.into(page, wide = false)
        if (c == null) {
            text(offline.ifEmpty { "Lecture de la fiche…" }, 17f).into(page, 14)
            return
        }
        val about = listOf("${c.name} Q${c.num}", c.who, Words.due(c.due)).filter { it.isNotEmpty() }
        text(about.joinToString(", "), 15f, color = R.color.ink2).into(page, 4)
        title(c.text, 21f).apply { setTextIsSelectable(true) }.into(page, 4)
        if (c.detail.isNotEmpty()) text(c.detail).apply { setTextIsSelectable(true) }.into(page, 10)
        for (r in c.refs) ref(r)
        if (offline.isNotEmpty()) notice(R.drawable.box_bad, "PC injoignable", "$offline Cette fiche date de la dernière lecture.")
        if (busy) notice(R.drawable.box_ask, stage, if (stage == SENDING) "Pas encore confirmé." else "Rien n'est encore envoyé.") else status(c, p)
        if (trouble.isNotEmpty()) text(trouble, 16f, 700, R.color.bad).into(page, 14)
        if (!busy && !c.closed && c.send?.going != true) form(c, typed, at)
        if (c.said.isNotEmpty()) {
            title("Sa dernière réponse", 16f).into(page, 26)
            text(c.said.replace("**", ""), 15f).apply { setTextIsSelectable(true) }.into(box(R.drawable.row).into(page, 6))
        }
    }

    private fun up() {
        if (isTaskRoot) startActivity(Intent(this, MainActivity::class.java))
        finish()
    }

    private fun ref(r: Ref) {
        val p = brain.board()?.pulls?.firstOrNull { it.repo == r.repo && it.number == r.number }
        val b = box(R.drawable.row).into(page, 12)
        text(p?.let { "${it.name} : ${it.title}" } ?: "${r.repo.substringAfter('/').ifEmpty { "PR" }} #${r.number}", 16f, 700).into(b)
        text(p?.status ?: when (r.state) {
            "merged" -> "déjà fusionnée"
            "closed" -> "fermée sans fusion"
            "open" -> "ouverte"
            else -> "introuvable parmi les PR ouvertes"
        }, 15f, color = R.color.ink2).into(b, 2)
        Pull.link(r.repo, r.number)?.let { link ->
            button("Voir sur GitHub", R.drawable.button_plain, R.color.ink) { browse(link) }
                .apply { textSize = 15f; minimumHeight = dp(48) }.into(b, 8, wide = false)
        }
    }

    private fun notice(look: Int, head: String, body: String) {
        val b = box(look).into(page, 18)
        b.accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        text(head, 17f, 800, if (look == R.drawable.box_bad) R.color.bad else R.color.ink).into(b)
        text(body, 15f).into(b, 4)
    }

    /** The real state of the answer: what the PC said, or that it said nothing. */
    private fun status(c: Card, p: Answer?) {
        val s = c.send
        if (c.closed) {
            notice(R.drawable.box_ask, if (s?.state == "received") s.title else "Fiche réglée",
                if (c.answer.isEmpty()) "Fermée sans réponse." else "« ${c.answer} »")
        } else if (p != null && !fresh) {
            notice(R.drawable.box_bad, "Pas confirmée", "Je ne sais pas où en est « ${p.say} ». Cette page le demande au PC dès qu'il répond.")
        } else if (s != null) {
            notice(if (s.going) R.drawable.box_ask else R.drawable.box_bad, s.title,
                listOf("« ${s.say} »", s.detail).filter { it.isNotEmpty() }.joinToString("\n"))
        } else if (p != null) {
            notice(R.drawable.box_bad, "Pas dans la file du PC", "« ${p.say} » n'attend plus sur le PC. Elle a pu y être annulée. Regarde la conversation avant de la renvoyer.")
        }
    }

    private fun form(c: Card, typed: String, at: Int?) {
        if (c.moved) {
            text("${c.to} est passé à autre chose depuis cette question. On ne peut plus y répondre ici.", 16f, 700).into(page, 18)
            return
        }
        if (c.twins > 0) text("Cette conversation est ouverte dans ${c.twins + 1} fenêtres sur le PC. Ta réponse part dans la plus récente.", 15f, 700).into(page, 16)
        text((if (c.question) "Ta réponse part à : " else "Envoyé à : ") + c.to, 15f, 700).into(page, 20)
        if (c.question && c.yesNo) {
            val two = LinearLayout(this).into(page, 8)
            for ((how, word) in listOf("oui" to "Oui", "non" to "Non")) {
                val yes = how == "oui"
                button(word, if (yes) R.drawable.button_ask else R.drawable.button_line, if (yes) R.color.sheet else R.color.ask) { ask(how) }
                    .on(fresh).apply { textSize = 20f; minimumHeight = dp(60) }.into(two, weight = 1f, start = if (yes) 0 else 10)
            }
        }
        field = input(if (!c.question) "Commentaire, si tu veux" else if (c.yesNo) "Ou écris ta réponse" else "Écris ta réponse", typed,
            InputType.TYPE_TEXT_FLAG_CAP_SENTENCES or InputType.TYPE_TEXT_FLAG_AUTO_CORRECT or InputType.TYPE_TEXT_FLAG_MULTI_LINE).apply {
            filters = arrayOf(InputFilter.LengthFilter(450))
            minLines = 2
            gravity = Gravity.TOP
            if (at != null) { requestFocus(); setSelection(at.coerceAtMost(text.length)) }
        }
        val how = if (c.question) "texte" else "fait"
        button(if (c.question) "Envoyer ce texte" else "C'est fait", R.drawable.button_ink, R.color.sheet) { ask(how) }.on(fresh).into(page, 10)
        val why = if (offline.isNotEmpty()) "On peut répondre seulement quand le PC est joignable. Ton texte est gardé ici."
            else if (!fresh) "Vérification de la fiche sur le PC…" else ""
        if (why.isNotEmpty()) text(why, 15f, color = R.color.ink2).into(page, 10)
    }

    // -------- answering
    private fun ask(how: String) {
        val c = card ?: return
        if (busy || !fresh) return
        val text = field?.text.toString().split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ")
        if (how == "texte" && text.isEmpty()) return done("Écris d'abord ta réponse.")
        val locked = brain.vault.locked() ?: return done(LOST)
        val new = Answer(UUID.randomUUID().toString(), num, c.seal, how, text)
        val a = brain.pending(num)?.takeIf { it.same(new) } ?: new
        getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(page.windowToken, 0)
        brain.draft(num, text)
        stage = "Déverrouille pour envoyer"
        trouble = ""
        draw()
        unlock("Répondre à Q$num : ${a.say}", "À ${c.to}, pour : ${c.text}", locked, { done("Rien n'a été envoyé. Ton texte est gardé.") }) { opened ->
            val token = try {
                brain.vault.answer(opened)
            } catch (e: GeneralSecurityException) {
                null
            }
            if (token == null) done(LOST) else post(token, a, null)
        }
    }

    private fun post(token: String, a: Answer, confirm: String?) {
        stage = SENDING
        draw()
        thread {
            brain.keep(a)                        // before it leaves: a lost reply is never a new answer
            val got = brain.send(token, a, confirm)
            if (got is Reply.Refused || got is Reply.Silent && !got.sent) brain.drop(num)
            runOnUiThread {
                if (got is Reply.Refused && got.code == 428 && confirm == null) sure(token, a, got.data.optString("confirm"))
                else done(when (got) {
                    is Reply.Ok -> ""
                    is Reply.Refused -> got.text.ifEmpty { "Le PC a refusé cette réponse." }
                    is Reply.Silent -> if (got.sent) "" else "Pas envoyée. ${got.why} Ton texte est gardé."
                })
            }
        }
    }

    /** Money, deleting, sending to someone, publishing: the PC wants a second yes on its exact words. */
    private fun sure(token: String, a: Answer, words: String) {
        if (isDestroyed) return
        stage = "Confirme pour envoyer"
        draw()
        AlertDialog.Builder(this).setTitle("Sujet sensible")
            .setMessage(words.substringBefore("\n\nOui (Yes)"))
            .setNegativeButton("Ne pas envoyer") { _, _ -> done("Rien n'a été envoyé. Ton texte est gardé.") }
            .setPositiveButton("Envoyer") { _, _ -> post(token, a, words) }
            .setCancelable(false).show()
    }

    private fun done(why: String) {
        stage = ""
        fresh = false
        trouble = why
        if (isDestroyed) return
        draw()
        read()
        thread { brain.refresh() }
    }

    companion object {
        private const val SENDING = "Envoi au PC…"
        private const val LOST = "L'accès pour répondre n'est plus lisible sur ce téléphone. Oublie le PC dans la liste, puis jumelle-le de nouveau."

        fun intent(context: Context, num: Int): Intent =
            Intent(context, CardActivity::class.java).putExtra("num", num)
    }
}
