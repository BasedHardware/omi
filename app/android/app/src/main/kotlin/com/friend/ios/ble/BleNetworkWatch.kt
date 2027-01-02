package com.friend.ios.ble

import android.net.ConnectivityManager
import android.net.Network
import android.os.Handler
import android.util.Log

/** Main-thread connectivity for unattended capture. Keep the snapshot if Android refuses callbacks. */
internal class BleNetworkWatch(
    private val connectivity: ConnectivityManager?,
    private val handler: Handler,
    private val changed: (Boolean) -> Unit,
) : ConnectivityManager.NetworkCallback() {
    var online = false
        private set
    private var stopped = false
    private val retry = Runnable {
        if (!stopped) {
            val previous = online
            register(allowRetry = false)
            if (previous != online) changed(online)
        }
    }

    fun start() = register(allowRetry = true)

    private fun register(allowRetry: Boolean) {
        val manager = connectivity ?: return
        online = manager.activeNetwork != null
        try {
            manager.registerDefaultNetworkCallback(this, handler)
        } catch (e: RuntimeException) {
            Log.w("OmiBle.Network", "Network watch unavailable", e)
            if (allowRetry) handler.postDelayed(retry, 5_000L)
        }
    }

    override fun onAvailable(network: Network) {
        if (stopped) return
        online = true
        changed(true)
    }

    override fun onLost(network: Network) {
        if (stopped) return
        online = false
        changed(false)
    }

    fun stop() {
        stopped = true
        handler.removeCallbacks(retry)
        try {
            connectivity?.unregisterNetworkCallback(this)
        } catch (_: RuntimeException) {
            // Registration may have been refused.
        }
    }
}
