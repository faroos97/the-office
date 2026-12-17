package dev.theoffice.brain

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.util.SizeF
import android.view.View
import android.widget.RemoteViews

/** The home screen widget, drawn for the exact sizes the launcher gives it. */
class BrainWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        RefreshJob.plan(context)
        draw(context)
    }

    override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: Bundle) = draw(context)

    companion object {
        /**
         * What fits in a size in dp, with the phone's own text size ([big] is 1 to 2). The numbers
         * are those of widget.xml: 60 for the header and the edges, then one line each below it.
         */
        class Fit(w: Float, h: Float, big: Float) {
            val age = h >= 80
            val rest = h >= if (w < 180) 110 else 165
            private val line = 18.5f * big
            private val room = h - 60 - (if (age) 4 + 16 * big else 0f) - (if (rest) 6 + 17 * big else 0f)
            val rows = if (w < 180) 0 else (room / maxOf(24f, line)).toInt().coerceIn(0, 3)
            val lines = if (rows == 0) 0 else (room / rows / line).toInt()
        }

        /** For a launcher that does not say. */
        private val sizes = listOf(SizeF(110f, 50f), SizeF(110f, 110f), SizeF(180f, 104f), SizeF(180f, 200f), SizeF(180f, 300f))

        fun draw(context: Context, reading: Boolean = false) {
            val manager = AppWidgetManager.getInstance(context)
            val ids = manager.getAppWidgetIds(ComponentName(context, BrainWidget::class.java))
            val board = Brain.of(context).run { if (paired) board() else null }
            val big = context.resources.configuration.fontScale
            for (id in ids) {
                @Suppress("DEPRECATION")        // the typed call needs Android 13
                val own = manager.getAppWidgetOptions(id).getParcelableArrayList<SizeF>(AppWidgetManager.OPTION_APPWIDGET_SIZES)
                manager.updateAppWidget(id, RemoteViews((own?.ifEmpty { null } ?: sizes).associateWith {
                    view(context, board, Fit(it.width, it.height, big), reading) }))
            }
        }

        private fun view(context: Context, board: Board?, fit: Fit, reading: Boolean): RemoteViews {
            val brain = Brain.of(context)
            val paired = brain.paired
            val n = board?.questions?.size ?: 0
            val age = when {
                reading -> "Lecture en cours…"
                !paired -> if (brain.removed) Brain.GONE else "Touche ici pour jumeler le PC."
                else -> Words.age(board, brain.problem, System.currentTimeMillis() / 1000)
            }
            val v = RemoteViews(context.packageName, R.layout.widget)
            v.setOnClickPendingIntent(android.R.id.background,
                screen(context, Intent(context, MainActivity::class.java), 0))
            v.setOnClickPendingIntent(R.id.refresh, PendingIntent.getBroadcast(context, 0,
                Intent(context, RefreshTap::class.java), PendingIntent.FLAG_IMMUTABLE))
            show(v, R.id.refresh, paired)
            show(v, R.id.count, board != null)
            show(v, R.id.more, fit.rest && board != null)
            // The smallest size has one line: the count, or what is wrong.
            show(v, R.id.age, fit.age)
            v.setTextViewText(R.id.count, "$n")
            v.setTextColor(R.id.count, context.getColor(if (n > 0) R.color.ask else R.color.ink))
            v.setTextViewText(R.id.label, when {
                board == null -> "Second brain"
                !fit.age && brain.problem.isNotEmpty() -> "PC injoignable"
                n > 1 -> "questions"
                else -> "question"
            })
            v.setTextViewText(R.id.age, age)
            v.setTextViewText(R.id.more, board?.let(Words::rest) ?: "")
            v.removeAllViews(R.id.rows)
            for (card in board?.first.orEmpty().take(fit.rows)) {
                val row = RemoteViews(context.packageName, R.layout.widget_row)
                row.setTextViewText(R.id.sign, if (card.question) "?" else "!")
                row.setContentDescription(R.id.sign, card.name)
                row.setTextViewText(R.id.text, card.text)
                row.setInt(R.id.text, "setMaxLines", fit.lines)
                row.setOnClickPendingIntent(R.id.row, screen(context, CardActivity.intent(context, card.num), card.num))
                v.addView(R.id.rows, row)
            }
            return v
        }

        private fun show(v: RemoteViews, id: Int, on: Boolean) =
            v.setViewVisibility(id, if (on) View.VISIBLE else View.GONE)

        private fun screen(context: Context, intent: Intent, code: Int) = PendingIntent.getActivity(context, code,
            intent.setData(Uri.parse("brain:$code")).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }
}
