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
                val brain = Brain.of(this)
                brain.refresh()
                // After an answer: until the agent has read it, or for a minute.
                var n = 0
                while (p.jobId == SOON && n++ < 8 && brain.given.any { it.state != "got" }) {
                    Thread.sleep(7000)
                    brain.refresh()
                }
            } finally {
                jobFinished(p, false)
            }
        }
        return true
    }

    override fun onStopJob(p: JobParameters) = false

    companion object {
        private const val ID = 1
        private const val SOON = 2

        fun plan(context: Context) {
            val jobs = context.getSystemService(JobScheduler::class.java)
            if (!Brain.of(context).paired || jobs.getPendingJob(ID) != null) return
            jobs.schedule(JobInfo.Builder(ID, ComponentName(context, RefreshJob::class.java))
                .setPeriodic(15 * 60_000L).setPersisted(true).build())
        }

        /** Reads again in a few seconds, then a few times more while an answer has not arrived. */
        fun soon(context: Context) {
            if (!Brain.of(context).paired) return
            context.getSystemService(JobScheduler::class.java).schedule(JobInfo.Builder(SOON, ComponentName(context, RefreshJob::class.java))
                .setMinimumLatency(3000).setOverrideDeadline(10_000).build())
        }

        fun cancel(context: Context) = context.getSystemService(JobScheduler::class.java).run { cancel(ID); cancel(SOON) }
    }
}
