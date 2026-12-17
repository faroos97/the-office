package dev.theoffice.brain

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Typeface
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import android.text.TextUtils
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin

/** The colours of one wallpaper, light or dark, by the names widget.html gives them. */
class Colours(val dark: Boolean) {
    private fun of(light: String, dark: String) = Color.parseColor(if (this.dark) dark else light)
    val paper = of("#F3F4F0", "#14181B")
    val sheet = of("#FFFFFF", "#222A2F")
    val ink = of("#14181B", "#F1F3EF")
    val mat = of("#E2E6E0", "#262E33")
    val fold = of("#B4BDB8", "#4C585E")
    val ask = Color.parseColor("#0A2FFF")
}

/** A curve with four points: x0 y0, x1 y1, x2 y2, x3 y3. */
typealias Curve = FloatArray

fun curve(vararg n: Number) = FloatArray(n.size) { n[it].toFloat() }

fun Curve.at(t: Float): Pair<Float, Float> {
    val u = 1 - t
    val a = u * u * u; val b = 3 * u * u * t; val c = 3 * u * t * t; val d = t * t * t
    return a * this[0] + b * this[2] + c * this[4] + d * this[6] to a * this[1] + b * this[3] + c * this[5] + d * this[7]
}

fun Curve.angle(t: Float): Float {
    val (ax, ay) = at(maxOf(0f, t - .01f)); val (bx, by) = at(min(1f, t + .01f))
    return atan2(by - ay, bx - ax)
}

/** The end of a curve, from [t] on. */
fun Curve.from(t: Float): Curve {
    fun mid(i: Int, j: Int) = this[i] + (this[j] - this[i]) * t to this[i + 1] + (this[j + 1] - this[i + 1]) * t
    val a = at(t); val q = mid(2, 4); val r = mid(4, 6)
    return curve(a.first, a.second, q.first + (r.first - q.first) * t, q.second + (r.second - q.second) * t, r.first, r.second, this[6], this[7])
}

/**
 * Draws in the mockup's own units: 374 wide. [k] is how many pixels one unit has, [fs] the
 * phone's text size in the picture, [list] the one of the widget's list, which has no ceiling.
 * Everything measured here is what is drawn: same font, same width.
 */
