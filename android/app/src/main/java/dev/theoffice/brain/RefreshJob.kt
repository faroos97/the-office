package dev.theoffice.brain

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import kotlin.concurrent.thread

/**
 * Reads the cards every 15 minutes, the shortest period Android allows; Doze and Samsung's
 * battery lists can make it later. It asks for no network: without one, the widget still has
 * to say that the PC is out of reach.
 */
class RefreshJob : JobService() {
    override fun onStartJob(p: JobParameters): Boolean {
        thread {
            try {
                Brain.of(this).refresh()
            } finally {
                jobFinished(p, false)
            }
        }
        return true
    }

    override fun onStopJob(p: JobParameters) = false

    companion object {
        private const val ID = 1

        fun plan(context: Context) {
            val jobs = context.getSystemService(JobScheduler::class.java)
            if (!Brain.of(context).paired || jobs.getPendingJob(ID) != null) return
            jobs.schedule(JobInfo.Builder(ID, ComponentName(context, RefreshJob::class.java))
                .setPeriodic(15 * 60_000L).setPersisted(true).build())
        }

        fun cancel(context: Context) = context.getSystemService(JobScheduler::class.java).cancel(ID)
    }
}

/** The widget's own refresh button. */
class RefreshTap : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val wait = goAsync()
        BrainWidget.draw(context, reading = true)
        thread {
            try {
                Brain.of(context).refresh()
            } finally {
                wait.finish()
            }
        }
    }
}
