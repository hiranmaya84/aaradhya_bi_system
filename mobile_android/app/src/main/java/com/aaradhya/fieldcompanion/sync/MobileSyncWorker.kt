package com.aaradhya.fieldcompanion.sync

import android.content.Context
import androidx.work.Worker
import androidx.work.WorkerParameters

class MobileSyncWorker(
    appContext: Context,
    workerParams: WorkerParameters
) : Worker(appContext, workerParams) {

    override fun doWork(): Result {
        val repo = SyncRepository(applicationContext)
        if (!repo.isSignedIn()) return Result.success()
        val hadPending = repo.getOutbox().isNotEmpty()
        val summary = repo.syncBlocking()
        if (summary.error != null && (hadPending || repo.getOutbox().isNotEmpty())) {
            return Result.retry()
        }
        return Result.success()
    }
}
