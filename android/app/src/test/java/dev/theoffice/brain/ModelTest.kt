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

    @Test fun theLinesBeforeAQuestionAreReadWithoutTrust() {
        val c = Card.of(JSONObject("""{"num":9,"kind":"question","text":"lequel ?","asked":1700000000.5,
            "before":["1. Relancer","",null,"2. Finir","3","4","5","6","7","8","9"]}"""))
        assertEquals(listOf("2. Finir", "3", "4", "5", "6", "7", "8", "9"), c.before)   // the last ones, as the server keeps them
        assertEquals(1700000000L, c.asked)
        val long = Card.of(JSONObject().put("before", org.json.JSONArray(List(8) { "x".repeat(400) })))
        assertEquals(5, long.before.size)
        assertTrue(long.before.all { it.length == 240 })
        assertEquals(9, Look.asked("qd:9")); assertEquals(9, Look.asked("q:9")); assertNull(Look.asked("dq:9"))
        val none = Card.of(JSONObject("""{"num":2,"kind":"question","text":"b"}"""))
        assertEquals(emptyList<String>(), none.before)
        assertEquals(0L, none.asked)
    }

    @Test fun theDetailOpensOverItsQuestionAndRetourLeadsBack() {
        val l = Look().go("q:9").go("qd:9")
        assertEquals(listOf("q:9", "qd:9"), l.open)
        assertEquals(listOf("q:9"), l.go("back").open)
        val e = Look(view = "ent", open = listOf("q:9", "qd:9"))
        assertEquals(e, e.answered(9))
    }

    @Test fun theOldestQuestionFirst() {
        val b = Board.of(JSONObject("""
            {"now":10,"at":10,"questions":[{"num":1,"kind":"question","text":"a","created":300,"dept":"site"},
              {"num":2,"kind":"question","text":"b","created":100},
              {"num":6,"kind":"question","text":"f","created":50,"send":{"state":"sent","say":"Oui"}}],
             "blocages":[{"num":3,"kind":"blocage","text":"c","created":200}],
             "departments":[{"id":"","label":"Entreprise","short":"Entreprise","agents":[]},
              {"id":"site","label":"Site web","short":"Site","agents":[{"name":"Chef","state":"work","chief":true},{"name":"B","state":"wait"}]}]}"""), 10)
        assertEquals(listOf(2, 3, 1), b.waiting.map { it.num })          // the one on its way waits no more
        assertEquals("Entreprise", b.center.label)
        assertEquals(listOf("site"), b.around.map { it.id })
        assertEquals(1, b.around[0].busy)
        assertEquals("site", b.questions[0].dept)
        assertEquals(listOf("oui", "non", "texte"), board().questions[0].ways)
        assertEquals(listOf("texte"), board().questions[1].ways)
        assertEquals(listOf("fait"), board().blocks[0].ways)
        assertEquals("", board().questions[0].due)
    }

    @Test fun whereAWidgetIs() {
        val l = Look()
        assertEquals("moi", l.view)
        assertEquals(listOf("q:4"), l.go("q:4").open)
        assertEquals(listOf("q:4"), l.go("q:4").go("q:4").open)          // twice is once
        assertEquals(listOf("prs", "pr:a/b:1"), l.go("prs").go("pr:a/b:1").open)
        assertEquals(listOf("prs"), l.go("prs").go("pr:a/b:1").go("back").open)
        assertEquals(emptyList<String>(), l.go("prs").go("pr:a/b:1").go("home").open)
        assertEquals(Look("ent"), l.go("q:4").go("ent"))
        assertEquals(7, l.go("sel:7").q)
        assertEquals(Look("moi", emptyList(), 0), Look("ent", listOf("x"), 7).go("next"))
        assertEquals("site", l.go("ent").go("dsel:site").d)
        // a question read from the brain's chosen department goes back to that department
        // (the brain names the department it shows, not the one last touched, which may be gone)
        val q = l.go("ent").go("dsel:gone").go("dq:mkt:4")
        assertEquals(listOf("dep:mkt", "q:4"), q.open)
        assertEquals("mkt", q.d)
        assertEquals(listOf("dep:mkt"), q.go("back").open)
        assertEquals(listOf("dep:a:b", "q:4"), l.go("ent").go("dq:a:b:4").open)   // an id with a colon
        assertEquals(listOf("dep:x", "q:4"), l.go("dep:x").go("dq:mkt:4").open)  // over a page: one step
        assertEquals(listOf("q:4"), l.go("ent").go("dsel:mkt").go("q:4").open)   // a plain q: is as before
        // once answered: the brain stays where the answer left from, the tree shows the question
        val brain = l.go("ent").go("dq:site:4")
        assertEquals(brain, brain.answered(4))
        assertEquals(listOf("dep:site"), brain.answered(4).go("back").open)
        assertEquals(Look("moi", emptyList(), 4), l.go("q:4").answered(4))
        assertEquals(Look("moi", emptyList(), 4), l.go("prs").answered(4))
        assertEquals(Look("moi", emptyList(), 4, "site"), l.go("ent").go("dsel:site").answered(4))   // not open: as before
        assertEquals(listOf("dep:site"), l.go("dep:site").open)
        assertEquals("site", l.go("dep:site").d)
        val far = Look("ent", listOf("prs", "pr:a/b:1"), 3, "site")
        assertEquals(far, Look.of(far.json().toString()))
        assertEquals(Look("moi", emptyList(), 0, null), Look.of(Look().json().toString()))
        assertEquals(Look(), Look.of("pas du json"))
        assertEquals(Look(), Look.of(null))
    }

    @Test fun whatBecomesOfAnAnswer() {
        val g = Given(1, "Oui", "a", "", "Essai", "question", 5, "sent", 9)
        val card = board().questions[0]
        assertEquals("Envoyé", g.title)
        assertEquals("Reçu", g.copy(state = "got").title)
        assertEquals("Pas confirmé", g.copy(state = "unsure").title)
        assertEquals(g, Given.next(g, null))                              // not read: unchanged
        assertEquals("got", Given.next(g, card.copy(closed = true))?.state)
        assertEquals("sent", Given.next(g.copy(state = "unsure"), card)?.state)   // "waiting" is on its way
        assertNull(Given.next(g, card.copy(send = null)))                // the PC let go: it waits again
        assertNull(Given.next(g, card.copy(send = Send("failed", "", "Oui", "X"))))
        assertEquals("got", Given.next(g.copy(state = "got"), card.copy(send = null))?.state)
        assertEquals(g, Given.of(g.json()))
        val s = Shut(4, "q", "L'agent est passé à autre chose.", 77)
        assertEquals(s, Shut.of(s.json()))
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

    @Test fun timeOfTheData() {
        val t = 1_900_000_000L                    // 17 March 2030, 17:46 UTC
        val b = board(now = 5000, at = 4100, got = t)
        assertEquals(t - 900, b.time)             // the PC's clock does not matter
        assertTrue(b.late)
        assertFalse(board(got = t).late)
        assertEquals("lu à 17 h 46", Words.read(t, t, false, utc))
        assertEquals("lu le 17 mars", Words.read(t, t + 86400, false, utc))
        assertEquals("lu le 17 mars à 17 h 46", Words.read(t, t + 86400, true, utc))
    }

    @Test fun words() {
        assertEquals("1 minute", Words.span(3))
        assertEquals("2 heures", Words.span(7300))
        assertEquals("3 jours", Words.span(3 * 86400))
        assertEquals("31 janv. à 9 h 00", Words.due("2030-01-31 09:00"))
        assertEquals("31 janv.", Words.due("2030-01-31"))
        assertEquals("bientôt", Words.due("bientôt"))
        assertEquals("Vendredi 18 décembre à 10 h 00", Words.day("2026-12-18 10:00"))
        assertEquals("Jeudi 31 janvier", Words.day("2030-01-31"))
        assertEquals("bientôt", Words.day("bientôt"))
        assertEquals("On publie\u00a0? À 9\u00a0h\u00a005, «\u00a0oui\u00a0»", Words.nb("On publie ? À 9 h 05, « oui »"))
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

    @Test fun theSizeOfTheDrawing() {
        val big = BrainWidget.Fit(374f, 419f)
        assertTrue(big.big)
        assertEquals(1f, big.s, .001f)
        val small = BrainWidget.Fit(374f, 204f)
        assertFalse(small.big)
        assertEquals(204f, small.h, .01f)
        val wide = BrainWidget.Fit(900f, 300f)                // a phone on its side: never past 1.25
        assertTrue(wide.s <= 1.25f)
        assertEquals(900f / wide.s, wide.w, .01f)
        for (w in 250..500 step 10) for (h in 150..600 step 10) {
            val f = BrainWidget.Fit(w.toFloat(), h.toFloat())
            assertTrue("$w x $h", f.w * f.s <= w + .01f && f.h * f.s <= h + .01f)
        }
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
