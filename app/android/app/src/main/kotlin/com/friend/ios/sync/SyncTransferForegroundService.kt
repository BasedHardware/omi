package com.friend.ios.sync

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import androidx.annotation.MainThread
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.friend.ios.fgs.ForegroundStartContract

/**
 * Thin lifecycle shell that keeps Dart WAL file transfers alive when the
 * screen turns off. It owns the immediate shortService promotion, the
 * dataSync upgrade, notification, and a PARTIAL_WAKE_LOCK. BLE GATT stays with
 * [com.friend.ios.ble.OmiBleForegroundService]; upload/drain loops stay in Dart.
 *
 * Dart [SyncTransferKeepAlive] starts this for the transfer lifetime and
 * stops it on complete or cancel. No restart policy: [onStartCommand] returns
 * START_NOT_STICKY so a killed process does not resurrect an orphaned sync.
 */
class SyncTransferForegroundService : Service() {

    companion object {
        private const val TAG = "SyncTransfer.FgService"
        private const val EXTRA_TEXT = "notification_text"
        private const val EXTRA_GENERATION = "lease_generation"
        private const val ACTION_STOP = "com.friend.ios.sync.STOP"
        @Volatile private var cancellationRequested = false
        @Volatile private var activeService: SyncTransferForegroundService? = null
        // Main-thread events. A null reason confirms promotion and wake-lock acquisition.
        internal var onLeaseState: ((Long, String?) -> Unit)? = null
        internal const val TIMEOUT_PREFS = "sync_transfer_timeout"

        private fun timeoutPolicy(context: Context) = DataSyncTimeoutPolicy(
            context.getSharedPreferences(TIMEOUT_PREFS, Context.MODE_PRIVATE)
        )

        /** Android resets the dataSync time limit when the user brings the app to the foreground. */
        @MainThread
        fun onAppForegrounded(context: Context) = timeoutPolicy(context).onAppForegrounded()

        /**
         * Promote the service to the foreground and hold a partial wake lock.
         * Returns whether the OS accepted the start request.
         */
        @MainThread
        fun start(context: Context, text: String? = null, generation: Long? = null): Boolean {
            if (!timeoutPolicy(context).canStart()) {
                Log.w(TAG, "dataSync timeout refusal window active; refusing sync keep-alive restart")
                return false
            }
            return try {
                val intent = Intent(context, SyncTransferForegroundService::class.java)
                if (!text.isNullOrBlank()) {
                    intent.putExtra(EXTRA_TEXT, text)
                }
                if (generation != null) intent.putExtra(EXTRA_GENERATION, generation)
                ContextCompat.startForegroundService(context, intent) ?: return false
                cancellationRequested = false
                true
            } catch (e: Exception) {
                Log.e(TAG, "Failed to start sync-transfer foreground service", e)
                false
            }
        }

        @MainThread
        fun stop(context: Context) {
            // Retain cancellation even if a background-policy change rejects
            // the queued command. A pending START still promotes before it
            // observes this flag and shuts down without acquiring a wake lock.
            cancellationRequested = true
            val running = activeService
            running?.stopWakeLock()
            val queued = try {
                // stopService can cancel an accepted foreground start before
                // its callbacks run. Android 16 then crashes the process even
                // if onCreate subsequently calls startForeground. Deliver stop
                // in the same command queue so promotion always precedes it.
                context.startService(
                    Intent(context, SyncTransferForegroundService::class.java).setAction(ACTION_STOP)
                ) != null
            } catch (e: Exception) {
                Log.w(TAG, "Failed to queue sync-transfer stop: ${e.message}")
                false
            }
            // If STOP cannot be delivered, retire only the promoted start.
            // A newer queued START still needs to satisfy its foreground deadline.
            if (!queued && running != null) running.stopSelfResult(running.activeStartId)
        }

        /** Only real bulk BLE packets extend an existing transfer lease. */
        internal fun onBleTransferProgress() {
            if (!cancellationRequested) activeService?.queueWakeLockRenewal()
        }
    }

    private var wakeLock: PowerManager.WakeLock? = null
    private var leaseGeneration: Long? = null
    private var activeStartId = 0
    private val handler = Handler(Looper.getMainLooper())
    private val wakeLockLease by lazy {
        SyncTransferWakeLock(
            boundedWakeLockEnabled = getSharedPreferences("ble_power", MODE_PRIVATE)
                .getBoolean("boundedWakeLockEnabled", true),
            acquire = ::acquireWakeLock,
            release = ::releaseWakeLock,
        )
    }
    private val timeoutPolicy by lazy { timeoutPolicy(this) }

