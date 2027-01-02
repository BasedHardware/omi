package com.friend.ios.sync

import android.content.Context
import android.os.Handler
import android.os.Looper
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

/**
 * Dart ↔ Android bridge for [SyncTransferForegroundService].
 *
 * A start succeeds after promotion to dataSync. Android sends `expired`
 * when an acquired lease reaches its time limit.
 */
object SyncTransferPlugin {
    private var engine: FlutterEngine? = null
    private var channel: MethodChannel? = null
    private val handler = Handler(Looper.getMainLooper())
    private var pending: PendingStart? = null

    private data class PendingStart(
        val generation: Long,
        val result: MethodChannel.Result,
        val timeout: Runnable,
    )

    fun register(flutterEngine: FlutterEngine, context: Context) {
        val appContext = context.applicationContext
        engine?.let(::unregister)
        engine = flutterEngine
        SyncTransferForegroundService.onLeaseState = ::onLeaseState
        channel = MethodChannel(
            flutterEngine.dartExecutor.binaryMessenger,
            SyncTransferKeepAlivePolicy.METHOD_CHANNEL
        )
        channel?.setMethodCallHandler { call, result ->
            when (call.method) {
                "start" -> {
                    val text = call.argument<String>("text")
                    val generation = call.argument<Number>("generation")?.toLong()
                    if (generation == null || !SyncTransferForegroundService.start(appContext, text, generation)) {
                        result.success(false)
                    } else {
                        finishPending(false)
                        val timeout = Runnable {
                            SyncTransferForegroundService.stop(appContext)
                            finishPending(false)
                        }
                        pending = PendingStart(generation, result, timeout)
                        handler.postDelayed(timeout, 10_000L)
                    }
                }
                "stop" -> {
                    SyncTransferForegroundService.stop(appContext)
                    finishPending(false)
                    result.success(null)
                }
                else -> result.notImplemented()
            }
        }
    }

    fun unregister(flutterEngine: FlutterEngine) {
        if (engine !== flutterEngine) return
        finishPending(false)
        SyncTransferForegroundService.onLeaseState = null
        channel?.setMethodCallHandler(null)
        channel = null
        engine = null
    }

    private fun onLeaseState(generation: Long, reason: String?) {
        if (pending?.generation == generation) {
            finishPending(reason == null)
        } else if (reason != null) {
            channel?.invokeMethod("expired", mapOf("generation" to generation, "reason" to reason))
        }
    }

    private fun finishPending(accepted: Boolean) {
        val start = pending ?: return
        pending = null
        handler.removeCallbacks(start.timeout)
        start.result.success(accepted)
    }
}
