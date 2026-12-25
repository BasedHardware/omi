package com.friend.ios.ble

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log

/**
 * An app update kills the process and Android restarts neither a sticky service nor the
 * app, so the pendant stayed disconnected until the app was next opened.
 */
class AppUpdatedReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        val app = context.applicationContext
        val saved = savedDeviceToRestore(app)
        Log.i("OmiBle.AppUpdated", "App updated; restoring saved device: ${saved != null}")
        if (saved == null) return
        OmiBleForegroundService.startService(app, saved.first, requiresBond = saved.second, caller = "AppUpdated")
    }
}
