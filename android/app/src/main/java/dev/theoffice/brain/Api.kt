package dev.theoffice.brain

import org.json.JSONException
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.ConnectException
import java.net.HttpURLConnection
import java.net.NoRouteToHostException
import java.net.UnknownHostException

sealed interface Reply {
    /** The PC took the request and said so. */
    data class Ok(val data: JSONObject) : Reply

    /** The PC answered, and it is no. */
    data class Refused(val code: Int, val text: String, val data: JSONObject) : Reply

    /** No answer from the widget. [sent] is false only when the request surely never arrived. */
    data class Silent(val why: String, val sent: Boolean) : Reply
}

/** The calls of phone.py. No cookie, no redirect, no cache, nothing written to the log. */
class Api(private val open: (String) -> HttpURLConnection) {

    fun state(token: String) = call("GET", "/v1/state", token, null)

    fun card(token: String, num: Int) = call("GET", "/v1/card/$num", token, null)

    fun pair(code: String, name: String) =
        call("POST", "/v1/pair", null, JSONObject().put("code", code).put("name", name))

    fun answer(token: String, a: Answer, confirm: String?): Reply {
        val body = a.json()
        if (confirm != null) body.put("confirm", confirm)
        return call("POST", "/v1/answer", token, body)
    }

    private fun call(method: String, path: String, token: String?, body: JSONObject?): Reply {
        var sent = false
        var c: HttpURLConnection? = null
        return try {
            c = open(path)
            c.requestMethod = method
            c.connectTimeout = 7000
            c.readTimeout = 12000
            c.instanceFollowRedirects = false
            c.useCaches = false
            c.setRequestProperty("Connection", "close")
            c.setRequestProperty("User-Agent", "second-brain-phone")
            if (token != null) c.setRequestProperty("Authorization", "Bearer $token")
            if (body != null) {
                val bytes = body.toString().toByteArray()
                c.setRequestProperty("Content-Type", "application/json")
                c.doOutput = true
                c.setFixedLengthStreamingMode(bytes.size)       // and so Android never repeats it
                c.connect()
                sent = true
                c.outputStream.use { it.write(bytes) }
            }
            val code = c.responseCode
            val data = read(if (code < 400) c.inputStream else c.errorStream)
            when {
                // Tailscale answers for a widget that is closed, or that closed with the request in hand.
                data == null && code == 502 -> Reply.Silent("Le PC est allumé, mais le widget y est fermé.", sent)
                // Java can drop the text of a 401 after a POST. It is a refusal all the same.
                data == null && code == 401 -> Reply.Refused(401, "", JSONObject())
                data == null -> Reply.Silent("Cette adresse ne répond pas comme le widget du PC.", sent)
                code == 200 -> Reply.Ok(data)
                else -> Reply.Refused(code, data.optString("text"), data)
            }
        } catch (e: NotSent) {
            Reply.Silent(e.why, false)
        } catch (e: IOException) {
            val never = !sent || e is ConnectException || e is NoRouteToHostException || e is UnknownHostException
            Reply.Silent("Le PC est éteint ou hors réseau.", !never)
        } catch (e: RuntimeException) {          // a permission, or an address Android refuses
            Reply.Silent("Ce téléphone n'a pas pu joindre le PC.", sent)
        } finally {
            c?.disconnect()
        }
    }

    private fun read(from: InputStream?): JSONObject? {
        val out = ByteArrayOutputStream()
        from?.use {
            val part = ByteArray(16384)
            while (true) {
                val n = it.read(part)
                if (n < 0) break
                out.write(part, 0, n)
                if (out.size() > MAX) return null
            }
        }
        return try {
            JSONObject(out.toString("UTF-8"))
        } catch (e: JSONException) {
            null
        }
    }

    private companion object {
        const val MAX = 2_000_000
    }
}
