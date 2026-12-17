package io.github.modebugs.healthstory

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.time.LocalDate
import java.time.YearMonth
import java.util.concurrent.TimeUnit

/**
 * Once a day, checks whether a month has ended since the last recap. If so, it rebuilds the
 * dashboard (that month against the one before) and posts "Your November recap is ready".
 */
class MonthlyRecapWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {

    override suspend fun doWork(): Result {
        val month = YearMonth.from(LocalDate.now()).minusMonths(1).toString()
        val prefs = applicationContext.getSharedPreferences("recap", Context.MODE_PRIVATE)
        if (prefs.getString("last_month", null) == month) return Result.success()
        val hc = HealthConnectSource(applicationContext)
        // background reads need their own permission; without it, the export alone is used
        val live = runCatching { if (hc.isAvailable() && hc.hasAllPermissions()) hc.read() else null }.getOrNull()
        val summary = runCatching { Store(applicationContext).buildDashboard(live) }.getOrElse { return Result.retry() }
        notify(summary)
        prefs.edit().putString("last_month", month).apply()
        return Result.success()
    }

    private fun notify(s: Store.Summary) {
        val ctx = applicationContext
        if (Build.VERSION.SDK_INT >= 33 && ctx.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
        val nm = ctx.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Monthly recap", NotificationManager.IMPORTANCE_DEFAULT))
        val open = PendingIntent.getActivity(ctx, 0, Intent(ctx, DashboardActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE)
        val n = android.app.Notification.Builder(ctx, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_menu_today)
            .setContentTitle("Your ${s.latest} recap is ready")
            .setContentText("See how ${s.latest} compares with ${s.previous}.")
            .setContentIntent(open)
            .setAutoCancel(true)
            .build()
        nm.notify(1, n)
    }

    companion object {
        private const val CHANNEL = "recap"

        fun schedule(context: Context) {
            val req = PeriodicWorkRequestBuilder<MonthlyRecapWorker>(1, TimeUnit.DAYS).build()
            WorkManager.getInstance(context).enqueueUniquePeriodicWork("monthly-recap", ExistingPeriodicWorkPolicy.KEEP, req)
        }
    }
}
