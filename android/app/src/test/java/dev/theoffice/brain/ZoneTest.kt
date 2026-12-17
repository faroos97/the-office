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
}
