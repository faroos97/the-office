package dev.theoffice.brain

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.util.SizeF
import android.util.TypedValue
import android.view.View
import android.widget.RemoteViews
import kotlin.concurrent.thread
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/**
 * The home screen widget. Each size the launcher may give it gets its own picture, drawn here for
 * the light and the dark theme, with transparent zones over it for the fingers. What is open
 * scrolls in a list drawn by the launcher itself.
 */
class BrainWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        // Also the first call after a forced stop: draw at once from what is kept, then read.
        draw(context)
        RefreshJob.plan(context)
        if (Brain.of(context).paired) RefreshJob.soon(context)
    }

    override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: Bundle) = draw(context)

    override fun onDeleted(context: Context, ids: IntArray) = ids.forEach { Brain.of(context).lose(it) }

    /** The size of the drawing, in the mockup's units, for a size in dp. */
    class Fit(width: Float, height: Float) {
        private val wide = min(width / 374, height / 419)
        val big = wide >= .85f
        // Small and narrow, as with 5 columns, or short: the drawing keeps the size where every touch
        // keeps 48 dp, and gets narrower or shorter instead of smaller.
        val s = if (big) min(wide, 1.25f) else min(max(min(width / 374, height / 204), NARROW), 1.25f)
        val w = width / s
        val h = height / s
    }

    companion object {
        /** The smallest the small drawing gets: its nodes and fruits, 54 and 53 apart, keep 48 dp. */
        const val NARROW = .92f

        /** For a launcher that does not say: a 4 x 4 and a 4 x 2. */
        private val sizes = listOf(SizeF(374f, 419f), SizeF(374f, 204f))
        private val lock = Any()

        /** [moved]: a finger opened or closed something, and a list starts again at its top. */
        fun draw(context: Context, reading: Boolean = false, moved: Boolean = false) = synchronized(lock) {
            val manager = AppWidgetManager.getInstance(context)
            for (id in manager.getAppWidgetIds(ComponentName(context, BrainWidget::class.java))) {
                manager.updateAppWidget(id, views(context, id, manager.getAppWidgetOptions(id), reading, moved))
            }
        }

        fun views(context: Context, id: Int, options: Bundle?, reading: Boolean, moved: Boolean = false): RemoteViews {
            @Suppress("DEPRECATION")        // the typed call needs Android 13
            val own = options?.getParcelableArrayList<SizeF>(AppWidgetManager.OPTION_APPWIDGET_SIZES)
            // The upright size first: it is the one the phone shows, and it gets the sharpest picture.
            val all = (own?.ifEmpty { null } ?: sizes).distinct().sortedByDescending { it.height / it.width }
            val facts = facts(context, id, reading)
            val m = context.resources.displayMetrics
            // What the launcher takes in pictures: 1.5 screens, for every size and both themes.
            var left = 6f * m.widthPixels * m.heightPixels * .9f
            return RemoteViews(all.associateWith { size ->
                val wanted = size.width * size.height * m.density * m.density * 4 * 2
                val share = if (size == all.first()) left * .7f else left / (all.size - all.indexOf(size))
                val sharp = m.density * min(1f, sqrt(share / wanted))
                left -= wanted * (sharp / m.density) * (sharp / m.density)
                view(context, id, facts, size, sharp, moved)
            })
        }

        fun facts(context: Context, id: Int, reading: Boolean): Facts {
            val b = Brain.of(context)
            val look = b.look(id)
            val num = look.open.lastOrNull()?.takeIf { it.startsWith("q:") }?.drop(2)?.toIntOrNull() ?: 0
            return Facts(b.board().takeIf { b.paired }, b.paired, b.removed, b.problem, b.given, b.shut(num), look,
                System.currentTimeMillis() / 1000, reading)
        }

        /** The text size in the picture: it grows with the phone's, up to where the drawing still holds. */
        fun drawn(scale: Float, s: Float) = scale.coerceIn(.85f, 1.3f) / min(1f, s)

        /** The text size in the list, real text at the phone's own size: measured with no ceiling. */
        fun listed(scale: Float, s: Float) = scale.coerceAtLeast(.85f) / min(1f, s)

        /** Draws one size: [sharp] is the picture's pixels per dp. */
        fun view(context: Context, id: Int, f: Facts, size: SizeF, sharp: Float, moved: Boolean = false, out: ((Boolean, Bitmap, Shown) -> Unit)? = null): RemoteViews {
            val fit = Fit(size.width, size.height)
            val scale = context.resources.configuration.fontScale
            val fs = drawn(scale, fit.s)
            val v = RemoteViews(context.packageName, R.layout.widget)
            var shown: Shown? = null
            for ((dark, image) in listOf(false to R.id.day, true to R.id.night)) {
                val k = sharp * fit.s
                val bmp = Bitmap.createBitmap((fit.w * k).toInt().coerceAtLeast(1), (fit.h * k).toInt().coerceAtLeast(1), Bitmap.Config.ARGB_8888)
                val c = Canvas(bmp).apply { scale(k, k) }
                shown = Scene(f, Pen(context, c, k, fs, Colours(dark), listed(scale, fit.s)), fit.w, fit.h, fit.big, fit.s).draw()
                v.setImageViewBitmap(image, bmp)
                out?.invoke(dark, bmp, shown)
            }
            val s = shown!!
            v.removeAllViews(R.id.zones)
            for (z in reach(s.zones, fit.s, fit.w, fit.h)) {
                val one = RemoteViews(context.packageName, R.layout.zone)
                one.setViewLayoutMargin(R.id.zone, RemoteViews.MARGIN_LEFT, z.x * fit.s, TypedValue.COMPLEX_UNIT_DIP)
                one.setViewLayoutMargin(R.id.zone, RemoteViews.MARGIN_TOP, z.y * fit.s, TypedValue.COMPLEX_UNIT_DIP)
                one.setViewLayoutWidth(R.id.zone, z.w * fit.s, TypedValue.COMPLEX_UNIT_DIP)
                one.setViewLayoutHeight(R.id.zone, z.h * fit.s, TypedValue.COMPLEX_UNIT_DIP)
                one.setContentDescription(R.id.zone, Words.nb(z.says))
                one.setOnClickPendingIntent(R.id.zone, tap(context, id, z.go))
                v.addView(R.id.zones, one)
            }
            val box = s.box
            if (box != null) {
                v.setViewVisibility(R.id.list, View.VISIBLE)
                v.setViewLayoutMargin(R.id.list, RemoteViews.MARGIN_LEFT, box[0] * fit.s, TypedValue.COMPLEX_UNIT_DIP)
                v.setViewLayoutMargin(R.id.list, RemoteViews.MARGIN_TOP, box[1] * fit.s, TypedValue.COMPLEX_UNIT_DIP)
                v.setViewLayoutWidth(R.id.list, box[2] * fit.s, TypedValue.COMPLEX_UNIT_DIP)
                v.setViewLayoutHeight(R.id.list, box[3] * fit.s, TypedValue.COMPLEX_UNIT_DIP)
                val items = RemoteViews.RemoteCollectionItems.Builder().setViewTypeCount(5).setHasStableIds(true)
                s.rows.forEachIndexed { i, r ->
                    val n = r.buttons.take(3).size.coerceAtLeast(1)
                    items.addItem(i.toLong(), row(context, r, s.hot, pencil(context, (box[2] * fit.s - 8 * (n - 1)) / n - 8)))
                }
                v.setRemoteAdapter(R.id.list, items.build())
                val answers = s.rows.any { r -> r.buttons.any { it.first.startsWith("say:") } }
                v.setPendingIntentTemplate(R.id.list, if (answers) answering(context, id) else taps(context, id))
                // Something else opened: from its top, not where the last one was left.
                if (moved) v.setScrollPosition(R.id.list, 0)
            } else {
                v.setViewVisibility(R.id.list, View.GONE)
            }
            return v
        }

        /** Does "✎ Écrire" hold on one line in a list button [wide] dp across, at the phone's text size? */
        private fun pencil(context: Context, wide: Float): Boolean {
            val m = context.resources.displayMetrics
            val p = Paint().apply {
                textSize = 16 * context.resources.configuration.fontScale * m.density
                typeface = Typeface.create(Typeface.DEFAULT, 700, false)
            }
            return p.measureText(WRITE) / m.density * 1.1f <= wide       // a margin: the pencil's font may differ
        }

        private const val WRITE = "✎\u00A0Écrire"

        private fun row(context: Context, r: Row, hot: Boolean, pencil: Boolean = false): RemoteViews {
            val on = if (hot) R.color.w_on else R.color.w_paper
            fun go(v: RemoteViews, view: Int, go: String) = v.setOnClickFillInIntent(view, Intent().putExtra("go", go))
            return when (r.kind) {
                "item" -> RemoteViews(context.packageName, R.layout.row_item).apply {
                    setTextViewText(R.id.text, Words.nb(r.text))
                    setTextViewText(R.id.sub, Words.nb(r.sub))
                    setColor(R.id.text, "setTextColor", on)
                    setColor(R.id.sub, "setTextColor", on)
                    setColor(R.id.line, "setBackgroundColor", if (hot) R.color.w_on_line else R.color.w_line)
                    setImageViewResource(R.id.sign, r.icon)
                    // What waits is a blue dot, white on an ink ground and blue on a blue one.
                    setColorStateList(R.id.sign, "setImageTintList", when {
                        r.hot -> if (hot) R.color.ask else R.color.w_on
                        r.bad -> R.color.w_bad
                        else -> on
                    })
                    setColorStateList(R.id.sign, "setBackgroundTintList", when {
                        r.hot -> if (hot) R.color.w_on else R.color.ask
                        else -> if (hot) R.color.w_on_dot else R.color.w_dot
                    })
                    setContentDescription(R.id.row, Words.nb("${r.text}. ${r.sub}"))
                    if (r.go.isNotEmpty()) go(this, R.id.row, r.go)
                }
                "buttons" -> RemoteViews(context.packageName, R.layout.row_buttons).apply {
                    r.buttons.take(3).forEachIndexed { i, (to, name) ->
                        val b = listOf(R.id.b0, R.id.b1, R.id.b2)[i]
                        setViewVisibility(b, View.VISIBLE)
                        // The pencil as a letter: a picture would sit at the edge, away from the word.
                        setTextViewText(b, if (name == "Écrire" && pencil) WRITE else name)
                        setContentDescription(b, name)
                        setColor(b, "setTextColor", if (i == 0) (if (hot) R.color.ask else R.color.w_ink) else on)
                        setColorStateList(b, "setBackgroundTintList", on)
                        go(this, b, to)
                    }
                }
                else -> RemoteViews(context.packageName, when (r.kind) { "who" -> R.layout.row_who; "title" -> R.layout.row_title; else -> R.layout.row_body }).apply {
                    setTextViewText(R.id.text, Words.nb(r.text))
                    setTextViewTextSize(R.id.text, TypedValue.COMPLEX_UNIT_SP, r.size)
                    setColor(R.id.text, "setTextColor", on)
                    setViewPadding(R.id.text, 0, (r.top * context.resources.displayMetrics.density).toInt(), 0, 0)
                }
            }
        }

        // -------- what a finger does
        private fun tap(context: Context, id: Int, go: String): PendingIntent {
            val key = Uri.parse("brain://$id/${Uri.encode(go)}")
            val once = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
            return when {
                go.startsWith("say:") -> PendingIntent.getActivity(context, id, AnswerActivity.intent(context, id, go).setData(key), once)
                go == "pair" -> PendingIntent.getActivity(context, id, Intent(context, MainActivity::class.java).setData(key)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), once)
                go.startsWith("web:") -> {
                    val parts = go.drop(4).split(':')
                    val link = Pull.link(parts[0], parts.getOrNull(1)?.toIntOrNull() ?: 0) ?: "https://github.com/"
                    PendingIntent.getActivity(context, id, Intent(Intent.ACTION_VIEW, Uri.parse(link)).addCategory(Intent.CATEGORY_BROWSABLE)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), once)
                }
                else -> PendingIntent.getBroadcast(context, id, Intent(context, Tap::class.java).setData(key).putExtra("id", id).putExtra("go", go), once)
            }
        }

        /** For the rows of a list: each row adds what it does. Explicit, so nothing else can fill it in. */
        private fun taps(context: Context, id: Int) = PendingIntent.getBroadcast(context, id,
            Intent(context, Tap::class.java).setData(Uri.parse("brain://$id/list")).putExtra("id", id),
            PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

        private fun answering(context: Context, id: Int) = PendingIntent.getActivity(context, id,
            // No "go" here: the template's extras win over each button's, and every button would say "".
            AnswerActivity.intent(context, id, "").apply { removeExtra("go") }.setData(Uri.parse("brain://$id/answer")),
            PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }
}

/** A finger on the widget. The drawing changes at once; the PC is read after, when it is old. */
class Tap : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getIntExtra("id", -1)
        val go = intent.getStringExtra("go") ?: return
        val brain = Brain.of(context)
        val wait = goAsync()
        thread {
            try {
                if (go == "next" || go == "moi" || go == "ent") brain.letGo()
                brain.look(id, brain.look(id).go(go))
                BrainWidget.draw(context, reading = go == "read", moved = true)
                val old = System.currentTimeMillis() / 1000 - (brain.board()?.time ?: 0)
                if (brain.paired && (go == "read" || go.startsWith("q:") || go.startsWith("dq:") || old > 60)) brain.refresh()
            } finally {
                wait.finish()
            }
        }
    }
}
