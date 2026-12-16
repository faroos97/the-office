package dev.theoffice.brain

import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.URL
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread

/** Api against a small real server: what the phone says happened must be what happened. */
class ApiTest {
    private class Seen(val line: String, val headers: Map<String, String>, val body: String)

    private val seen = CopyOnWriteArrayList<Seen>()
    @Volatile private var reply: String? = http(200, "{}")           // null: hang up without a word
    private val server = ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))
    private val port = server.localPort
    private val api = Api { URL("http://127.0.0.1:$port$it").openConnection() as HttpURLConnection }
    private val yes = Answer("id-1", 7, "seal", "oui", "")

    init {
        thread(isDaemon = true) {
            try {
                while (true) server.accept().use(::serve)
            } catch (e: IOException) {
                // closed by the test
            }
        }
    }

    @After fun stop() = server.close()

    private fun serve(s: Socket) {
        val from = s.getInputStream()
        fun line() = buildString {
            while (true) {
                val c = from.read()
                if (c < 0 || c == '\n'.code) break
                if (c != '\r'.code) append(c.toChar())
            }
        }
        val first = line()
        val headers = generateSequence { line().ifEmpty { null } }
            .associate { it.substringBefore(':').lowercase() to it.substringAfter(':').trim() }
        val body = ByteArray(headers["content-length"]?.toInt() ?: 0)
        var n = 0
        while (n < body.size) n += from.read(body, n, body.size - n).also { if (it < 0) return }
        seen += Seen(first, headers, body.decodeToString())
        reply?.let { s.getOutputStream().write(it.toByteArray()) }
    }

    private fun http(code: Int, body: String, more: String = "") =
        "HTTP/1.1 $code X\r\nContent-Length: ${body.toByteArray().size}\r\nConnection: close\r\n$more\r\n$body"

    @Test fun answerCarriesWhatWasShown() {
        reply = http(200, """{"text":"prise","num":7}""")
        assertTrue(api.answer("T", yes, null) is Reply.Ok)
        val s = seen.single()
        assertEquals("POST /v1/answer HTTP/1.1", s.line)
        assertEquals("Bearer T", s.headers["authorization"])
        assertFalse("cookie" in s.headers)
        val d = JSONObject(s.body)
        assertEquals(listOf("id-1", 7, "seal", "oui", ""), listOf("id", "num", "seal", "how", "text").map { d.get(it) })
        assertFalse(d.has("confirm"))
    }

    @Test fun refusalsKeepTheirWords() {
        for (code in listOf(403, 409, 428)) {
            reply = http(code, """{"text":"non","confirm":"mots"}""")
            val got = api.answer("T", yes, null) as Reply.Refused
            assertEquals(code to "non", got.code to got.text)
        }
    }

    @Test fun removedPhone() {
        reply = http(401, """{"text":"non"}""")
        assertEquals(401, (api.answer("T", yes, null) as Reply.Refused).code)
        assertEquals(401, (api.state("T") as Reply.Refused).code)
    }

    @Test fun pcOff() {
        server.close()
        assertFalse((api.answer("T", yes, null) as Reply.Silent).sent)
        assertTrue(api.state("T") is Reply.Silent)
    }

    @Test fun widgetClosedBehindTailscale() {
        reply = http(502, "")
        val got = api.answer("T", yes, null) as Reply.Silent
        assertTrue(got.sent)                 // it may have closed with the answer in hand
        assertTrue("widget" in got.why)
    }

    @Test fun cutBeforeTheReplyIsNotKnown() {
        reply = null
        assertTrue((api.answer("T", yes, null) as Reply.Silent).sent)
        assertEquals("an answer is never sent twice by itself", 1, seen.size)
    }

    @Test fun aPageThatIsNotTheWidgetIsNotAYes() {
        reply = http(200, "<html>ok</html>")
        assertTrue((api.answer("T", yes, null) as Reply.Silent).sent)
    }

    @Test fun noRedirect() {
        reply = http(307, "{}", "Location: http://127.0.0.1:$port/elsewhere\r\n")
        assertEquals(307, (api.answer("T", yes, null) as Reply.Refused).code)
        assertEquals(1, seen.size)
    }

    @Test fun notSentIsShownAsItIs() {
        val off = Api { throw NotSent("Tailscale est éteint sur ce téléphone.") }
        assertEquals(Reply.Silent("Tailscale est éteint sur ce téléphone.", false), off.answer("T", yes, null))
    }
}
