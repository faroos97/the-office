package dev.theoffice.brain

import android.app.AlertDialog
import android.os.Bundle
import android.text.InputType
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.widget.LinearLayout
import java.security.GeneralSecurityException
import java.security.ProviderException
import kotlin.concurrent.thread

/** Every card in one list, or the pairing form. */
class MainActivity : Screen() {
    private var reading = false
    private var listed = false
    private var address = ""
    private var code = ""
    private var trouble = ""

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        draw()
    }

    override fun onResume() {
        super.onResume()
        if (brain.paired) read() else if (listed) draw()       // removed since: nothing stays on screen
    }

    private fun read() {
        if (reading) return
        reading = true
        draw()
        RefreshJob.plan(this)
        thread {
            brain.refresh()
            runOnUiThread { reading = false; if (!isDestroyed) draw() }
        }
    }

    private fun draw() {
        page.removeAllViews()
        listed = brain.paired
        if (listed) cards() else pairing()
    }

    // -------- the list
    private fun cards() {
        val now = System.currentTimeMillis() / 1000
        val b = brain.board()
        val bad = brain.problem
        val head = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL }.into(page)
        title("Second brain", 24f).into(head, weight = 1f)
        button(if (reading) "Lecture…" else "Actualiser", R.drawable.button_plain, R.color.ink, ::read)
            .on(!reading).apply { textSize = 15f; minimumHeight = dp(48) }.into(head, wide = false)
        val old = if (b != null && now - b.time > 120) ", il y a ${Words.span(now - b.time)}" else ""
        text(Words.age(b, bad, now) + old, 15f, if (bad.isEmpty()) 400 else 700, if (bad.isEmpty()) R.color.ink2 else R.color.bad).into(page, 6)
        if (b != null) {
            if (bad.isNotEmpty()) text(bad, 15f, color = R.color.ink2).into(page, 2)
            group("Questions", b.questions, "Aucune question n'attend.")
            if (b.blocks.isNotEmpty()) group("Blocages", b.blocks, "")
            group("Échéances et rencontres", b.dues, "Aucune échéance.")
            pulls(b)
        }
        button("Oublier le PC sur ce téléphone", R.drawable.button_plain, R.color.ink) {
            AlertDialog.Builder(this).setTitle("Oublier le PC ?")
                .setMessage("Les fiches et l'accès sont effacés de ce téléphone. Pour le remettre, il faudra un nouveau code. Retire-le aussi dans le widget du PC.")
                .setNegativeButton("Garder", null)
                .setPositiveButton("Oublier") { _, _ -> brain.forget(); draw() }.show()
        }.apply { textSize = 15f }.into(page, 34)
    }

    private fun group(name: String, cards: List<Card>, none: String) {
        title("$name (${cards.size})").into(page, 24)
        if (cards.isEmpty()) text(none, 15f, color = R.color.ink2).into(page, 4)
        for (c in cards) {
            val about = listOf("Q${c.num}", c.who, Words.due(c.due), c.send?.title ?: "").filter { it.isNotEmpty() }
            row(if (c.question) "?" else if (c.kind == "blocage") "!" else "", c.text, about.joinToString(", ")) {
                startActivity(CardActivity.intent(this, c.num))
            }
        }
    }

    private fun pulls(b: Board) {
        title("PR ouvertes (${b.pulls.size})").into(page, 24)
        if (b.prError) text("GitHub n'a pas répondu au PC pour au moins un dépôt.", 15f, 700).into(page, 4)
        if (b.pulls.isEmpty()) text("Aucune PR ouverte.", 15f, color = R.color.ink2).into(page, 4)
        for (p in b.pulls) row("", "${p.name} : ${p.title}", p.status) { pull(p) }
    }

    private fun row(sign: String, what: String, about: String, tap: () -> Unit) {
        val ripple = TypedValue().also { theme.resolveAttribute(android.R.attr.selectableItemBackground, it, true) }
        val r = LinearLayout(this).apply {
            setBackgroundResource(R.drawable.row)
            setPadding(dp(12), dp(11), dp(12), dp(11))
            minimumHeight = dp(52)
            foreground = getDrawable(ripple.resourceId)
            setOnClickListener { tap() }
        }.into(page, 8)
        if (sign.isNotEmpty()) {
            val leaf = text(sign, 16f, 800, R.color.sheet).apply {
                gravity = Gravity.CENTER
                setBackgroundResource(R.drawable.leaf_hot)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }
            r.addView(leaf, LinearLayout.LayoutParams(dp(27), dp(27)).apply { marginEnd = dp(11) })
        }
        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }.into(r, weight = 1f)
        text(what, 16f, 600).apply { maxLines = 4; ellipsize = TextUtils.TruncateAt.END }.into(col)
        text(about, 14f, color = R.color.ink2).into(col, 3)
    }

    private fun pull(p: Pull) {
        val s = buildString {
            append(p.status)
            if (p.opened.isNotEmpty()) append(", ouverte le ").append(Words.due(p.opened))
            append(if (p.verified) "\nSécurité vérifiée." else "\nSécurité non vérifiée.")
            append("\n\nCe qu'elle fait\n").append(p.what.ifEmpty { "La description est vide." })
            if (p.why.isNotEmpty()) append("\n\nCe qu'elle règle\n").append(p.why)
            if (p.tested.isNotEmpty()) append("\n\nLa description dit avoir testé\n").append(p.tested)
            append("\n\nUne PR ne se fusionne pas depuis cette application.")
        }
        AlertDialog.Builder(this).setTitle("${p.name} : ${p.title}").setMessage(s)
            .setNegativeButton("Fermer", null)
            .setPositiveButton("Voir sur GitHub") { _, _ -> browse(p.link) }.show()
    }

    // -------- pairing
    private fun pairing() {
        title("Second brain", 24f).into(page)
        if (brain.removed) text(Brain.GONE, 16f, 700, R.color.bad).into(page, 10)
        text("Sur le PC, ouvre le widget en grand format, clique « Téléphone », puis « Jumeler un téléphone ». Recopie ici l'adresse et le code.").into(page, 10)
        val to = input("Adresse du PC", address, InputType.TYPE_TEXT_VARIATION_URI)
        val key = input("Code", code, InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS)
        if (trouble.isNotEmpty()) text(trouble, 16f, 700, R.color.bad).into(page, 14)
        button(if (reading) "Jumelage en cours…" else "Jumeler", R.drawable.button_ask, R.color.sheet) {
            address = to.text.toString()
            code = key.text.toString()
            pair()
        }.on(!reading).into(page, 18)
        text("Tailscale doit être allumé sur ce téléphone. Ton empreinte, ton visage ou ton code de verrouillage sera demandé avant chaque réponse.", 15f, color = R.color.ink2).into(page, 14)
    }

    private fun no(why: String) {
        trouble = why
        reading = false
        if (!isDestroyed) draw()
    }

    private fun pair() {
        val to = Tailnet.address(address) ?: return no("Cette adresse n'est pas celle d'un PC sur Tailscale. Elle finit par .ts.net, avec ou sans numéro de port.")
        if (code.count { it.isLetterOrDigit() } != 8) return no("Le code a 8 lettres ou chiffres.")
        val locked = try {
            brain.vault.lockNew()
        } catch (e: GeneralSecurityException) {
            return no(NO_LOCK)
        } catch (e: ProviderException) {
            return no(NO_LOCK)
        }
        unlock("Jumeler ce téléphone", "Ton accès pour répondre sera rangé sous ce verrou.", locked, { no("Le jumelage est annulé.") }) { opened ->
            reading = true
            trouble = ""
            draw()
            thread {
                val why = brain.pair(to, code, opened)
                runOnUiThread { if (why.isEmpty()) code = ""; no(why) }
            }
        }
    }

    private companion object {
        const val NO_LOCK = "Mets d'abord un verrouillage d'écran sur ce téléphone (code, empreinte ou visage)."
    }
}
