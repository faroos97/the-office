package dev.theoffice.brain

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.os.SystemClock
import android.text.Editable
import android.text.InputFilter
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import java.security.GeneralSecurityException
import java.util.UUID
import kotlin.concurrent.thread

/**
 * The only things over the home screen: writing an answer, and the fingerprint that sends it.
 * No screen of its own: it closes as soon as the answer has left, and the widget says the rest.
 */
class AnswerActivity : Activity() {
    private val brain by lazy { Brain.of(this) }
    private lateinit var root: FrameLayout
    private var widget = 0
    private var num = 0
    private var card: Card? = null
    private var busy = false
    private var field: EditText? = null

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        widget = intent.getIntExtra("id", 0)
        val go = intent.getStringExtra("go").orEmpty()
        if (!go.startsWith("say:")) {
            // A row of a list that does not answer: the widget takes it.
            sendBroadcast(Intent(this, Tap::class.java).putExtra("id", widget).putExtra("go", go))
            return finish()
        }
        val parts = go.split(':')
        num = parts.getOrNull(1)?.toIntOrNull() ?: 0
        val how = parts.getOrNull(2).orEmpty()
        root = FrameLayout(this).apply {
            setOnClickListener { if (!busy) leave() }
            setOnApplyWindowInsetsListener { v, all ->
                val i = all.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.ime())
                v.setPadding(i.left, i.top, i.right, i.bottom)
                WindowInsets.CONSUMED
            }
        }
        setContentView(root)
        card = brain.board()?.cards?.firstOrNull { it.num == num }
        val c = card
        when {
            !brain.paired -> say("Ce téléphone n'est plus jumelé.", "")
            c == null || c.closed || c.send?.going == true -> say("Cette question n'attend plus de réponse.", "Le widget va se mettre à jour.")
            brain.problem.isNotEmpty() -> say(Scene.OUT, "Réponse impossible tant que le PC ne répond pas. ${brain.problem}")
            how !in c.ways -> say("Cette réponse n'est pas possible ici.", "")
            how == "texte" -> write(c)
            else -> confirm(c, how, "")
        }
    }

    override fun onPause() {
        field?.let { brain.draft(num, it.text.toString()) }
        super.onPause()
    }

    private fun leave() {
        field?.let { brain.draft(num, it.text.toString()) }
        finish()
    }

    // -------- the panel
    private fun dp(n: Int) = (n * resources.displayMetrics.density).toInt()

    private fun panel(): LinearLayout {
        root.removeAllViews()
        val p = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(20), dp(20), dp(16))
            background = GradientDrawable().apply { cornerRadius = dp(26).toFloat(); setColor(getColor(R.color.p_sheet)) }
            isClickable = true                       // a touch on it does not close it
            accessibilityPaneTitle = "Répondre"
        }
        root.addView(p, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM)
            .apply { setMargins(dp(8), 0, dp(8), dp(8)) })
        return p
    }

    private fun text(p: LinearLayout, s: String, size: Float, weight: Int, top: Int = 0) = TextView(this).apply {
        text = Words.nb(s)
        textSize = size
        setTextColor(getColor(R.color.p_ink))
        typeface = Typeface.create(Typeface.DEFAULT, weight, false)
        setLineSpacing(0f, 1.15f)
        p.addView(this, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(top) })
    }

    private fun buttons(p: LinearLayout, vararg all: Pair<String, (() -> Unit)?>): List<Button> {
        val shown = SystemClock.uptimeMillis()           // a touch or key meant for the panel before does not land here
        val row = LinearLayout(this).apply { gravity = Gravity.END }
        p.addView(row, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })
        return all.mapIndexed { i, (name, tap) ->
            val main = i == all.size - 1 && all.size > 1
            Button(this).apply {
                text = name
                isAllCaps = false
                textSize = 16f
                stateListAnimator = null
                minHeight = dp(48)
                minimumHeight = dp(48)
                typeface = Typeface.create(Typeface.DEFAULT, 700, false)
                setPadding(dp(20), 0, dp(20), 0)
                setTextColor(if (main) getColor(R.color.sheet) else getColor(R.color.p_ink))
                background = GradientDrawable().apply {
                    cornerRadius = dp(24).toFloat()
                    setColor(if (main) getColor(R.color.ask) else 0)
                }
                setOnClickListener { if (SystemClock.uptimeMillis() - shown >= 500) tap?.invoke() ?: leave() }
                row.addView(this, LinearLayout.LayoutParams(-2, dp(48)).apply { marginStart = dp(8) })
            }
        }
    }

    /** A message and a single way out. */
    private fun say(head: String, body: String) {
        busy = false
        val p = panel()
        text(p, head, 17f, 700).accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        if (body.isNotEmpty()) text(p, body, 14f, 400, 4)
        buttons(p, "Fermer" to null)
        thread { brain.refresh() }
    }

    private fun write(c: Card) {
        val p = panel()
        text(p, c.text, 17f, 700)
        val f = EditText(this).apply {
            hint = "Ta réponse"
            setText(brain.draft(num))
            textSize = 16f
            minLines = 3
            gravity = Gravity.TOP
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES or
                InputType.TYPE_TEXT_FLAG_AUTO_CORRECT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            filters = arrayOf(InputFilter.LengthFilter(450))
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            contentDescription = "Ta réponse à : ${c.text}"
            setTextColor(getColor(R.color.p_ink))
            setPadding(dp(13), dp(11), dp(13), dp(11))
            background = GradientDrawable().apply {
                cornerRadius = dp(10).toFloat(); setColor(getColor(R.color.p_field)); setStroke(dp(2), getColor(R.color.ask))
            }
        }
        field = f
        p.addView(f, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })
        val send = buttons(p, "Annuler" to null, "Envoyer" to { words()?.let { confirm(c, "texte", it) } }).last()
        fun can() { send.isEnabled = words() != null; send.alpha = if (send.isEnabled) 1f else .4f }
        f.addTextChangedListener(object : TextWatcher {
            override fun afterTextChanged(s: Editable?) = can()
            override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
        })
        can()
        f.requestFocus()
        f.setSelection(f.text.length)
        window.setSoftInputMode(android.view.WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE or
            android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
    }

    private fun words() = field?.text?.toString()?.split(Regex("\\s+"))?.filter { it.isNotEmpty() }?.joinToString(" ")?.ifEmpty { null }

    // -------- sending
    private fun confirm(c: Card, how: String, text: String) {
        val locked = brain.vault.locked() ?: return say("Réponse impossible", LOST)
        val new = Answer(UUID.randomUUID().toString(), num, c.seal, how, text)
        val a = brain.pending(num)?.takeIf { it.same(new) } ?: new
        if (text.isNotEmpty()) brain.draft(num, text)
        busy = true
        root.removeAllViews()
        root.alpha = 1f
        fresh(c) { fingerprint(locked, a, c, how) }
    }

    /** The card as the PC has it now, read before the fingerprint: a question that closed asks for nothing. */
    private fun fresh(c: Card, then: () -> Unit) {
        val p = panel()
        text(p, "Lecture de la question sur le PC…", 17f, 700).accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        thread {
            val got = brain.card(num)
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                val now = (got as? Reply.Ok)?.let { Card.of(it.data) }
                when {
                    got is Reply.Refused && got.code == 404 -> say("Question fermée", "Elle n'est plus sur le PC.")
                    got is Reply.Refused -> say("Réponse impossible", got.text.ifEmpty { "Le PC a refusé." })
                    got is Reply.Silent -> say(Scene.OUT, "Réponse impossible tant que le PC ne répond pas. ${got.why}")
                    now == null -> say("Réponse impossible", "")
                    now.shut -> say("Question fermée", now.why.ifEmpty { "Elle n'attend plus ta réponse." })
                    now.send?.going == true -> say("Déjà répondu", "${now.send.title} : « ${now.send.say} ».")
                    now.seal != c.seal -> say("Cette question a changé", "Relis-la dans le widget avant de répondre.")
                    else -> then()
                }
            }
        }
    }

    private fun fingerprint(locked: javax.crypto.Cipher, a: Answer, c: Card, how: String) {
        root.removeAllViews()
        unlock("Confirmer : ${a.say}", c.text, locked, {
            busy = false
            if (how == "texte") write(c) else finish()
        }) { opened ->
            val token = try {
                brain.vault.answer(opened)
            } catch (e: GeneralSecurityException) {
                null
            }
            if (token == null) say("Réponse impossible", LOST) else post(c, token, a, null)
        }
    }

    private fun post(c: Card, token: String, a: Answer, confirm: String?) {
        val p = panel()
        text(p, "Envoi au PC…", 17f, 700).accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        text(p, a.say, 14f, 400, 4)
        thread {
            brain.keep(a)                        // before it leaves: a lost reply is never a new answer
            val got = brain.send(token, a, confirm)
            if (got is Reply.Refused || got is Reply.Silent && !got.sent) brain.drop(num)
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                when {
                    got is Reply.Refused && got.code == 428 && confirm == null -> sure(c, token, a, got.data.optString("confirm"))
                    got is Reply.Ok || got is Reply.Silent && got.sent -> sent(c, a, if (got is Reply.Ok) "sent" else "unsure")
                    got is Reply.Refused -> say("Pas envoyée", got.text.ifEmpty { "Le PC a refusé cette réponse." })
                    got is Reply.Silent -> say("Pas envoyée", "${got.why} Ton texte est gardé.")
                }
            }
        }
    }

    /** Money, deleting, sending to someone, publishing: the PC wants a second yes on its exact words. */
    private fun sure(c: Card, token: String, a: Answer, words: String) {
        val p = panel()
        text(p, "Sujet sensible", 17f, 700)
        text(p, words.substringBefore("\n\nOui (Yes)"), 14f, 400, 4)
        buttons(p, "Ne pas envoyer" to { say("Rien n'a été envoyé.", "Ton texte est gardé.") }, "Envoyer" to { post(c, token, a, words) })
    }

    private fun sent(c: Card, a: Answer, state: String) {
        val now = System.currentTimeMillis() / 1000
        brain.given(num, Given(num, a.say, c.text, c.dept, c.who.ifEmpty { c.to }, c.kind, c.created, state, now))
        brain.draft(num, "")
        field = null
        brain.look(widget, brain.look(widget).copy(view = "moi", open = emptyList(), q = num))
        BrainWidget.draw(this)
        RefreshJob.soon(this)
        finish()
    }

    companion object {
        private const val LOST = "L'accès pour répondre n'est plus lisible sur ce téléphone. Ouvre Second brain, oublie le PC, puis jumelle-le de nouveau."

        fun intent(context: Context, id: Int, go: String): Intent = Intent(context, AnswerActivity::class.java)
            .putExtra("id", id).putExtra("go", go)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)
    }
}
