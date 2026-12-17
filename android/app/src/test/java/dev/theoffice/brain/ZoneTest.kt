package dev.theoffice.brain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ZoneTest {
    private fun meet(a: Zone, b: Zone) =
        minOf(a.x + a.w, b.x + b.w) > maxOf(a.x, b.x) && minOf(a.y + a.h, b.y + b.h) > maxOf(a.y, b.y)

    @Test fun aZoneDrawnSmallerStillGets48dp() {
        val s = .93f
        val z = reach(listOf(Zone(10f, 10f, 100f, 48f, "a", "a")), s, 374f, 419f).single()
        assertTrue(z.h * s >= 47.99f)
        assertEquals(34f, z.y + z.h / 2, .01f)             // grown around its middle
        assertEquals(100f, z.w, .01f)
    }

    @Test fun twoZonesThatDidNotTouchStillDoNot() {
        val s = .93f
        val top = Zone(0f, 0f, 100f, 48f, "a", "a"); val low = Zone(0f, 50f, 100f, 48f, "b", "b")
        val (a, b) = reach(listOf(top, low), s, 374f, 419f)
        assertFalse(meet(a, b))
        assertEquals(48.75f, a.y + a.h, .01f); assertEquals(49.25f, b.y, .01f)
        val l = Zone(0f, 0f, 48f, 48f, "l", "l"); val r = Zone(50f, 0f, 48f, 48f, "r", "r")
        val (c, d) = reach(listOf(l, r), s, 374f, 419f)
        assertFalse(meet(c, d))
    }

    @Test fun aNarrowZoneBetweenTwoWideOnesKeeps48dp() {
        val s = .9f
        val all = listOf(Zone(0f, 0f, 80f, 60f, "l", "l"), Zone(82f, 0f, 46f, 60f, "m", "m"), Zone(130f, 0f, 80f, 60f, "r", "r"))
        val (l, m, r) = reach(all, s, 374f, 419f)
        assertTrue(m.w * s >= 47.99f)
        assertFalse(meet(l, m)); assertFalse(meet(m, r))
    }

    @Test fun twoFruitsSideBySideButNotLevelKeep48dp() {
        val s = .93f
        val all = listOf(Zone(5f, 56f, 44f, 44f, "a", "a"), Zone(57f, 5f, 44f, 44f, "b", "b"))
        val (a, b) = reach(all, s, 374f, 419f)
        assertTrue(a.w * s >= 47.9f && a.h * s >= 47.9f && b.w * s >= 47.9f && b.h * s >= 47.9f)
        assertFalse(meet(a, b))
    }

    @Test fun nothingLeavesTheWidget() {
        val z = reach(listOf(Zone(0f, 400f, 30f, 19f, "a", "a")), .5f, 374f, 419f).single()
        assertTrue(z.x >= 0 && z.y >= 0 && z.y + z.h <= 419f)
    }

    @Test fun atFullSizeNothingMoves() {
        val z = Zone(14f, 300f, 110f, 48f, "a", "a")
        assertEquals(z, reach(listOf(z), 1f, 374f, 419f).single())
    }

    /** The small brain as Scene places it, with its switch, at the size a widget [width] x [height] dp gets. */
    private fun smallBrain(width: Float, height: Float): Pair<BrainWidget.Fit, List<Zone>> {
        val fit = BrainWidget.Fit(width, height)
        val lift = maxOf(0f, (fit.h - 204) / 2)
        val nodes = SMALL_NODES.mapIndexed { i, (x, y) -> Zone(x - 24, y - 24 + lift, 48f, 48f, "n$i", "n$i") }
        // Too short for the switch under the bottom row, Scene puts it in the ground, at the right.
        val short = 134 + lift + 72 / fit.s + .25f > fit.h
        val switch = Zone(2f, 155 + fit.h - 204, 148f, 48f, "ent", "ent").takeIf { !short }
        return fit to listOfNotNull(*nodes.toTypedArray(), Zone(56f, 56 + lift, 48f, 48f, "c", "c"), switch)
    }

    @Test fun aNarrowSmallWidgetGetsNarrowerNotSmaller() {
        for (width in listOf(300f, 320f, 347f)) {
            val fit = BrainWidget.Fit(width, 250f)
            assertFalse(fit.big)
            assertTrue("$width dp", fit.s >= BrainWidget.NARROW)
            assertEquals(width, fit.w * fit.s, .01f)
        }
        val short = BrainWidget.Fit(374f, 178f)                       // two rows of a tall grid
        assertEquals(BrainWidget.NARROW, short.s, .001f)
        assertEquals(178f, short.h * short.s, .01f)
        assertEquals(374f, BrainWidget.Fit(374f, 204f).w, .01f)       // at its own size, as drawn
    }

    @Test fun theSmallBrainKeeps48dpDownTo300dpWide() {
        for (width in listOf(300f, 320f, 347f)) for (height in listOf(160f, 178f, 189f, 205f, 220f, 250f, 300f)) {
            val (fit, all) = smallBrain(width, height)
            val got = reach(all, fit.s, fit.w, fit.h)
            for (z in got) assertTrue("${z.go} at $width x $height: ${z.w * fit.s} x ${z.h * fit.s} dp",
                z.w * fit.s >= 47.99f && z.h * fit.s >= 47.99f)
            for (a in got) for (b in got) if (a !== b) assertFalse("${a.go} and ${b.go}", meet(a, b))
        }
    }

    @Test fun theSmallTreeKeeps48dpDownTo300dpWide() {
        val fit = BrainWidget.Fit(300f, 189f)
        val all = SMALL_FRUITS.mapIndexed { i, (x, y) -> Zone(x - 24, y - 24 + fit.h - 204, 48f, 48f, "f$i", "f$i") } +
            Zone(2f, 155 + fit.h - 204, 148f, 48f, "ent", "ent")
        val got = reach(all, fit.s, fit.w, fit.h)
        for (z in got) assertTrue("${z.go}: ${z.w * fit.s} x ${z.h * fit.s} dp", z.w * fit.s >= 47.99f && z.h * fit.s >= 47.99f)
        for (a in got) for (b in got) if (a !== b) assertFalse("${a.go} and ${b.go}", meet(a, b))
    }

    @Test fun at080TheOldGridCouldNotHold() {
        // What the review found: drawn at 0.80, nodes 54 apart get 43 dp. The narrow size never draws there.
        val s = .80f
        val (a, b) = reach(listOf(Zone(2f, 2f, 48f, 48f, "a", "a"), Zone(56f, 2f, 48f, 48f, "b", "b")), s, 374f, 204f)
        assertTrue(a.w * s < 48f || b.w * s < 48f)
        assertTrue(BrainWidget.Fit(300f, 178f).s > s)
    }

    @Test fun theListIsMeasuredAtThePhonesOwnSize() {
        assertEquals(1.3f, BrainWidget.drawn(2f, 1f), .001f)          // the picture has a ceiling
        assertEquals(2f, BrainWidget.listed(2f, 1f), .001f)           // the list's real text has none
        assertEquals(2f / .92f, BrainWidget.listed(2f, .92f), .001f)
    }
}
