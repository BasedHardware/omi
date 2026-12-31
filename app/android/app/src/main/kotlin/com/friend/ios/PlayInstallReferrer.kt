package com.friend.ios

import android.content.Context
import android.content.SharedPreferences
import android.net.Uri
import com.android.installreferrer.api.InstallReferrerClient
import com.android.installreferrer.api.InstallReferrerStateListener
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel
import io.flutter.plugin.common.StandardMethodCodec
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

internal object PlayInstallReferrer {
    private const val ATTEMPTED = "attempted"
    private val keys = listOf("install_source", "install_medium", "install_campaign")
    private val token = Regex("[a-z][a-z0-9_-]{0,47}")

    fun register(context: Context, messenger: BinaryMessenger) {
        // Serial background queue: neither disk nor Play IPC runs on the UI thread.
        val channel = MethodChannel(
            messenger, "com.omi/install_referrer", StandardMethodCodec.INSTANCE, messenger.makeBackgroundTaskQueue(),
        )
        channel.setMethodCallHandler { call, result ->
            val response = runCatching {
                val prefs = context.getSharedPreferences("play_install_referrer", Context.MODE_PRIVATE)
                when (call.method) {
                    "capture" -> {
                        capture(prefs) {
                            // Don't attribute an existing installation on its first upgrade to this build.
                            val info = context.packageManager.getPackageInfo(context.packageName, 0)
                            if (info.firstInstallTime == info.lastUpdateTime) queryPlay(context) else null
                        }
                        null
                    }
                    "take" -> take(prefs)
                    else -> return@setMethodCallHandler result.notImplemented()
                }
            }
            result.success(response.getOrNull())
        }
    }

    // Separate installation preferences survive sign-out. Claim before binding, even if
    // Play is unavailable or the process dies. Only the sanitized fields can be pending.
    @Synchronized
    internal fun capture(prefs: SharedPreferences, query: () -> String?) {
        if (prefs.getBoolean(ATTEMPTED, false) || !prefs.edit().putBoolean(ATTEMPTED, true).commit()) return
        val fields = runCatching { parse(query()) }.getOrNull() ?: return
        if (fields.isNotEmpty()) {
            val edit = prefs.edit()
            fields.forEach { (key, value) -> edit.putString(key, value) }
            edit.apply()
        }
    }

    @Synchronized
    internal fun take(prefs: SharedPreferences): Map<String, String> {
        val fields = keys.mapNotNull { key -> prefs.getString(key, null)?.let { key to it } }.toMap()
        if (fields.isNotEmpty()) {
            val edit = prefs.edit()
            keys.forEach { edit.remove(it) }
            edit.commit()
        }
        return fields
    }

    internal fun parse(raw: String?): Map<String, String> {
        if (raw.isNullOrEmpty() || raw.length > 2048) return emptyMap()
        // Play normally returns the inner query. Also accept a wrapped Play URL.
        fun query(value: String) = Uri.Builder().scheme("https").authority("play.google.com")
            .encodedQuery(value.substringAfter('?').substringBefore('#')).build()
        val outer = query(if ('=' in raw) raw else Uri.decode(raw))
        val params = outer.getQueryParameter("referrer")?.let(::query) ?: outer
        fun field(key: String) = params.getQueryParameters(key).singleOrNull()?.lowercase()?.takeIf(token::matches)
        if (field("utm_source") != "box_qr" || field("utm_medium") != "packaging") return emptyMap()
        return buildMap {
            put("install_source", "box_qr")
            put("install_medium", "packaging")
            field("utm_campaign")?.let { put("install_campaign", it) }
        }
    }

    private fun queryPlay(context: Context): String? {
        val client = InstallReferrerClient.newBuilder(context).build()
        val ready = CountDownLatch(1)
        var connected = false
        try {
            client.startConnection(object : InstallReferrerStateListener {
                override fun onInstallReferrerSetupFinished(responseCode: Int) {
                    connected = responseCode == InstallReferrerClient.InstallReferrerResponse.OK
                    ready.countDown()
                }
                override fun onInstallReferrerServiceDisconnected() = ready.countDown()
            })
            if (!ready.await(1500, TimeUnit.MILLISECONDS) || !connected || !client.isReady) return null
            return client.installReferrer.installReferrer
        } finally {
            client.endConnection()
        }
    }
}
