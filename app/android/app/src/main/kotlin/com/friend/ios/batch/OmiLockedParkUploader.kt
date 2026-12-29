package com.friend.ios.batch

import android.content.Context
import android.util.Log
import androidx.work.Constraints
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequest
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import okhttp3.Call
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** One attempt per sealed park cut. The work database holds only a basename.
 * A process restart, handback or account change leaves retry to WAL intake. */
class OmiLockedParkUploader(context: Context, params: WorkerParameters) : Worker(context, params) {
    private class Pending(val file: File, val config: JSONObject) {
        @Volatile var call: Call? = null
    }

    companion object {
        private val pending = ConcurrentHashMap<String, Pending>()
        private val client by lazy { OkHttpClient.Builder().callTimeout(120, TimeUnit.SECONDS).build() }

        // Offline, a start would only fail and could renew the token for nothing: wait for a network.
        // Handback, release or process death still leaves the cut to WAL intake.
        internal fun request(name: String): OneTimeWorkRequest =
            OneTimeWorkRequestBuilder<OmiLockedParkUploader>()
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .setInputData(workDataOf("name" to name)).build()

        internal fun uploadUrl(config: JSONObject) = config.getString("apiBaseUrl").toHttpUrl().newBuilder()
            .addPathSegments("v2/sync-local-files")
            .apply {
                if (config.has("recordingSessionId")) addQueryParameter("recording_session_id", config.getString("recordingSessionId"))
            }.build()

        internal fun enqueue(context: Context, file: File, config: JSONObject) {
            pending[file.name] = Pending(file, config)
            try {
                WorkManager.getInstance(context).enqueue(request(file.name))
            } catch (_: Exception) {
                pending.remove(file.name)
                Log.w("LockedPark", "enqueue failed, retaining audio")
            }
        }

        internal fun release(name: String) {
            pending.remove(name)?.call?.cancel()
        }

        internal fun saveReceipt(file: File, bytes: ByteArray, code: Int, body: String) {
            if (code != 200 && code != 202) return
            val response = JSONObject(body)
            val job = response.opt("job_id") as? String ?: return
            if (job.isBlank() || response.optString("status") == "kept_on_device" || response.optString("reason_code") == "keep_on_device") return
            val digest = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
            val receipt = JSONObject().put("syncJobId", job).put("sha256", digest)
                .put("uploadedAt", System.currentTimeMillis() / 1000)
            val target = File(file.path + ".uploaded.json")
            val part = File(target.path + ".part")
            part.writeText(receipt.toString())
            check(part.renameTo(target))
        }
    }

    override fun doWork(): Result {
        val name = inputData.getString("name") ?: return Result.success()
        val item = pending[name] ?: return Result.success()
        try {
            val config = item.config
            val owner = config.getString("uid")
            val prefs = applicationContext.getSharedPreferences(BaseBatchAudioWriter.FLUTTER_PREFS, Context.MODE_PRIVATE)
            val values = SharedPreferencesValues(prefs)
            fun current() = !isStopped && pending[name] === item && values.string("uid") == owner &&
                FirebaseIdTokenSource.uid() == owner && values.boolean("autoSyncOfflineRecordings", true) &&
                !values.boolean("batchModeEnabled") && !values.boolean("onDeviceOverflowActive") &&
                values.string("customSttConfig") == config.optString("sttSnapshot")
            if (!current()) return Result.success()
            var token = values.string("nativeAuthToken")
            if ((jwtExpiryMs(token, owner) ?: 0L) <= System.currentTimeMillis() + 120_000L) {
                val ready = CountDownLatch(1)
                NativeAuthTokenRenewer(prefs).renew(owner) { token = it.orEmpty(); ready.countDown() }
                if (!ready.await(15, TimeUnit.SECONDS) || token.isEmpty()) return Result.success()
            }
            val url = uploadUrl(config)
            if (!url.isHttps) return Result.success()
            val bytes = item.file.readBytes()
            val multipart = MultipartBody.Builder().setType(MultipartBody.FORM)
                .addFormDataPart("files", name, bytes.toRequestBody("application/octet-stream".toMediaType())).build()
            val request = Request.Builder().url(url).post(multipart).header("Authorization", "Bearer $token")
                .header("X-App-Platform", "android").header("X-Device-Id-Hash", config.optString("deviceIdHash"))
            if (config.optBoolean("phoneFirst")) request.header("X-Omi-Phone-First", "1")
            config.optJSONObject("geolocation")?.let { request.header("X-Omi-Conversation-Geolocation", it.toString()) }
            val call = client.newCall(request.build())
            item.call = call
            if (!current()) return Result.success()
            call.execute().use { response ->
                if (response.isSuccessful && item.file.exists()) {
                    saveReceipt(item.file, bytes, response.code, response.body?.string().orEmpty())
                }
            }
        } catch (_: Exception) {
            Log.w("LockedPark", "upload failed, retaining audio")
        } finally {
            pending.remove(name, item)
        }
        return Result.success()
    }
}
