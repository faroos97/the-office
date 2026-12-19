package dev.theoffice.brain

import android.graphics.Color
import android.graphics.Paint.Align
import android.graphics.Path
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/** A part of the picture that answers to a finger, in the picture's units. [go] is what it does. */
/** The small brain's nodes around its middle, at (80, 80), and the small tree's fruits. */
val SMALL_NODES = listOf(26f to 26f, 80f to 26f, 134f to 26f, 134f to 80f, 134f to 134f, 80f to 134f, 26f to 134f, 26f to 80f)
val SMALL_FRUITS = listOf(27f to 78f, 80f to 27f, 133f to 80f)

/** The words of the ground's buttons when two share the narrow column of a short small widget. */
private val SHORT = mapOf("La question" to "Lire", "Voir l'équipe" to "Équipe", "Réessayer" to "Relire", "Lecture…" to "…")

data class Zone(val x: Float, val y: Float, val w: Float, val h: Float, val go: String, val says: String)

/** The zones grown to 48 dp on the screen when the drawing is drawn at [s] of its size, inside [w] x [h]
 *  (drawing units). Two zones that did not touch still do not: they share the gap between them. */
private fun cut(mid: Float, from: Float, to: Float, most: Float) =
    if (to - from < 2 * most + 1) mid else mid.coerceIn(from + most + .25f, to - most - .25f)

fun reach(all: List<Zone>, s: Float, w: Float, h: Float): List<Zone> {
    val most = 48 / s
    val out = all.map { z ->
        val zw = maxOf(z.w, minOf(most, w)); val zh = maxOf(z.h, minOf(most, h))
        floatArrayOf((z.x - (zw - z.w) / 2).coerceIn(0f, w - zw), (z.y - (zh - z.h) / 2).coerceIn(0f, h - zh), zw, zh)
    }
    for (i in all.indices) for (j in all.indices) {
        if (i == j) continue
        val a = all[i]; val b = all[j]; val p = out[i]; val q = out[j]
        val meet = minOf(p[0] + p[2], q[0] + q[2]) > maxOf(p[0], q[0]) && minOf(p[1] + p[3], q[1] + q[3]) > maxOf(p[1], q[1])
        if (!meet) continue
        // The gap is shared, but the one that has room gives way so the other keeps its 48 dp,
        // and a quarter of a unit stays free on each side so rounding never joins them.
        if (a.y + a.h <= b.y) {                       // a above b
            val cut = cut((a.y + a.h + b.y) / 2, p[1], q[1] + q[3], most)
            if (p[1] + p[3] > cut - .25f) p[3] = cut - .25f - p[1]
            if (q[1] < cut + .25f) { q[3] -= cut + .25f - q[1]; q[1] = cut + .25f }
        } else if (a.x + a.w <= b.x) {                // a left of b
            val cut = cut((a.x + a.w + b.x) / 2, p[0], q[0] + q[2], most)
            if (p[0] + p[2] > cut - .25f) p[2] = cut - .25f - p[0]
            if (q[0] < cut + .25f) { q[2] -= cut + .25f - q[0]; q[0] = cut + .25f }
        }
    }
    // One still short of 48 dp grows on a side where nothing is.
    fun free(i: Int, r: FloatArray) = r[0] >= 0 && r[1] >= 0 && r[0] + r[2] <= w && r[1] + r[3] <= h &&
        out.indices.none { j -> j != i && minOf(r[0] + r[2], out[j][0] + out[j][2]) > maxOf(r[0], out[j][0]) - .5f &&
            minOf(r[1] + r[3], out[j][1] + out[j][3]) > maxOf(r[1], out[j][1]) - .5f }
    for (i in out.indices) for (axis in 0..1) {
        val p = out[i]
        var need = most - p[2 + axis]
        for (side in 0..1) {
            if (need <= 0) break
            var step = need
            while (step > .1f) {
                val r = p.copyOf(); r[2 + axis] += step; if (side == 0) r[axis] -= step
                if (free(i, r)) { r.copyInto(p); need -= step; break }
                step /= 2
            }
        }
    }
    return all.mapIndexed { i, z -> z.copy(x = out[i][0], y = out[i][1], w = out[i][2], h = out[i][3]) }
}

/** One line of what scrolls. [kind] picks the layout; [size] is in sp. */
data class Row(val kind: String, val text: String = "", val sub: String = "", val size: Float = 15f, val top: Float = 0f,
               val icon: Int = 0, val hot: Boolean = false, val bad: Boolean = false, val go: String = "",
               val buttons: List<Pair<String, String>> = emptyList())

/** What one size of the widget shows: zones over the picture and, when something is open, rows in [box]. */
class Shown(val zones: List<Zone>, val rows: List<Row>, val box: FloatArray?, val hot: Boolean)

data class Fruit(val num: Int, val sign: String, val text: String, val since: Long, val state: String)

/** All that the drawing depends on. */
class Facts(
    val board: Board?, val paired: Boolean, val removed: Boolean, val problem: String, val given: List<Given>,
    val shut: Shut?, val look: Look, val now: Long, val reading: Boolean = false,
) {
    /** Nothing can be answered: the PC did not reply, or its own widget stopped. */
    val old = board == null || problem.isNotEmpty() || board.late
    val waiting = board?.waiting.orEmpty().filter { c -> given.none { it.num == c.num } }
    val pulls = board?.pulls.orEmpty()
    val dues = board?.dues.orEmpty()

    /** The chosen question: the one touched, else the one that waits for the longest. */
    val done = given.firstOrNull { it.num == look.q }
    val chosen = if (done != null) null else waiting.firstOrNull { it.num == look.q } ?: waiting.firstOrNull()

    /** What hangs in the tree, three at most, always with the chosen one, the oldest first. */
    val fruits: List<Fruit> = run {
        val kept = listOfNotNull(done)
        val open = (listOfNotNull(chosen) + waiting).distinct().take(3 - kept.size)
        val more = given.filter { it !in kept }.take(3 - kept.size - open.size)
        (open.map { Fruit(it.num, if (it.question) "?" else "!", it.text, it.created, if (old) "old" else "") } +
            (kept + more).map { Fruit(it.num, if (it.kind == "question") "?" else "!", "${it.title} : ${it.say}. ${it.text}", it.created, "done") })
            .sortedWith(compareBy({ it.since }, { it.num }))
    }

    val center = board?.center ?: Dept("", "Entreprise", "Entreprise", emptyList())

    /** The eight departments that have a place, in the PC's order. One that waits always has one. */
    val around: List<Dept> = board?.around.orEmpty().let { all ->
        val first = all.sortedBy { if (waits(it.id).isEmpty()) 1 else 0 }.take(8)
        all.filter { it in first }
    }
    val dept: Dept = (around + center).let { all ->
        all.firstOrNull { it.id == look.d } ?: waiting.firstOrNull()?.let { c -> all.firstOrNull { it.id == c.dept } }
            ?: around.maxByOrNull { it.busy }?.takeIf { it.busy > 0 } ?: center
    }
    val busy = board?.depts.orEmpty().sumOf { it.busy }
    val known = !old && board?.known == true

    fun waits(id: String) = waiting.filter { it.dept == id }
    fun name(id: String) = board?.depts?.firstOrNull { it.id == id } ?: center
    fun card(num: Int) = board?.cards?.firstOrNull { it.num == num }
    fun since(at: Long) = Words.span(now - (board?.shift ?: 0) - at)
    fun read(long: Boolean) = board?.let { Words.read(it.time, now, long) } ?: "jamais lu"
}