    override fun onCreate() {
        super.onCreate()
        // startForegroundService's deadline also runs on a background cold
        // start. Satisfy it before intent extras, the launch intent, or the
        // transfer notification can delay the first promotion.
        promoteColdStart()
        Log.d(TAG, "Service created")
    }

    private fun promoteColdStart() {
        try {
            createNotificationChannel()
            val notification = Notification.Builder(this, SyncTransferKeepAlivePolicy.NOTIFICATION_CHANNEL_ID)
                .setSmallIcon(android.R.drawable.stat_notify_sync)
                .setContentTitle(SyncTransferKeepAlivePolicy.DEFAULT_NOTIFICATION_TITLE)
                .setContentText(SyncTransferKeepAlivePolicy.DEFAULT_NOTIFICATION_TEXT)
                .setOngoing(true)
                .build()
            val type = ForegroundStartContract.coldStartType(Build.VERSION.SDK_INT)
            if (type != null) {
                startForeground(SyncTransferKeepAlivePolicy.NOTIFICATION_ID, notification, type)
            } else {
                startForeground(SyncTransferKeepAlivePolicy.NOTIFICATION_ID, notification)
            }
            Log.d(TAG, "Foreground promotion accepted")
        } catch (e: Exception) {
            Log.e(TAG, "Cold-start startForeground failed", e)
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val generation = intent?.getLongExtra(EXTRA_GENERATION, -1L)?.takeIf { it >= 0 }
        if (!timeoutPolicy.canStart()) {
            // A start queued before timeout can reach this instance without
            // another onCreate. Satisfy its deadline without re-entering dataSync.
            promoteColdStart()
            Log.w(TAG, "dataSync timeout refusal window active; stopping queued sync keep-alive start")
            generation?.let { onLeaseState?.invoke(it, "start_refused") }
            stopWakeLock()
            stopSelfResult(startId)
            return START_NOT_STICKY
        }
        // A queued stop after a fresh start has been accepted cannot stop,
        // downgrade or renew that start. Its own start command handles promotion.
        if (intent?.action == ACTION_STOP && !cancellationRequested) return START_NOT_STICKY
        // Each accepted start has a foreground obligation, including a start
        // delivered to an existing instance or immediately followed by stop.
        promoteColdStart()
        if (cancellationRequested) {
            // The flag also covers a START accepted before the caller requested stop.
            stopWakeLock()
            stopSelfResult(startId)
            return START_NOT_STICKY
        }
        // Replace the immediate shortService notification with dataSync for
        // the transfer lifetime. A rejected type retries shortService before
        // stopping, including when the early promotion could not complete.
        val notification = buildNotification(intent?.getStringExtra(EXTRA_TEXT))
        if (!promoteToForeground(notification)) {
            generation?.let { onLeaseState?.invoke(it, "promotion_failed") }
            stopWakeLock()
            stopSelfResult(startId)
            return START_NOT_STICKY
        }
        leaseGeneration = generation
        wakeLockLease.start(SystemClock.elapsedRealtime())
        activeStartId = startId
        activeService = this
        generation?.let { onLeaseState?.invoke(it, null) }
        return START_NOT_STICKY
    }

    @SuppressLint("InlinedApi")
    private fun promoteToForeground(notification: Notification): Boolean {
        if (!timeoutPolicy.canStart()) return false
        try {
            startForeground(
                SyncTransferKeepAlivePolicy.NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
            )
            return true
        } catch (e: Exception) {
            Log.e(TAG, "startForeground(dataSync) rejected", e)
            if (ForegroundStartContract.mustPromoteShortServiceBeforeStop(Build.VERSION.SDK_INT)) {
                try {
                    startForeground(
                        SyncTransferKeepAlivePolicy.NOTIFICATION_ID,
                        notification,
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_SHORT_SERVICE
                    )
                } catch (fallback: Exception) {
                    Log.e(TAG, "startForeground(shortService) failed", fallback)
                }
            }
            return false
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onTaskRemoved(rootIntent: Intent?) {
        // Flutter dies with the task; do not leave a sync notification behind.
        stop(this)
        super.onTaskRemoved(rootIntent)
    }

    // Android 14+ limits shortService to about 3 minutes and Android 15+ limits dataSync to about
    // 6 hours in a rolling 24-hour period. When a limit is reached the system calls onTimeout;
    // if the service is still running a few seconds later, it crashes the process with
    // ForegroundServiceDidNotStopInTimeException.
    override fun onTimeout(startId: Int) {
        stopForTimeout()
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        if (fgsType and ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC != 0) {
            timeoutPolicy.onTimeout()
        }
        stopForTimeout()
    }

    private fun stopForTimeout() {
        Log.w(TAG, "Foreground service time limit reached; stopping sync keep-alive")
        leaseGeneration?.let { onLeaseState?.invoke(it, "timeout") }
        leaseGeneration = null
        stopWakeLock()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        stopWakeLock()
        stopForeground(STOP_FOREGROUND_REMOVE)
        super.onDestroy()
    }

    private fun queueWakeLockRenewal() {
        val ticket = wakeLockLease.claimProgress(SystemClock.elapsedRealtime()) ?: return
        handler.post {
            if (!cancellationRequested && activeService === this) {
                wakeLockLease.renew(ticket, SystemClock.elapsedRealtime())
            }
        }
    }

    private fun stopWakeLock() {
        if (activeService === this) activeService = null
        wakeLockLease.stop()
    }

    private fun acquireWakeLock(timeoutMs: Long) {
        val held = wakeLock ?: run {
            val pm = getSystemService(PowerManager::class.java) ?: return
            pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, SyncTransferKeepAlivePolicy.WAKE_LOCK_TAG).also {
                it.setReferenceCounted(false)
                wakeLock = it
            }
        }
        held.acquire(timeoutMs)
    }

    private fun releaseWakeLock() {
        val held = wakeLock
        if (held?.isHeld == true) {
            held.release()
        }
        wakeLock = null
    }

    private fun createNotificationChannel() {
        val channel = NotificationChannel(
            SyncTransferKeepAlivePolicy.NOTIFICATION_CHANNEL_ID,
            SyncTransferKeepAlivePolicy.NOTIFICATION_CHANNEL_NAME,
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            setShowBadge(false)
        }
        getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
    }

    private fun buildNotification(requestedText: String?): Notification {
        val launchIntent = packageManager.getLaunchIntentForPackage(packageName)
        val pendingIntent = if (launchIntent != null) {
            PendingIntent.getActivity(this, 0, launchIntent, PendingIntent.FLAG_IMMUTABLE)
        } else null

        return NotificationCompat.Builder(this, SyncTransferKeepAlivePolicy.NOTIFICATION_CHANNEL_ID)
            .setContentTitle(SyncTransferKeepAlivePolicy.DEFAULT_NOTIFICATION_TITLE)
            .setContentText(SyncTransferKeepAlivePolicy.resolveNotificationText(requestedText))
            .setSmallIcon(ForegroundStartContract.notificationIcon(applicationInfo.icon))
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setOngoing(true)
            .apply { if (pendingIntent != null) setContentIntent(pendingIntent) }
            .build()
    }
}

/** Persisted refusal window survives service and process recreation. */
internal class DataSyncTimeoutPolicy(private val preferences: SharedPreferences) {
    companion object {
        internal const val TIMED_OUT_AT_KEY = "data_sync_fgs_timed_out_at_ms"
        private const val REFUSAL_WINDOW_MS = 24L * 60 * 60 * 1000
    }

    fun onTimeout(nowMs: Long = System.currentTimeMillis()) {
        // Finish the durable write before timeout teardown can end the process.
        if (!preferences.edit().putLong(TIMED_OUT_AT_KEY, nowMs).commit()) {
            Log.e("SyncTransfer.FgService", "Failed to persist dataSync timeout timestamp")
        }
    }

    fun onAppForegrounded() {
        if (preferences.contains(TIMED_OUT_AT_KEY)) preferences.edit().remove(TIMED_OUT_AT_KEY).apply()
    }

    fun canStart(nowMs: Long = System.currentTimeMillis()): Boolean {
        if (!preferences.contains(TIMED_OUT_AT_KEY)) return true
        val timedOutAtEpochMs = preferences.getLong(TIMED_OUT_AT_KEY, 0L)
        return nowMs >= timedOutAtEpochMs && nowMs - timedOutAtEpochMs >= REFUSAL_WINDOW_MS
    }
}