class Pen(private val context: Context, val c: Canvas, val k: Float, val fs: Float, val of: Colours, val list: Float = fs) {
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG)
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND }

    // -------- shapes
    fun path(p: Path, colour: Int) = c.drawPath(p, fill.apply { color = colour })

    fun stroke(p: Path, colour: Int, wide: Float) = c.drawPath(p, line.apply { color = colour; strokeWidth = wide; pathEffect = null })

    fun dot(x: Float, y: Float, r: Float, colour: Int) = c.drawCircle(x, y, r, fill.apply { color = colour })

    fun ring(x: Float, y: Float, r: Float, colour: Int, wide: Float, dashed: Boolean = false) =
        c.drawCircle(x, y, r, line.apply { color = colour; strokeWidth = wide; pathEffect = if (dashed) DashPathEffect(floatArrayOf(4f, 5f), 0f) else null })

    fun box(x: Float, y: Float, w: Float, h: Float, colour: Int, full: Boolean, dashed: Boolean = false) {
        if (full) return c.drawRoundRect(x, y, x + w, y + h, 8f, 8f, fill.apply { color = colour })
        val b = if (dashed) .75f else 1f
        c.drawRoundRect(x + b, y + b, x + w - b, y + h - b, 8f - b, 8f - b, line.apply {
            color = colour; strokeWidth = 2 * b; pathEffect = if (dashed) DashPathEffect(floatArrayOf(3f, 4f), 0f) else null })
    }

    private fun ribbon(p: Curve, n: Int, wide: (Float) -> Float): Path {
        val one = Path(); val back = ArrayList<Pair<Float, Float>>()
        for (i in 0..n) {
            val t = i / n.toFloat(); val (x, y) = p.at(t); val g = p.angle(t); val w = wide(t) / 2
            val ax = x - sin(g) * w; val ay = y + cos(g) * w
            if (i == 0) one.moveTo(ax, ay) else one.lineTo(ax, ay)
            back += x + sin(g) * w to y - cos(g) * w
        }
        for ((x, y) in back.asReversed()) one.lineTo(x, y)
        return one.apply { close() }
    }

    /** A stroke that thins along a curve. */
    fun rib(p: Curve, w0: Float, w1: Float, colour: Int, power: Float = 1f) =
        path(ribbon(p, 26) { w1 + (w0 - w1) * (1 - it).pow(power) }, colour)

    /** A branch that waits: blue, with an edge of ink. */
    fun sap(p: Curve, w0: Float, w1: Float) {
        val (x, y) = p.at(1f)
        for ((more, colour) in listOf(4.5f to of.ink, 0f to of.ask)) {
            path(ribbon(p, 30) { (w0 + (w1 - w0) * it) * sin(min(1f, it / .34f) * Math.PI.toFloat() / 2) + more }, colour)
            dot(x, y, (w1 + more) / 2, colour)
        }
    }

    fun leaf(x: Float, y: Float, g: Float, l: Float) {
        val w = l * .3f; val cs = cos(g); val sn = sin(g)
        fun px(a: Float, b: Float) = x + cs * a - sn * b
        fun py(a: Float, b: Float) = y + sn * a + cs * b
        path(Path().apply {
            moveTo(x, y)
            cubicTo(px(l * .25f, -w * 1.25f), py(l * .25f, -w * 1.25f), px(l * .7f, -w * 1.1f), py(l * .7f, -w * 1.1f), px(l, 0f), py(l, 0f))
            cubicTo(px(l * .7f, w * 1.1f), py(l * .7f, w * 1.1f), px(l * .25f, w * 1.25f), py(l * .25f, w * 1.25f), x, y)
            close()
        }, of.ink)
    }

    /** A twig that leaves a branch at [t] and carries [n] leaves. */
    fun twig(p: Curve, t: Float, side: Int, l: Float, n: Int = 4, leaf: Float = 13f) {
        val (x, y) = p.at(t); val g = p.angle(t) + side * .75f
        val mx = x + cos(g - side * .35f) * l * .6f; val my = y + sin(g - side * .35f) * l * .6f
        val r = curve(x, y, mx, my, mx, my, x + cos(g) * l, y + sin(g) * l)
        rib(r, 2.6f, 1.2f, of.ink)
        for (i in 0 until n) {
            val u = if (n == 1) 1f else .35f + .65f * i / (n - 1)
            val (lx, ly) = r.at(u)
            leaf(lx, ly, r.angle(u) + if (i == n - 1) 0f else if (i % 2 == 1) .85f else -.85f, leaf)
        }
    }

    fun leaves(p: Curve, n: Int, from: Float, l: Float) {
        val m = min(n, 9)
        for (i in 0 until m) {
            val u = if (m == 1) 1f else from + i * (1 - from) / (m - 1)
            val (x, y) = p.at(u)
            leaf(x, y, p.angle(u) + if (i % 2 == 1) .9f else -.9f, l)
        }
    }

    // -------- text
    private fun paint(size: Float, weight: Int, colour: Int) = TextPaint(Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG).apply {
        textSize = size
        color = colour
        typeface = Typeface.create(Typeface.DEFAULT, weight, false)
    }

    private fun lead(size: Float) = if (size >= 26) 1.18f else if (size >= 22) 1.24f else if (size >= 20) 1.25f else 1.28f

    private fun layout(t: String, w: Float, size: Float, weight: Int, colour: Int, most: Int): StaticLayout {
        val p = paint(size * fs * k, weight, colour)
        val m = p.fontMetricsInt
        return StaticLayout.Builder.obtain(t, 0, t.length, p, (w * k).toInt().coerceAtLeast(1)).setIncludePad(false)
            .setLineSpacing(lead(size) * p.textSize - (m.descent - m.ascent), 1f).setBreakStrategy(Layout.BREAK_STRATEGY_SIMPLE)
            .setEllipsize(TextUtils.TruncateAt.END).setMaxLines(most).build()
    }

    fun lines(t: String, w: Float, size: Float, weight: Int) = layout(Words.nb(t), w, size, weight, 0, 99).lineCount

    /** The height of [t] in a row of the widget's list, as a TextView there lays it out. */
    fun listTall(t: String, w: Float, size: Float, weight: Int): Float {
        val p = paint(size * list * k, weight, 0)
        val s = Words.nb(t)
        return StaticLayout.Builder.obtain(s, 0, s.length, p, (w * k).toInt().coerceAtLeast(1)).setIncludePad(true)
            .setLineSpacing(0f, 1.1f).build().height / k
    }

    /** The height of [n] lines. */
    fun tall(size: Float, n: Int = 1) = n * lead(size) * size * fs

    /** Text on one or more lines, cut by an ellipsis after [most]. Returns where the next one starts. */
    fun text(t: String, x: Float, y: Float, w: Float, size: Float, weight: Int, colour: Int, most: Int = 1): Float {
        if (most < 1 || t.isEmpty()) return y
        val l = layout(Words.nb(t), w, size, weight, colour, most)
        val m = l.paint.fontMetricsInt
        c.save()
        c.translate(x, y)
        c.scale(1 / k, 1 / k)
        c.translate(0f, (lead(size) * l.paint.textSize - (m.descent - m.ascent)) / 2)
        l.draw(c)
        c.restore()
        return y + tall(size, min(most, l.lineCount))
    }

    fun wide(t: String, size: Float, weight: Int) = paint(size * fs * k, weight, 0).measureText(Words.nb(t)) / k

    /** The largest size, down to [least], that keeps [t] on one line. */
    fun fit(t: String, w: Float, size: Float, least: Float, weight: Int): Float {
        var s = size
        while (s > least && wide(t, s, weight) > w) s -= 1
        return s
    }

    /** One line, around [x] and centred on [y] in height. [size] is taken as is, in units, when [still]. */
    fun word(t: String, x: Float, y: Float, size: Float, colour: Int, weight: Int = 700, most: Float = 999f,
             halo: Int? = null, still: Boolean = false, from: Paint.Align = Paint.Align.CENTER) {
        val p = paint(size * (if (still) 1f else fs) * k, weight, colour).apply { textAlign = from }
        val cut = TextUtils.ellipsize(Words.nb(t), p, most * k, TextUtils.TruncateAt.END).toString()
        c.save()
        c.scale(1 / k, 1 / k)
        val base = y * k + p.textSize * .355f
        if (halo != null) {
            p.style = Paint.Style.STROKE; p.strokeWidth = 4 * k; p.strokeJoin = Paint.Join.ROUND; p.color = halo
            c.drawText(cut, x * k, base, p)
            p.style = Paint.Style.FILL; p.color = colour
        }
        c.drawText(cut, x * k, base, p)
        c.restore()
    }

    fun icon(id: Int, x: Float, y: Float, size: Float, colour: Int) {
        val d = context.getDrawable(id)!!.mutate()
        d.setTint(colour)
        c.save()
        c.translate(x, y)
        c.scale(1 / k, 1 / k)
        d.setBounds(0, 0, (size * k).toInt(), (size * k).toInt())
        d.draw(c)
        c.restore()
    }
}