/** The widget itself: the tree or the brain, planted in a ground that asks and answers. */
class Scene(private val f: Facts, private val pen: Pen, private val w: Float, private val h: Float, private val big: Boolean,
            private val s: Float = 1f) {
    private val zones = ArrayList<Zone>()
    private val rows = ArrayList<Row>()
    private var box: FloatArray? = null
    private val of = pen.of
    private val ox = (w - 374) / 2                       // the drawing stays in the middle of a wide widget
    private val drop = if (big) 0f else h - 204          // and at the bottom of a tall small one
    private val me = f.look.view == "moi"
    private val open = f.look.open.lastOrNull()

    /** The ground is blue only when what it shows waits for the operator. */
    private val hot = f.paired && !f.old && when {
        open == null -> if (me) f.chosen != null else f.waits(f.dept.id).isNotEmpty()
        open.startsWith("q:") || open.startsWith("qd:") -> f.waiting.any { it.num == open.num() }
        open.startsWith("dep:") -> f.waits(open.drop(4)).isNotEmpty()
        open == "att" -> f.waiting.isNotEmpty()
        else -> false
    }
    private val ground = if (hot) of.ask else of.ink
    private val on = if (hot) Color.WHITE else of.paper

    private fun String.num() = substringAfter(':').substringBefore(':').toIntOrNull() ?: 0

    fun draw(): Shown {
        pen.c.drawColor(of.paper)
        when {
            !f.paired -> unpaired()
            open != null -> opened(open)
            me -> if (big) treeBig() else treeSmall()
            else -> if (big) brainBig() else brainSmall()
        }
        return Shown(zones, rows, box, hot)
    }

    private fun zone(x: Float, y: Float, w: Float, h: Float, go: String, says: String) {
        zones += Zone(x, y, w, h, go, says)
    }

    private fun path(make: Path.() -> Unit) = Path().apply(make)

    // -------- pieces of the drawing
    private fun hill(g: Float) = pen.path(if (big) path {
        val x = w / 374
        moveTo(0f, g + 9); cubicTo(70 * x, g - 1, 130 * x, g - 4, 187 * x, g - 4); cubicTo(244 * x, g - 4, 304 * x, g - 1, w, g + 9)
        lineTo(w, h); lineTo(0f, h); close()
    } else path {
        // A short small brain has its switch at the right: the hill goes down to uncover its bottom row.
        val d = if (short) max(drop, h - 160) else drop
        moveTo(0f, 158 + d); cubicTo(60f, 151 + d, 151f, 172 + d, 153f, 122 + d); cubicTo(155f, 82 + d, 146f, 40 + d, 170f, d)
        lineTo(170f, 0f); lineTo(w, 0f); lineTo(w, h); lineTo(0f, h); close()
    }, ground)

    private fun trunk(x: Float, y: Float, l: Float, up: Float) = pen.path(path {
        moveTo(x - l * 1.15f, y); cubicTo(x - l * .62f, y - 4, x - l * .5f, y - up * .3f, x - l * .42f, y - up)
        lineTo(x + l * .42f, y - up); cubicTo(x + l * .5f, y - up * .3f, x + l * .62f, y - 4, x + l * 1.15f, y); close()
    }, of.ink)

    private fun fruit(x: Float, y: Float, r: Float, state: String, sign: String, chosen: Boolean, text: Float = r * 1.15f) {
        if (state.isNotEmpty()) {
            pen.dot(x, y, r, of.paper)
            pen.ring(x, y, r, of.ink, 2.6f, state == "old")
            if (chosen) pen.ring(x, y, r + 5, of.ink, 2.2f)
            if (state == "done") pen.icon(R.drawable.ic_ok, x - r * .75f, y - r * .75f, r * 1.5f, of.ink)
            else pen.word(sign, x, y, text, of.ink, still = true)
            return
        }
        pen.dot(x, y, r + if (chosen) 5.5f else 3f, of.paper)
        if (chosen) pen.ring(x, y, r + 5.5f, of.ask, 2.6f)
        pen.dot(x, y, r, of.ask)
        pen.word(sign, x, y, text, Color.WHITE, still = true)
    }

    private class Calm(val p: Curve, val wide: Float, val twigs: List<FloatArray>, val leaf: Float)

    private fun tree(at: List<Pair<Float, Float>>, arms: List<Curve>, wide: Float, r: Float, calm: List<Calm>) {
        for (c in calm) {
            pen.rib(c.p, c.wide, 2f, of.ink)
            for (t in c.twigs) pen.twig(c.p, t[0], t[1].toInt(), t[2], if (t.size > 3) t[3].toInt() else 4, c.leaf)
        }
        val n = f.fruits.size
        arms.forEachIndexed { i, p -> pen.rib(p, wide, if (i < n) 5f else 2.5f, of.ink, .85f) }
        for (p in arms.drop(n)) {
            for (j in 0 until 8) pen.twig(p, .46f + j * .075f, if (j % 2 == 1) 1 else -1, wide * .72f, 4, wide * .42f)
            pen.twig(p, 1f, 0, wide * .45f, 4, wide * .42f)
        }
        val picked = f.done?.num ?: f.chosen?.num
        f.fruits.forEachIndexed { i, x -> if (x.state.isEmpty() && x.num != picked) pen.sap(arms[i].from(.42f), wide * .36f, wide * .22f) }
        val k = f.fruits.indexOfFirst { it.num == picked }
        if (k >= 0 && f.fruits[k].state.isEmpty()) {
            pen.rib(arms[k], wide * .44f + 5, wide * .26f + 5, of.ink)
            pen.rib(arms[k], wide * .44f, wide * .26f, of.ask)
        }
        f.fruits.forEachIndexed { i, x -> fruit(at[i].first, at[i].second, if (i == k) r + 3 else r, x.state, x.sign, i == k && !f.old) }
    }

    private fun fruitZones(at: List<Pair<Float, Float>>, half: Float, dx: Float, dy: Float) {
        val picked = f.done?.num ?: f.chosen?.num
        f.fruits.forEachIndexed { i, x ->
            zone(at[i].first - half + dx, at[i].second - half + dy, half * 2, half * 2, (if (f.old || x.num == picked) "q:" else "sel:") + x.num, x.text)
        }
    }

    // -------- the top of the large size
    private fun header() {
        val n = f.waiting.size
        val wide = if (pen.fs > 1.1f) (if (me) 156f else 104f) else if (me) 132f else 88f
        val x = w - wide - 8
        if (f.board == null || n == 0) {
            val t = if (f.board == null) "Pas encore lu" else if (f.board.onPc > 0) "Rien à répondre ici" else "Rien ne t'attend"
            pen.word(t, 16f, 22f, 18f, of.ink, most = x - 24, from = Align.LEFT)
        } else {
            val s = if (pen.fs > 1.1f) 50f else 46f
            pen.word("$n", 16f, 6 + s * .52f, s, of.ink, still = true, from = Align.LEFT)
            val end = 16 + pen.wide("$n", s / pen.fs, 700)
            pen.word(if (n > 1) "t'attendent" else "t'attend", end + 6, 6 + s * .8f, 16f, of.ink, most = x - end - 16, from = Align.LEFT)
        }
        zone(8f, 4f, 136f, 48f, "att", (if (n > 0) "$n ${if (n > 1) "t'attendent" else "t'attend"}" else "Rien ne t'attend") + ", ${f.read(true)}. Tout voir")
        pen.box(x, 8f, wide, 40f, of.mat, true)
        switch(x, 28f, wide, of.ink)
        zone(x, 4f, wide, 48f, if (me) "ent" else "moi", if (me) "Voir le cerveau de l'entreprise" else "Voir mon arbre")
    }

    private fun switch(x: Float, y: Float, wide: Float, colour: Int) {
        val name = if (me) "Entreprise" else "Moi"
        val s = 20 * min(pen.fs, 1.1f)
        val all = s + 6 + pen.wide(name, 14f, 700)
        pen.icon(if (me) R.drawable.ic_brain else R.drawable.ic_me, x + (wide - all) / 2, y - s / 2, s, colour)
        pen.word(name, x + (wide - all) / 2 + s + 6, y, 14f, colour, from = Align.LEFT)
    }

    private fun switchSmall() {
        switch(2f, 179 + drop, 148f, on)
        zone(2f, 155 + drop, 148f, 48f, if (me) "ent" else "moi", if (me) "Voir le cerveau de l'entreprise" else "Voir mon arbre")
    }

    // -------- the tree
    private fun treeBig() {
        val g = 232f
        val at = listOf(58f to 112f, 180f to 66f, 314f to 112f)
        pen.c.save()
        pen.c.translate(ox, 0f)
        trunk(187f, g + 4, 32f, 32f)
        tree(at, BIG_ARMS, 30f, 21f, listOf(
            Calm(curve(186, 160, 160, 130, 140, 110, 118, 92), 8f, listOf(curve(.45, 1, 16), curve(.6, -1, 18), curve(.8, 1, 16), curve(1, 0, 12)), 13f),
            Calm(curve(188, 160, 214, 130, 232, 108, 256, 96), 8f, listOf(curve(.45, -1, 16), curve(.6, 1, 18), curve(.8, -1, 16), curve(1, 0, 12)), 13f),
            Calm(curve(188, 150, 206, 110, 214, 96, 222, 76), 6f, listOf(curve(.6, -1, 14), curve(.8, 1, 14), curve(1, 0, 10)), 12f),
            Calm(curve(186, 150, 166, 118, 158, 104, 146, 82), 6f, listOf(curve(.6, 1, 12), curve(.8, -1, 14), curve(1, 0, 10)), 12f)))
        if (f.board != null) {
            val pr = curve(200, 206, 232, 186, 262, 196, 290, 176)
            pen.rib(pr, 8f, 2f, of.ink)
            pen.leaves(pr, f.pulls.size, .36f, 16f)
            pen.rib(curve(176, 208, 146, 190, 112, 200, 92, 182), 7f, 2f, of.ink)
            for (i in 0 until min(2, f.dues.size)) {
                pen.dot(88f - i * 15, 180f + i * 8, 6.5f, of.paper)
                pen.ring(88f - i * 15, 180f + i * 8, 6.5f, of.ink, 2.3f)
            }
            pen.word(Words.count(f.dues.size, "échéance"), 14f, 200 + 15 * pen.fs, 14f, of.ink, 500, from = Align.LEFT)
            pen.word("${f.pulls.size} PR", 306f, 195f, 14f, of.ink, 500, from = Align.LEFT)
        }
        pen.c.restore()
        hill(g)
        fruitZones(at, 29f, ox, 0f)
        if (f.board != null) {
            zone(2 + ox, 166f, 120f, 56f, "ech", "Ouvrir les échéances : ${f.dues.size}")
            zone(252 + ox, 158f, 120f, 60f, "prs", "Ouvrir les PR : ${f.pulls.size}")
        }
        header()
        groundMe()
    }

    private fun treeSmall() {
        val at = SMALL_FRUITS
        pen.c.save()
        pen.c.translate(0f, drop)
        trunk(76f, 162f, 21f, 22f)
        tree(at, SMALL_ARMS, 20f, 15f, listOf(
            Calm(curve(76, 110, 60, 84, 52, 70, 44, 48), 6f, listOf(curve(.5, 1, 9, 3), curve(.75, -1, 9, 3), curve(1, 0, 8, 3)), 10f),
            Calm(curve(76, 110, 92, 84, 98, 70, 108, 48), 6f, listOf(curve(.5, -1, 9, 3), curve(.75, 1, 9, 3), curve(1, 0, 8, 3)), 10f)))
        pen.c.restore()
        hill(0f)
        fruitZones(at, 24f, 0f, drop)
        switchSmall()
        groundMe()
    }

    // -------- the brain, from the side, on its stem
    private fun side(x: Float, y: Float, wide: Float, tall: Float) {
        pen.c.save()
        pen.c.translate(x, y)
        pen.c.scale(wide / 342, tall / 172)
        for (p in listOf(BACK, FRONT)) {
            pen.path(p, of.mat)
            pen.stroke(p, of.fold, 3.2f)
        }
        for (p in FOLDS) pen.stroke(p, of.fold, 3.2f)
        pen.c.restore()
    }

    private fun axon(x: Float, y: Float, cx: Float, cy: Float, w0: Float, w1: Float, colour: Int, bend: Float) {
        val dx = cx - x; val dy = cy - y
        pen.rib(curve(x, y, x + dx * .35f - dy * bend, y + dy * .35f + dx * bend, x + dx * .7f - dy * bend, y + dy * .7f + dx * bend, cx, cy),
            w0, w1, colour, 1.5f)
    }

    private fun dendrites(x: Float, y: Float, to: Float, r: Float, n: Int) {
        for (i in 0 until n) {
            val g = to + PI.toFloat() + (i - (n - 1) / 2f) * (4.4f / n); val l = r + 9 + i % 2 * 5
            val e = g + if (i % 2 == 1) .22f else -.22f
            pen.rib(curve(x, y, x + cos(g) * l * .4f, y + sin(g) * l * .4f, x + cos(g) * l * .7f, y + sin(g) * l * .7f, x + cos(e) * l, y + sin(e) * l),
                7f, 1.1f, of.ink)
        }
    }

    private fun cell(x: Float, y: Float, r: Float) {
        pen.dot(x, y, r, of.sheet)
        pen.ring(x, y, r, of.ink, 2.6f)
    }

    private fun net(at: List<Pair<Float, Float>>, cx: Float, cy: Float, k: Float, stem: Curve) {
        val here = f.dept.id
        pen.rib(stem, 16 * k, 30 * k, of.ink)
        f.around.forEachIndexed { i, d ->
            val (x, y) = at[i]; val n = f.waits(d.id).size; val on = d.id == here && !f.old
            axon(x, y, cx, cy, (if (n > 0 || on) 13 else 8) * k, 3 * k + 1, of.ink, if (i % 2 == 1) .12f else -.12f)
            dendrites(x, y, atan2(cy - y, cx - x), (if (n > 0) 16 else 10) * k - if (k < 1) 5 else 1, 6)
        }
        f.around.forEachIndexed { i, d ->
            val (x, y) = at[i]; val n = f.waits(d.id).size; val on = d.id == here && !f.old; val r = (if (n > 0) 16 else 10) * k
            if (n > 0 && !f.old) axon(x, y, cx, cy, 7 * k, if (on) 5 * k else 1f, of.ask, if (i % 2 == 1) .12f else -.12f)
            if (n > 0) fruit(x, y, if (on) r + 1 else r, if (f.old) "old" else "", "$n", on, 18.4f * k.coerceAtLeast(.76f)) else cell(x, y, r)
            if (n == 0 && on) {
                pen.ring(x, y, r + 5, of.ink, 2.6f)
                pen.dot(x, y, r * .45f, of.ink)
            }
        }
        val lit = !f.old && f.waits(here).isNotEmpty()
        pen.dot(cx, cy, 21 * k, of.ink)
        if (lit) {
            pen.rib(stem, 7 * k, 13 * k, of.ask)
            pen.ring(cx, cy, 21 * k, of.ask, 3f)
        } else if (here.isEmpty() && !f.old) pen.ring(cx, cy, 21 * k + 4, of.ink, 2.6f)
        pen.dot(cx, cy, 19 * k, of.ink)
        if (f.known) pen.path(path { moveTo(cx - 13 * k, cy - 6 * k); lineTo(cx - 13 * k, cy + 6 * k); lineTo(cx - 3 * k, cy); close() }, of.paper)
        pen.word(if (f.known) "${f.busy}" else "?", cx + if (f.known) 6 * k else 0f, cy, 18 * k, of.paper, still = true)
        val own = f.waits("").size                       // what the center itself asks
        if (own > 0) fruit(cx + 17 * k, cy - 17 * k, 9.5f, if (f.old) "old" else "", "$own", false, 14f)
    }

    private fun said(d: Dept): String {
        val n = f.waits(d.id).size
        return d.label + if (n > 0) ", $n ${if (n > 1) "choses t'attendent" else "chose t'attend"}" else ""
    }

    private fun pick(d: Dept) = (if (f.old || d.id == f.dept.id) "dep:" else "dsel:") + d.id

    private fun brainBig() {
        val xs = listOf(50f, 140f, 240f, 328f)
        val at = xs.mapIndexed { i, x -> x to if (i == 0 || i == 3) 100f else 92f } +
            xs.indices.reversed().map { xs[it] to if (it == 0 || it == 3) 153f else 161f }
        pen.c.save()
        pen.c.translate(ox, 0f)
        side(6f, 50f, 362f, 196f)
        net(at, 190f, 130f, 1f, curve(190, 130, 190, 170, 194, 210, 198, 266))
        f.around.forEachIndexed { i, d ->
            val bold = f.waits(d.id).isNotEmpty() || d.id == f.dept.id
            val s = pen.fit(d.short, 88f, 14f, 14 / pen.fs, if (bold) 700 else 500)
            pen.word(d.short, at[i].first, if (i < 4) 57 + 9 * pen.fs else 207 - 9 * pen.fs, s, of.ink, if (bold) 700 else 500, 92f, of.mat)
        }
        pen.c.restore()
        hill(256f)
        f.around.forEachIndexed { i, d ->
            val x = at[i].first; val up = i < 4
            // The two inner columns stop where the middle cell starts.
            val left = if (x == 240f) 214f else x - 44; val right = if (x == 140f) 166f else x + 44
            zone(left + ox, if (up) 55f else 130f, right - left, if (up) 74f else 77f, pick(d), said(d))
        }
        zone(166 + ox, 106f, 48f, 48f, pick(f.center), said(f.center))
        header()
        groundFirm()
    }

    private fun brainSmall() {
        // 54 apart, so each node keeps 48 dp of touch on a narrow screen; half the drop only,
        // so the bottom row stays clear of the switch.
        val at = SMALL_NODES
        pen.c.save()
        pen.c.translate(0f, lift)
        side(0f, 6f, 160f, 154f)
        net(at, 80f, 80f, .72f, curve(80, 80, 104, 92, 124, 108, 170, 106))
        pen.c.restore()
        hill(0f)
        f.around.forEachIndexed { i, d -> zone(at[i].first - 24, at[i].second - 24 + lift, 48f, 48f, pick(d), said(d)) }
        zone(56f, 56 + lift, 48f, 48f, pick(f.center), said(f.center))
        if (!short) switchSmall()
        groundFirm()
    }

    // -------- the ground, at rest
    private val gx = if (big) 14f else 170f
    private val gw = if (big) w - 28 else w - 176

    private fun button(x: Float, y: Float, wide: Float, go: String, name: String, first: Boolean) {
        pen.box(x, y, wide, 48f, on, first)
        val c = if (first) ground else on
        val s = if (name == "Écrire") 18 * pen.fs else 0f
        if (s > 0 && pen.wide(name, 16f, 700) + s + 7 > wide - 12) {     // too narrow for the word: the pencil alone
            pen.icon(R.drawable.ic_write, x + (wide - s) / 2, y + 24 - s / 2, s, c)
        } else if (s > 0) {
            val all = pen.wide(name, 16f, 700) + s + 7
            pen.icon(R.drawable.ic_write, x + (wide - all) / 2, y + 24 - s / 2, s, c)
            pen.word(name, x + (wide - all) / 2 + s + 7, y + 24, 16f, c, from = Align.LEFT)
        } else pen.word(name, x + wide / 2, y + 24, 16f, c, most = wide - 8)
        zone(x, y, wide, 48f, go, name)
    }

    private fun buttons(all: List<Pair<String, String>>, x: Float, y: Float, wide: Float) {
        val one = (wide - (all.size - 1) * 8) / all.size
        all.forEachIndexed { i, (go, name) -> button(x + i * (one + 8), y, one, go, name, i == 0) }
    }

    private fun low(all: List<Pair<String, String>>) =
        buttons(if (short && !me && all.size < 2) all.map { (go, l) -> go to (SHORT[l] ?: l) } + ("moi" to "Moi") else all,
            if (big) 14f else 172f, if (big) h - 59 else h - 56, if (big) w - 28 else w - 180)

    /** A small brain too short for its switch under the bottom row: the switch goes to the ground. */
    private val short = !big && !me && 134 + lift + 72 / s + .25f > h

    /** How far the small brain comes down: half the drop, never up (its top row is at the edge already). */
    private val lift get() = max(0f, drop / 2)

    private class Say(val text: String, val size: Float, val most: Int)

    private fun block(go: String, label: String, title: Say, body: Say?, all: List<Pair<String, String>>, says: String) {
        val top = if (!big) 6f else if (me) 244f else 265f
        val end = if (big) h - 62 else h - 60
        zone(gx, top, gw, end - top, go, says)
        var y = top + if (big) 2 else 4
        val at = f.read(big)
        val right = pen.wide(at, 14f, 400)
        pen.word(at, gx + gw - 2, y + pen.tall(14f) / 2, 14f, on, 400, from = Align.RIGHT)
        pen.word(label, gx + 2, y + pen.tall(14f) / 2, 14f, on, 500, gw - 12 - right, from = Align.LEFT)
        y = pen.text(title.text, gx + 2, y + pen.tall(14f) + 3, gw - 4, title.size, 700, on, title.most)
        if (body != null) pen.text(body.text, gx + 2, y + if (body.size == 14f) 2 else 3, gw - 4, body.size, 400, on, body.most)
        low(all)
    }

    private fun retry() = "read" to if (f.reading) "Lecture…" else "Réessayer"

    /** The next question's button: how many are left, when the words fit. */
    private fun next(n: Int, room: Float) = "Suivante, il en reste $n".takeIf { pen.wide(it, 16f, 700) <= room } ?: "Suivante ($n)"

    private fun mute() = block("pc", if (f.board == null) "Pas encore lu" else "Pas à jour", Say(OUT, if (big) 22f else 18f, 1),
        Say(if (big && f.board != null) "Le dessin a pu changer. Réponse impossible tant que le PC ne répond pas." else "Réponse impossible pour l'instant.", 15f, 2),
        listOf(retry()), "$OUT. Voir pourquoi")

    private fun groundMe() {
        if (f.old) return mute()
        val g = f.done
        if (g != null) {
            val n = f.waiting.size
            return block("q:${g.num}", f.name(g.dept).short, Say(g.title, if (big) 26f else 22f, 1),
                Say(if (g.state == "unsure") "Le PC n'a pas dit s'il a pris « ${g.say} »." else "${g.say}. ${g.text}", 15f, 2),
                listOf(if (n > 0) "next" to next(n, (if (big) w - 28 else w - 180) - 16) else "ent" to "Voir l'entreprise"),
                "${g.title} : ${g.say}. ${g.text}")
        }
        val c = f.chosen ?: return calm()
        val why = c.detail.replace('\n', ' ').ifEmpty { NO_WHY }
        val qs = if (big) 20f else 16f
        val nq = pen.lines(c.text, gw - 4, qs, 700); val nc = pen.lines(why, gw - 4, 14f, 400)
        val free = (if (big) h - 304 else h - 66) - (if (big) 2 else 4) - pen.tall(14f) - 6
        val room = h - if (big) 419 else 204              // a taller widget may show more lines
        val most = 3 + (room / pen.tall(qs)).toInt(); val more = 2 + (room / pen.tall(14f)).toInt()
        // Answered from here only when the whole question and its context are under the eyes.
        val whole = nc <= more && nq <= most && pen.tall(qs, nq) + pen.tall(14f, nc) <= free
        val mq = minOf(nq, most, (free / pen.tall(qs)).toInt())
        val mc = minOf(nc, more, ((free - pen.tall(qs, mq)) / pen.tall(14f)).toInt())
        val name = f.name(c.dept).short + if (c.question) "" else ", bloqué"
        block("q:${c.num}", name, Say(c.text, qs, mq), Say(why, 14f, mc),
            if (!whole) listOf("q:${c.num}" to "Lire et répondre") else ways(c),
            "Lire en entier : ${c.text}")
    }

    private fun ways(c: Card) = c.ways.map { how ->
        "say:${c.num}:$how" to when (how) { "oui" -> "Oui"; "non" -> "Non"; "fait" -> "C'est fait"; else -> "Écrire" }
    }

    private fun calm() {
        val due = f.dues.firstOrNull(); val pc = f.board?.onPc ?: 0
        val prs = "prs" to "${f.pulls.size} PR"
        if (pc > 0) return block("att", "Moi", Say(if (big) "${Words.count(pc, "question")} à voir sur le PC" else "Rien à répondre ici", if (big) 20f else 16f, 2),
            Say(if (big) "On ne peut pas y répondre d'ici." else "${Words.count(pc, "question")} sur le PC", 15f, 2),
            if (big) listOf("ech" to Words.count(f.dues.size, "échéance"), prs) else listOf("att" to "Voir"), "$pc à voir sur le PC")
        if (due == null) return block("att", "Moi", Say("Rien ne t'attend", if (big) 20f else 18f, 1), Say("Aucune échéance notée.", 15f, 2),
            listOfNotNull(("ent" to "Voir l'entreprise").takeIf { big || f.pulls.isEmpty() }, prs.takeIf { f.pulls.isNotEmpty() }), "Rien ne t'attend")
        block("ech", if (big) "Prochaine échéance" else "Moi", if (big) Say(due.text, 20f, 2) else Say("Rien ne t'attend", 18f, 1),
            Say(if (big) Words.day(due.due) else "Échéance : ${Words.day(due.due).replaceFirstChar { it.lowercase() }}", 15f, 2),
            listOf("ech" to Words.count(f.dues.size, "échéance")) + if (big) listOf(prs) else emptyList(), "Ouvrir les échéances")
    }

    private fun groundFirm() {
        if (f.old) return mute()
        val d = f.dept; val q = f.waits(d.id).firstOrNull()
        val chief = d.agents.firstOrNull { it.chief }
        val name = if (big) d.label else d.short
        val who = when {
            !f.known -> "Le tableau des agents est éteint sur le PC."
            chief != null -> "${chief.name} : ${chief.says.replaceFirstChar { it.lowercase() }}"
            d.agents.isEmpty() -> "Aucun agent ici."
            else -> Words.count(d.agents.size, "agent")
        }
        block("dep:${d.id}", if (!f.known) "État inconnu" else "${d.busy} au travail" + if (big) " sur ${d.agents.size}" else "",
            Say(name, pen.fit(name, gw - 4, if (big) 22f else 18f, 14f, 700), 1), Say(who, 15f, if (pen.fs > 1.1f && big) 1 else 2),
            if (q != null) (if (big) listOf("dq:${d.id}:${q.num}" to "Lire la question", "dep:${d.id}" to "L'équipe") else listOf("dq:${d.id}:${q.num}" to "La question"))
            else listOf("dep:${d.id}" to "Voir l'équipe"), said(d))
    }

    // -------- the ground risen: it takes the place of the drawing
    private fun rise(end: () -> Unit, back: String, body: List<Row>, all: List<Pair<String, String>> = emptyList(),
                     dead: Boolean = false, must: Boolean = false) {
        val t = if (big) 62f else 54f
        pen.c.save()
        pen.c.translate(w - 374, 0f)
        end()
        pen.c.restore()
        pen.path(path { moveTo(0f, t + 8); cubicTo(80f, t - 3, w - 84, t - 3, w, t + 8); lineTo(w, h); lineTo(0f, h); close() }, ground)
        pen.icon(R.drawable.ic_back, 12f, 16f, 22f, of.ink)
        pen.word(back, 40f, 27f, 15f, of.ink, most = 180f, from = Align.LEFT)
        zone(4f, 2f, 230f, 50f, "back", "Retour : $back")
        val top = t + if (big) 14 else 9
        val low = if (big) 72f else 58f
        rows += body
        if (dead) {
            val y = h - (if (big) 82 else 76) + 4
            pen.word("$OUT, réponse impossible.", 14f, y + pen.tall(14f) / 2, 14f, on, 700, w - 28, from = Align.LEFT)
            val one = (w - 28 - (all.size - 1) * 8) / all.size
            all.forEachIndexed { i, (_, name) ->
                val x = 14 + i * (one + 8); val by = h - if (big) 52 else 48
                pen.box(x, by, one, 40f, on, full = false, dashed = true)
                pen.word(name, x + one / 2, by + 20, 16f, on, 400, one - 6)
            }
            zone(14f, y - 4, w - 28, h - y, "pc", "Réponse impossible, le PC ne répond pas. Voir pourquoi")
            box = floatArrayOf(16f, top, w - 32, h - low - 24 - top)
        } else if (all.isNotEmpty() && (!must || tall(body) <= h - low - top)) {
            buttons(all, 14f, h - if (big) 62 else 54, w - 28)
            box = floatArrayOf(16f, top, w - 32, h - low - top)
        } else {
            // The buttons come after the last word: nobody answers what they did not scroll through.
            if (all.isNotEmpty()) rows += Row("buttons", buttons = all)
            box = floatArrayOf(16f, top, w - 32, h - top)
        }
    }

    /** How tall the rows of a question are, with a margin for the launcher's own measuring. */
    private fun tall(body: List<Row>) = body.sumOf { r ->
        (r.top + pen.listTall(r.text, w - 36, r.size, if (r.kind == "body") 400 else 700)).toDouble()
    }.toFloat() + 4

    /** Where Retour leads; [to] words it as a button, "Revenir au cerveau". */
    private fun back(to: Boolean = false): String = when (val l = f.look.open.dropLast(1).lastOrNull()) {
        null -> if (me) (if (to) "Revenir à l'arbre" else "L'arbre") else if (to) "Revenir au cerveau" else "Le cerveau"
        "prs" -> if (to) "Revenir aux PR" else "Les PR"
        "ech" -> if (to) "Revenir aux échéances" else "Échéances"
        "att" -> if (to) "Revenir à ce qui t'attend" else "Ce qui t'attend"
        else -> if (l.startsWith("dep:")) (if (to) "Revenir à " else "") + f.name(l.drop(4)).short else "Retour"
    }

    private fun endTree(x: Fruit) {
        val p = curve(300, 74, 302, 54, 322, 50, 318, 30); val q = curve(300, 74, 290, 50, 276, 40, 258, 30)
        pen.twig(curve(300, 74, 290, 50, 276, 40, 262, 30), .3f, 1, 10f, 3)
        pen.rib(q, 8f, 2f, of.ink)
        pen.twig(q, .7f, -1, 14f)
        pen.twig(q, 1f, 0, 12f)
        pen.rib(p, 24f, 13f, of.ink)
        if (x.state.isEmpty()) pen.rib(p, 16f, 8f, of.ask)
        fruit(320f, 27f, 18f, x.state, x.sign, false)
    }

    private fun endLeaf() {
        val p = curve(310, 76, 306, 50, 322, 40, 318, 14); val q = curve(308, 70, 290, 46, 276, 40, 256, 34)
        pen.rib(p, 16f, 3f, of.ink)
        pen.leaves(p, 7, .3f, 17f)
        pen.rib(q, 9f, 2f, of.ink)
        pen.leaves(q, 6, .3f, 15f)
    }

    private fun endCell(id: String) {
        val n = f.waits(id).size; val p = curve(318, 30, 322, 50, 310, 60, 314, 78)
        pen.rib(p, 12f, 20f, of.ink)
        dendrites(318f, 28f, PI.toFloat() / 2, if (n > 0) 16f else 12f, 7)
        if (n > 0 && !f.old) pen.rib(p, 6f, 11f, of.ask)
        if (n > 0) fruit(318f, 28f, 16f, if (f.old) "old" else "", "$n", false) else cell(318f, 28f, 12f)
    }

    private fun title(t: String, sub: String = "") = listOfNotNull(Row("title", t, size = if (big) 22f else 18f),
        sub.takeIf { it.isNotEmpty() }?.let { Row("body", it) })

    private fun opened(o: String) {
        val key = o.substringBefore(':'); val arg = o.substringAfter(':', "")
        when (key) {
            "q" -> question(o.num())
            "qd" -> detail(o.num())
            "dep" -> {
                val d = f.name(arg)
                rise({ endCell(d.id) }, back(), title(d.label, if (!f.known) "État des agents inconnu" else "${d.busy} au travail sur ${d.agents.size}") +
                    f.waits(d.id).map(::asks) + d.agents.mapIndexed { i, a ->
                        Row("item", a.name, (if (a.chief) "Chef. " else "") + if (f.known) a.says else "État inconnu",
                            icon = if (f.known) icon(a) else R.drawable.ic_ask, go = "ag:${d.id}:$i")
                    })
            }
            "ag" -> {
                val d = f.name(arg.substringBeforeLast(':')); val a = d.agents.getOrNull(arg.substringAfterLast(':').toIntOrNull() ?: -1)
                val state = if (!f.known) "État inconnu." else if (a == null) "Cet agent n'est plus là."
                else a.says + if (a.since > 0) " depuis ${f.since(a.since)}." else "."
                rise({ endCell(d.id) }, back(), title(a?.name ?: d.label) + Row("body", state, top = 8f) +
                    Row("body", (if (a?.chief == true) "Chef, " else "") + d.label, top = 8f),
                    f.waits(d.id).firstOrNull()?.takeIf { a?.state == "wait" }?.let { listOf("q:${it.num}" to "Ce qui t'attend ici") }.orEmpty())
            }
            "prs" -> rise(::endLeaf, back(), title(if (f.pulls.isEmpty()) "Aucune PR ouverte" else "${f.pulls.size} PR ${if (f.pulls.size > 1) "ouvertes" else "ouverte"}",
                if (f.board?.prError == true) "GitHub n'a pas répondu au PC pour au moins un dépôt." else "") +
                f.pulls.map { Row("item", it.title, about(it), icon = checks(it), bad = it.ci == "ko", go = "pr:${it.repo}:${it.number}") })
            "pr" -> {
                val p = f.pulls.firstOrNull { "${it.repo}:${it.number}" == arg }
                if (p == null) rise(::endLeaf, back(), title("PR fermée", "Elle n'est plus dans les PR ouvertes."))
                else rise(::endLeaf, back(), title(p.title) + listOf(about(p), p.what, p.why).filter { it.isNotEmpty() }.map { Row("body", it, top = 8f) },
                    if (p.link != null) listOf("web:$arg" to "Ouvrir dans GitHub") else emptyList())
            }
            "ech" -> rise(::endLeaf, back(), title(if (f.dues.isEmpty()) "Aucune échéance" else Words.count(f.dues.size, "échéance")) +
                f.dues.map { Row("item", it.text, Words.day(it.due), icon = R.drawable.ic_date, go = "ec:${it.num}") })
            "ec" -> {
                val c = f.card(o.num())
                rise(::endLeaf, back(), if (c == null) title("Échéance réglée", "Elle n'est plus dans la liste.") else title(c.text) +
                    listOf(Words.day(c.due), c.detail).filter { it.isNotEmpty() }.map { Row("body", it, top = 8f) })
            }
            "att" -> {
                val n = f.waiting.size; val pc = f.board?.onPc ?: 0
                rise(::endLeaf, back(), title(if (n > 1) "$n t'attendent" else if (n == 1) "1 t'attend" else "Rien ne t'attend ici",
                    f.read(true).replaceFirstChar { it.uppercase() } + if (pc > 0) ". ${Words.count(pc, "question")} de plus à voir sur le PC" else "") +
                    f.waiting.map(::asks), listOf("read" to if (f.reading) "Lecture…" else "Relire maintenant"))
            }
            else -> rise(::endLeaf, back(), title(if (f.old) OUT else "Le PC répond") +
                Row("body", if (f.old) (if (f.board?.late == true && f.problem.isEmpty()) "Le widget du PC ne suit plus." else f.problem.ifEmpty { "Aucune lecture pour l'instant." }) +
                    " Tu ne peux pas répondre pour l'instant." else "Le widget relit le PC environ toutes les 15 minutes.", top = 8f) +
                listOfNotNull(f.board?.let { Row("body", "Dernière lecture : ${f.read(true)}. Ce que tu vois peut avoir changé.", top = 8f) }),
                listOf(retry()))
        }
    }

    private fun asks(c: Card) = Row("item", c.text, "T'attend. Toucher pour lire", icon = if (c.question) R.drawable.ic_ask else R.drawable.ic_bang,
        hot = true, go = "q:${c.num}")

    private fun icon(a: Agent) = when (a.state) {
        "work" -> R.drawable.ic_work; "wait" -> R.drawable.ic_ask; "pause" -> R.drawable.ic_pause; else -> R.drawable.ic_rest
    }

    private fun checks(p: Pull) = when (p.ci) { "ok" -> R.drawable.ic_ok; "ko" -> R.drawable.ic_ko; "run" -> R.drawable.ic_run; else -> R.drawable.ic_rest }

    private fun about(p: Pull) = "${p.repo.substringAfter('/')}, no ${p.number}. ${p.status}"

    private fun question(num: Int) {
        val g = f.given.firstOrNull { it.num == num }; val c = f.card(num)
        val small = if (big) 18f else 15f
        if (g != null) {
            val more = when (g.state) {
                "got" -> "L'agent a lu ta réponse."
                "unsure" -> "Le PC n'a pas dit s'il l'a prise. Le widget le lui redemande."
                else -> "L'agent ne l'a pas encore lue."
            }
            val n = f.waiting.size
            return rise({ endTree(Fruit(num, "?", "", 0, "done")) }, back(), listOf(Row("who", g.who, size = 14f),
                Row("title", "${g.title} : ${g.say}", size = if (big) 22f else 16f, top = 4f), Row("body", g.text, size = small, top = 8f),
                Row("body", more, size = small, top = 8f)),
                listOf(if (!me) "back" to back(true) else if (n > 0) "next" to "Suivante, il en reste $n" else "moi" to "Revenir à l'arbre"))
        }
        if (c == null || c.send?.going == true || c.moved) {
            val s = f.shut?.takeIf { it.num == num }
            val sent = c?.send?.takeIf { it.going }
            val why = sent?.let { "${it.title} : « ${it.say} »." } ?: s?.let { it.why + if (it.at > 0) " C'était ${hour(it.at)}." else "" }
                ?: if (f.old) "Elle n'est plus dans la dernière lecture." else "Elle n'attend plus ta réponse."
            return rise(::endLeaf, back(), listOf(Row("title", if (sent != null) "Déjà répondu" else "Question fermée", size = if (big) 26f else 18f)) +
                listOf(c?.text ?: s?.text ?: "", why).filter { it.isNotEmpty() }.map { Row("body", it, top = 8f) }, listOf(if (me) "moi" to "Revenir à l'arbre" else "back" to back(true)))
        }
        val why = c.detail.ifEmpty { if (c.question) "$NO_WHY Touche Écrire pour en demander une." else NO_WHY }
        val place = h - (if (big) 72 + 76 else 58 + 63) - if (f.old) 24 else 0
        fun made(q: Float, d: Float) = listOf(Row("who", "${c.who.ifEmpty { c.to }.ifEmpty { f.name(c.dept).label }}, depuis ${f.since(c.created)}", size = 14f),
            Row("title", c.text, size = q, top = if (big) 4f else 3f), Row("body", why, size = d, top = if (big) 8f else 3f))
        val tries = if (!big) listOf(16f to 15f) else if (c.text.length < 70) listOf(26f to 18f, 22f to 18f, 18f to 15f) else listOf(22f to 18f, 18f to 15f)
        // The message the question ends, a touch away: « lequel de ces 5 points ? » says which.
        val more = listOfNotNull(Row("item", "Détails", "${Words.count(c.before.size, "ligne")} de son message",
            icon = R.drawable.ic_ask, go = "qd:${c.num}", top = 8f).takeIf { c.before.isNotEmpty() })
        val all = tries.map { (q, d) -> made(q, d) + more }
        val body = all.firstOrNull { tall(it) <= place } ?: all[min(1, all.size - 1)]
        rise({ endTree(Fruit(num, if (c.question) "?" else "!", "", 0, if (f.old) "old" else "")) }, back(), body, ways(c), dead = f.old, must = true)
    }

    /** The lines of the message that asks, under who asked and when. Retour leads back to the question. */
    private fun detail(num: Int) {
        if (f.given.any { it.num == num }) return question(num)      // already answered here: never twice
        val c = f.card(num)?.takeIf { it.before.isNotEmpty() && it.send?.going != true && !it.moved } ?: return question(num)
        val who = c.who.ifEmpty { c.to }.ifEmpty { f.name(c.dept).label }
        val at = if (c.asked > 0) hour(c.asked) else "il y a ${f.since(c.created)}"
        val small = if (big) 18f else 15f
        rise({ endTree(Fruit(num, if (c.question) "?" else "!", "", 0, if (f.old) "old" else "")) }, back(),
            listOf(Row("who", "$who, $at", size = 14f), Row("title", c.text, size = if (big) 20f else 16f, top = 4f)) +
                c.before.mapIndexed { i, line -> Row("body", line, size = small, top = if (i == 0) 10f else 4f) },
            ways(c), dead = f.old, must = true)
    }

    private fun hour(at: Long) = Words.at(at + (f.board?.shift ?: 0), f.now).let { if (" à " in it) "le $it" else "à $it" }

    private fun unpaired() {
        pen.c.save()
        if (big) {
            pen.c.translate(ox, 0f)
            trunk(187f, 236f, 32f, 32f)
            tree(emptyList(), BIG_ARMS, 30f, 21f, emptyList())
        } else {
            pen.c.translate(0f, drop)
            trunk(76f, 162f, 21f, 22f)
            tree(emptyList(), SMALL_ARMS, 20f, 15f, emptyList())
        }
        pen.c.restore()
        hill(if (big) 232f else 0f)
        val x = if (big) 16f else 172f; val wide = if (big) w - 32 else w - 182
        val y = pen.text(if (f.removed) "Téléphone retiré" else "Second brain", x, if (big) 250f else 10f, wide, if (big) 22f else 18f, 700, on)
        pen.text(if (f.removed) "Le PC ne connaît plus ce téléphone." else "Jumelle le PC pour voir ce qui t'attend.", x, y + 3, wide, 15f, 400, on, if (big) 2 else 4)
        zone(0f, 0f, w, if (big) h - 62 else h - 60, "pair", "Jumeler le PC")
        low(listOf("pair" to if (big) "Jumeler le PC" else "Jumeler"))
    }

    companion object {
        const val OUT = "PC injoignable"
        private const val NO_WHY = "Aucune explication jointe."

        private val BIG_ARMS = listOf(curve(187, 238, 194, 142, 104, 176, 58, 112), curve(187, 238, 178, 170, 198, 118, 180, 66),
            curve(187, 238, 180, 142, 268, 176, 314, 112))
        private val SMALL_ARMS = listOf(curve(76, 166, 80, 104, 42, 122, 27, 78), curve(76, 166, 72, 112, 88, 70, 80, 27),
            curve(76, 166, 72, 104, 122, 122, 133, 80))

        private fun svg(d: String) = Path().apply {
            for (m in Regex("([MCZ])([^MCZ]*)").findAll(d)) {
                val n = m.groupValues[2].trim().split(' ').filter { it.isNotEmpty() }.map { it.toFloat() }
                when (m.groupValues[1]) {
                    "M" -> moveTo(n[0], n[1])
                    "C" -> n.chunked(6).forEach { cubicTo(it[0], it[1], it[2], it[3], it[4], it[5]) }
                    else -> close()
                }
            }
        }

        private val FRONT = svg("M26 106C4 98 -2 66 18 48C22 24 56 6 90 14C112 -3 160 -5 190 8C226 -2 274 10 292 34C324 40 350 68 340 98C344 112 334 124 318 126" +
            "C290 120 262 126 240 138C206 152 176 148 160 142C136 156 92 152 78 130C54 134 32 124 26 106Z")
        private val BACK = svg("M318 126C334 132 332 156 310 164C280 176 244 168 232 152C230 146 234 141 240 138C262 126 290 120 318 126Z")
        private val FOLDS = listOf("M18 48C32 42 46 48 48 60", "M90 14C88 28 76 32 64 28", "M190 8C184 24 170 26 160 20", "M190 8C196 22 190 34 200 44",
            "M292 34C278 34 270 44 276 56", "M340 98C328 92 316 94 310 102", "M26 106C36 98 46 98 54 104",
            "M78 130C90 116 120 112 150 116C186 120 208 110 222 100C236 92 252 94 260 100", "M120 8C124 20 136 26 134 38",
            "M244 14C238 22 242 32 250 34", "M100 60C110 52 122 56 126 64", "M236 148C262 146 290 140 322 140", "M246 158C268 158 292 154 314 150").map(::svg)
    }
}
