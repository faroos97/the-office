package dev.theoffice.brain

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.InetAddress
import java.util.TimeZone

class ModelTest {
    private val utc = TimeZone.getTimeZone("UTC")

    private fun board(now: Long = 1000, at: Long = 998, got: Long = 1000) = Board.of(JSONObject("""
        {"now":$now,"at":$at,"questions":[{"num":1,"kind":"question","text":"a","yes_no":true,"due":null,
          "send":{"state":"waiting","note":"Au travail.","say":"Oui","to":"Essai"}},
          {"num":2,"kind":"question","text":"b"}],
         "blocages":[{"num":3,"kind":"blocage","text":"c"},{"num":4,"kind":"blocage","text":"d"}],
         "echeances":[{"num":5,"kind":"echeance","text":"e","due":"2030-01-31 09:00"}],
         "prs":[{"repo":"exemple/site","number":7,"title":"t","ci":"ok","url":"https://evil.example/"}]}"""), got)

    @Test fun theThreeFirstInThePcsOrder() {
        assertEquals(listOf(1, 2, 3), board().first.map { it.num })
        assertEquals("2 blocages, 1 échéance, 1 PR", Words.rest(board()))
        assertEquals("", board().questions[0].due)
    }

    @Test fun oddDataIsEmptyNotACrash() {
        val b = Board.of(JSONObject("""{"questions":"x","prs":[3,{"repo":"a/../b","number":1}]}"""), 5)
        assertEquals(0, b.questions.size)
        assertNull(b.pulls[0].link)
    }

    @Test fun onlyGithubLinksBuiltHere() {
        assertEquals("https://github.com/exemple/site/pull/7", board().pulls[0].link)
        for ((r, n) in listOf("" to 1, "x" to 1, "a/b/c" to 1, "a/b?x" to 1, "a/b" to 0, "a/.." to 1, "evil.com/a" to 1)) {
            assertNull(r, Pull.link(r, n))
        }
    }

    @Test fun ageIsTheAgeOfTheData() {
        val t = 1_900_000_000L                    // 17 March 2030, 17:46 UTC
        val b = board(now = 5000, at = 4100, got = t)
        assertEquals(t - 900, b.time)             // the PC's clock does not matter
        assertEquals("Le widget du PC ne suit plus. Données de 17 h 31", Words.age(b, "", t, utc))
        val ok = board(got = t)
        assertEquals("À jour à 17 h 46", Words.age(ok, "", t, utc))
        assertEquals("PC injoignable. Données de 17 mars à 17 h 46", Words.age(ok, "Éteint.", t + 86400, utc))
        assertEquals("Pas encore de données.", Words.age(null, "", t, utc))
    }

    @Test fun words() {
        assertEquals("1 minute", Words.span(3))
        assertEquals("2 heures", Words.span(7300))
        assertEquals("3 jours", Words.span(3 * 86400))
        assertEquals("31 janv. à 9 h 00", Words.due("2030-01-31 09:00"))
        assertEquals("31 janv.", Words.due("2030-01-31"))
        assertEquals("bientôt", Words.due("bientôt"))
    }

    @Test fun everyStateHasItsOwnWords() {
        val s = listOf("waiting", "typing", "sent", "received", "failed").map { Send(it, "n", "Oui", "X") }
        assertEquals(5, s.map { it.title }.toSet().size)
        assertEquals(listOf(true, true, true, false, false), s.map { it.going })
        assertFalse(s[0].title.contains("nvoyée"))
    }

    @Test fun theSameAnswerKeepsItsId() {
        val a = Answer("1", 7, "s", "texte", "demain")
        assertTrue(a.same(a.copy(id = "2")))
        for (o in listOf(a.copy(text = "x"), a.copy(how = "oui"), a.copy(seal = "t"), a.copy(num = 8))) assertFalse(a.same(o))
        assertEquals(a, Answer.of(a.json()))
        assertEquals("Oui. mais demain", a.copy(how = "oui", text = "mais demain").say)
    }

    @Test fun widgetNeverCutsALine() {
        for (big in listOf(1f, 1.3f, 2f)) for (h in 50..600) {
            val f = BrainWidget.Companion.Fit(300f, h.toFloat(), big)
            val used = 60 + (if (f.age) 4 + 16 * big else 0f) + (if (f.rest) 6 + 17 * big else 0f) + f.rows * f.lines * 18f * big
            assertTrue("$h dp, text x$big", f.rows == 0 || f.lines > 0 && used <= h)
        }
        assertEquals(3 to 2, BrainWidget.Companion.Fit(300f, 225f, 1f).let { it.rows to it.lines })
        assertEquals(1, BrainWidget.Companion.Fit(300f, 104f, 1f).rows)
    }

    @Test fun addresses() {
        assertEquals("pc.exemple.ts.net:8445", Tailnet.address(" https://PC.exemple.ts.net/ \n", ""))
        assertEquals("pc.exemple.ts.net:9000", Tailnet.address("pc.exemple.ts.net:9000", ""))
        for (bad in listOf("", "pc", "exemple.com", "pc.exemple.ts.net.evil.com", "a@pc.exemple.ts.net", "ts.net",
            "pc.exemple.ts.net/x", "pc.exemple.ts.net:0", "pc.exemple.ts.net:x", "http://pc.exemple.ts.net",
            "192.168.1.4", "10.0.2.2:8795", "100.64.0.1")) assertNull(bad, Tailnet.address(bad, ""))
    }

    @Test fun onlyTailscaleAddresses() {
        for (ok in listOf("100.64.0.1", "100.127.255.1", "fd7a:115c:a1e0::1")) assertTrue(ok, Tailnet.isTailnet(InetAddress.getByName(ok)))
        for (no in listOf("100.63.0.1", "100.128.0.1", "10.0.0.1", "192.168.1.1", "127.0.0.1", "fd7a:115c:a1e1::1", "8.8.8.8")) {
            assertFalse(no, Tailnet.isTailnet(InetAddress.getByName(no)))
        }
    }
}
