package dev.theoffice.brain

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.graphics.Typeface
import android.hardware.biometrics.BiometricManager.Authenticators
import android.hardware.biometrics.BiometricPrompt
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.CancellationSignal
import android.text.InputType
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import javax.crypto.Cipher

/** A page that scrolls, and the few pieces the two screens are made of. */
abstract class Screen : Activity() {
    protected lateinit var page: LinearLayout
    protected val brain by lazy { Brain.of(this) }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        if (Build.VERSION.SDK_INT >= 33) setRecentsScreenshotEnabled(false)
        page = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(18), dp(14), dp(18), dp(28))
        }
        setContentView(ScrollView(this).apply {
            isFillViewport = true
            addView(page)
            setOnApplyWindowInsetsListener { v, all ->
                val i = all.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.ime() or WindowInsets.Type.displayCutout())
                v.setPadding(i.left, i.top, i.right, i.bottom)
                WindowInsets.CONSUMED
            }
        })
    }

    protected fun dp(n: Int) = (n * resources.displayMetrics.density).toInt()

    protected fun <T : View> T.into(p: ViewGroup, top: Int = 0, wide: Boolean = true, weight: Float = 0f, start: Int = 0): T {
        val w = if (weight > 0) 0 else if (wide) ViewGroup.LayoutParams.MATCH_PARENT else ViewGroup.LayoutParams.WRAP_CONTENT
        p.addView(this, LinearLayout.LayoutParams(w, ViewGroup.LayoutParams.WRAP_CONTENT, weight)
            .apply { topMargin = dp(top); marginStart = dp(start) })
        return this
    }

    protected fun text(s: CharSequence, size: Float = 16f, weight: Int = 400, color: Int = R.color.ink) = TextView(this).apply {
        text = s
        textSize = size
        setTextColor(getColor(color))
        typeface = Typeface.create(Typeface.DEFAULT, weight, false)
        setLineSpacing(0f, 1.1f)
    }

    protected fun title(s: String, size: Float = 18f) = text(s, size, 800).apply { isAccessibilityHeading = true }

    protected fun button(s: String, look: Int, ink: Int, tap: () -> Unit) = Button(this).apply {
        text = s
        textSize = 17f
        isAllCaps = false
        stateListAnimator = null
        typeface = Typeface.create(Typeface.DEFAULT, 700, false)
        minimumHeight = dp(52)
        setTextColor(getColor(ink))
        setBackgroundResource(look)
        setPadding(dp(14), dp(8), dp(14), dp(8))
        setOnClickListener { tap() }
    }

    /** A button that cannot act now is pale as well as dead. */
    protected fun Button.on(yes: Boolean) = apply { isEnabled = yes; alpha = if (yes) 1f else .4f }

    protected fun box(look: Int) = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setBackgroundResource(look)
        setPadding(dp(14), dp(12), dp(14), dp(12))
    }

    protected fun input(name: String, value: String, kind: Int): EditText {
        val label = text(name, 15f, 700).into(page, 18)
        return EditText(this).apply {
            id = View.generateViewId()
            label.labelFor = id
            inputType = InputType.TYPE_CLASS_TEXT or kind
            setText(value)
            textSize = 17f
            setBackgroundResource(R.drawable.box)
            setPadding(dp(12), dp(12), dp(12), dp(12))
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
        }.into(page, 5)
    }

    protected fun browse(link: String?) {
        if (link == null || !link.startsWith("https://github.com/")) return
        try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(link)).addCategory(Intent.CATEGORY_BROWSABLE))
        } catch (e: ActivityNotFoundException) {
            Toast.makeText(this, "Aucun navigateur sur ce téléphone.", Toast.LENGTH_LONG).show()
        }
    }

    /** Fingerprint, face or the phone's PIN. The Keystore only opens [locked] after it. */
    protected fun unlock(title: String, about: String, locked: Cipher, no: () -> Unit, yes: (Cipher) -> Unit) {
        BiometricPrompt.Builder(this).setTitle(title).setDescription(about)
            .setAllowedAuthenticators(Authenticators.BIOMETRIC_STRONG or Authenticators.DEVICE_CREDENTIAL)
            .build().authenticate(BiometricPrompt.CryptoObject(locked), CancellationSignal(), mainExecutor,
                object : BiometricPrompt.AuthenticationCallback() {
                    override fun onAuthenticationSucceeded(r: BiometricPrompt.AuthenticationResult) {
                        r.cryptoObject?.cipher?.let(yes) ?: no()
                    }

                    override fun onAuthenticationError(code: Int, why: CharSequence) = no()
                })
    }
}
