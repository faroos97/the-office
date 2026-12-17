package dev.theoffice.brain

import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.GeneralSecurityException
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Two keys inside the Android Keystore, which no app can read out.
 *  - "read": for the reading token and the saved cards. Usable while the phone is locked, so
 *    that the widget can refresh.
 *  - "answer": for the answering token. Each use needs a fingerprint, a face or the phone's
 *    PIN, enforced by the Keystore itself and not by a screen of this app.
 */
class Vault(private val prefs: SharedPreferences) {

    private fun store() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    private fun make(name: String, asks: Boolean): SecretKey {
        val spec = KeyGenParameterSpec.Builder(name, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
        if (asks) {
            spec.setUserAuthenticationRequired(true).setUserAuthenticationParameters(0,
                KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL)
        }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
            .apply { init(spec.build()) }.generateKey()
    }

    private fun read() = store().getKey(READ, null) as? SecretKey ?: make(READ, false)

    @Synchronized
    fun put(name: String, text: String?) {
        if (text == null) return prefs.edit().remove(name).apply()
        keep(name, Cipher.getInstance(AES).apply { init(Cipher.ENCRYPT_MODE, read()) }, text)
    }

    @Synchronized
    fun get(name: String): String? = try {
        load(name)?.let { (iv, text) ->
            val c = Cipher.getInstance(AES).apply { init(Cipher.DECRYPT_MODE, read(), GCMParameterSpec(128, iv)) }
            String(c.doFinal(text))
        }
    } catch (e: GeneralSecurityException) {
        null
    }

    /** A cipher for the answering token, locked until a BiometricPrompt opens it. */
    fun lockNew(): Cipher {
        store().deleteEntry(ANSWER)
        return Cipher.getInstance(AES).apply { init(Cipher.ENCRYPT_MODE, make(ANSWER, true)) }
    }

    fun keepAnswer(opened: Cipher, token: String) = keep(ANSWER, opened, token)

    /** null when there is no key any more: the phone has to be paired again. */
    fun locked(): Cipher? = try {
        val key = store().getKey(ANSWER, null) as? SecretKey
        val iv = load(ANSWER)?.first
        if (key == null || iv == null) null
        else Cipher.getInstance(AES).apply { init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, iv)) }
    } catch (e: GeneralSecurityException) {
        null
    }

    fun answer(opened: Cipher): String? = load(ANSWER)?.let { String(opened.doFinal(it.second)) }

    @Synchronized
    fun clear() {
        prefs.edit().clear().commit()
        store().run { deleteEntry(READ); deleteEntry(ANSWER) }
    }

    private fun keep(name: String, c: Cipher, text: String) {
        val both = listOf(c.iv, c.doFinal(text.toByteArray()))
        prefs.edit().putString(name, both.joinToString(":") { Base64.encodeToString(it, Base64.NO_WRAP) }).commit()
    }

    private fun load(name: String): Pair<ByteArray, ByteArray>? {
        val both = prefs.getString(name, null)?.split(':')?.map { Base64.decode(it, Base64.NO_WRAP) } ?: return null
        return if (both.size == 2) both[0] to both[1] else null
    }

    private companion object {
        const val AES = "AES/GCM/NoPadding"
        const val READ = "read"
        const val ANSWER = "answer"
    }
}
