package dev.theoffice.brain

import android.app.AlertDialog
import android.os.Bundle
import android.text.InputType
import java.security.GeneralSecurityException
import java.security.ProviderException
import kotlin.concurrent.thread

/**
 * Pairing, and forgetting the PC. Everything else is on the widget: this screen only opens from
 * the app's icon or from the widget of a phone that is not paired.
 */
class MainActivity : Screen() {
    private var reading = false
    private var address = ""
    private var code = ""
    private var trouble = ""

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        draw()
    }

    override fun onResume() {
        super.onResume()
        if (!reading) draw()
    }

    private fun draw() {
        page.removeAllViews()
        if (brain.paired) paired() else pairing()
    }

    private fun paired() {
        title("Second brain", 24f).into(page)
        text("Ce téléphone est jumelé. Tout se passe sur le widget : touche-le et maintiens, puis choisis Widgets, Second brain.").into(page, 10)
        text(brain.problem.ifEmpty { brain.board()?.let { "Dernière lecture du PC : ${Words.at(it.time, System.currentTimeMillis() / 1000)}." } ?: "Pas encore de lecture du PC." }, 15f, color = R.color.ink2).into(page, 10)
        text(SLEEP, 15f, color = R.color.ink2).into(page, 14)
        button("Oublier le PC sur ce téléphone", R.drawable.button_plain, R.color.ink) {
            AlertDialog.Builder(this).setTitle("Oublier le PC ?")
                .setMessage("Les fiches et l'accès sont effacés de ce téléphone. Pour le remettre, il faudra un nouveau code. Retire-le aussi dans le widget du PC.")
                .setNegativeButton("Garder", null)
                .setPositiveButton("Oublier") { _, _ -> brain.forget(); draw() }.show()
        }.apply { textSize = 15f }.into(page, 28)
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
        text(SLEEP, 15f, color = R.color.ink2).into(page, 10)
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
        const val SLEEP = "Sur un Samsung, mets Second brain dans « Applications jamais en veille » (Paramètres, Batterie, Limites d'utilisation en arrière-plan). Sinon le widget peut rester gris jusqu'au premier toucher."
        const val NO_LOCK = "Mets d'abord un verrouillage d'écran sur ce téléphone (code, empreinte ou visage)."
    }
}
