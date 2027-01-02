package com.friend.ios.ble

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.NotificationCompat
import com.friend.ios.R

/**
 * An app update kills the process and Android restarts neither a sticky service nor the
 * app, so the pendant stayed disconnected until the app was next opened. With Background
 * Mode off the link may not come back on its own, so the owner is told instead.
 */
class AppUpdatedReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        val app = context.applicationContext
        val saved = savedDeviceToRestore(app)
        Log.i(TAG, "App updated; restoring saved device: ${saved != null}")
        if (saved != null) {
            val started = OmiBleForegroundService.startService(app, saved.first, saved.second, caller = "AppUpdated")
            if (!started && savedDeviceToRestore(app) == saved) showReconnectNotice(app)
        } else if (updateCutLink(app)) {
            showReconnectNotice(app)
        }
    }

    private fun showReconnectNotice(app: Context) {
        val title = app.getString(R.string.app_updated_title)
        val manager = app.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, title, NotificationManager.IMPORTANCE_DEFAULT)
        )
        val launch = app.packageManager.getLaunchIntentForPackage(app.packageName) ?: return
        manager.notify(
            NOTIFICATION_ID,
            NotificationCompat.Builder(app, CHANNEL_ID)
                .setContentTitle(title)
                .setContentText(app.getString(R.string.app_updated_reconnect))
                .setSmallIcon(BleForegroundStart.NOTIFICATION_ICON)
                .setContentIntent(PendingIntent.getActivity(app, 0, launch, PendingIntent.FLAG_IMMUTABLE))
                .setAutoCancel(true)
                .build(),
        )
    }

    companion object {
        private const val TAG = "OmiBle.AppUpdated"
        internal const val CHANNEL_ID = "omi_app_updated"
        internal const val NOTIFICATION_ID = 2004 // BLE 2001, phone-mic 2002, transfer 2003

        /** The app is open, so its launch reconnect has taken over. */
        fun dismissNotice(context: Context) {
            context.getSystemService(NotificationManager::class.java).cancel(NOTIFICATION_ID)
        }
    }
}
