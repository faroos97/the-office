package dev.theoffice.brain

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.util.SizeF
import android.view.View
import android.widget.RemoteViews

/** The home screen widget. The launcher picks the drawing that fits the size it was given. */
class BrainWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        RefreshJob.plan(context)
        draw(context)
    }

    companion object {
        /** A size in dp, how many rows it holds, lines in each, and whether the totals fit. */
        private class Fit(val w: Float, val h: Float, val rows: Int, val lines: Int, val rest: Boolean)

        private val fits = listOf(
            Fit(110f, 50f, 0, 0, false), Fit(110f, 110f, 0, 0, true), Fit(180f, 110f, 1, 1, false),
            Fit(180f, 170f, 2, 2, true), Fit(180f, 215f, 3, 2, true), Fit(180f, 330f, 3, 4, true))

        fun draw(context: Context, reading: Boolean = false) {
            val manager = AppWidgetManager.getInstance(context)
            val ids = manager.getAppWidgetIds(ComponentName(context, BrainWidget::class.java))
            if (ids.isEmpty()) return
            val board = Brain.of(context).run { if (paired) board() else null }
            manager.updateAppWidget(ids, RemoteViews(fits.associate {
                SizeF(it.w, it.h) to view(context, board, it, reading) }))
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
            show(v, R.id.age, fit.h >= 100)
            v.setTextViewText(R.id.count, "$n")
            v.setTextColor(R.id.count, context.getColor(if (n > 0) R.color.ask else R.color.ink))
            v.setTextViewText(R.id.label, when {
                board == null -> "Second brain"
                fit.h < 100 && brain.problem.isNotEmpty() -> "PC injoignable"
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
