package com.friend.ios.sync

import android.content.Context
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

/**
 * Dart ↔ Android bridge for [SyncTransferForegroundService].
 *
 * Dart requests `start` or `stop`. Android sends `expired` if an
 * accepted start cannot promote to dataSync or reaches its time limit.
 */
object SyncTransferPlugin {
    private var engine: FlutterEngine? = null
    private var channel: MethodChannel? = null

    fun register(flutterEngine: FlutterEngine, context: Context) {
        val appContext = context.applicationContext
        engine = flutterEngine
        channel = MethodChannel(
            flutterEngine.dartExecutor.binaryMessenger,
            SyncTransferKeepAlivePolicy.METHOD_CHANNEL
        )
        channel?.setMethodCallHandler { call, result ->
            when (call.method) {
                "start" -> {
                    val text = call.argument<String>("text")
                    val generation = call.argument<Number>("generation")?.toLong()
                    result.success(SyncTransferForegroundService.start(appContext, text, generation))
                }
                "stop" -> {
                    SyncTransferForegroundService.stop(appContext)
                    result.success(null)
                }
                else -> result.notImplemented()
            }
        }
    }

    fun unregister(flutterEngine: FlutterEngine) {
        if (engine !== flutterEngine) return
        channel?.setMethodCallHandler(null)
        channel = null
        engine = null
    }

    internal fun notifyExpired(generation: Long?, reason: String) {
        if (generation == null) return
        channel?.invokeMethod("expired", mapOf("generation" to generation, "reason" to reason))
    }
}
