package com.friend.ios.batch

import android.content.Context
import android.util.Log
import androidx.work.Constraints
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequest
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import org.json.JSONObject
import java.io.File
import java.util.Base64
import java.util.concurrent.TimeUnit

/** Durable fallback for sealed native background journals. */
class AndroidBackgroundBatchUploadWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    companion object {
        private const val TAG = "OmiBgBatchUpload"
        private val client by lazy { OkHttpClient.Builder().callTimeout(120, TimeUnit.SECONDS).build() }

        internal fun request(name: String): OneTimeWorkRequest = OneTimeWorkRequestBuilder<AndroidBackgroundBatchUploadWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setInputData(workDataOf("name" to name))
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
            .build()

        internal fun dispatch(context: Context, file: File, connected: Boolean) {
            try {
                WorkManager.getInstance(context).enqueueUniqueWork(
                    "omi-native-batch-${file.name}",
                    androidx.work.ExistingWorkPolicy.KEEP,
                    request(file.name),
                )
            } catch (error: Exception) {
                Log.w(TAG, "Could not queue native batch retry", error)
            }
            if (connected) {
                Thread({
                    try { upload(context.applicationContext, file) } catch (error: Exception) {
                        Log.w(TAG, "Direct native batch upload deferred", error)
                    }
                }, "omi-native-batch-upload").start()
            }
        }

        private fun currentOwner(values: NativeBlePreferences, owner: String, token: String): Boolean =
            NativeBatchUploadState.accountMatches(owner, FirebaseIdTokenSource.uid(), values.string("uid"), tokenSubject(token))

        internal fun tokenSubject(token: String): String? = try {
            val parts = token.split('.')
            if (parts.size != 3) null else JSONObject(String(Base64.getUrlDecoder().decode(parts[1]), Charsets.UTF_8))
                .optString("sub").takeIf { it.isNotBlank() }
        } catch (_: Exception) { null }

        internal fun uploadPermitted(
            values: NativeBlePreferences,
            owner: String,
            firebaseUid: String?,
            token: String,
            nowMs: Long = System.currentTimeMillis(),
        ): Boolean =
            NativeBatchUploadState.accountMatches(owner, firebaseUid, values.string("uid"), tokenSubject(token)) &&
                values.boolean("autoSyncOfflineRecordings", true) &&
                values.boolean("nativeBackgroundPrivateCloudSyncEnabled") &&
                values.string("nativeBackgroundPrivateCloudSyncUid") == owner &&
                values.string("customSttConfig").isEmpty() &&
                values.string("nativeLocalPreviewGrantUid") == owner &&
                values.long("nativeLocalPreviewGrantExpiresAtMs", 0L) > nowMs

        internal fun uploadPath(metadata: JSONObject): String? {
            if (!metadata.has("recording_session_id") && metadata.opt("post_handoff") == true) return "/v2/sync-local-files"
            val session = metadata.optString("recording_session_id")
            if (session.isBlank()) return null
            return "/v2/sync-local-files?recording_session_id=${java.net.URLEncoder.encode(session, "UTF-8")}"
        }

        /** Shared by the connected fast path and WorkManager. `false` means keep/retry the file. */
        internal fun upload(context: Context, file: File): Boolean {
            val lockFile = File(file.path + ".lock")
            val lock = NativeBatchFileFlock.tryLock(lockFile) ?: return false
            lock.use {
                if (!file.isFile || file.name.endsWith(".part")) return true
                val journal = File(file.path + ".batch-journal")
                val metadata = try { JSONObject(journal.readText()) } catch (_: Exception) { return false }
                val owner = metadata.optString("owner_uid")
                val jobId = NativeBatchUploadState.persistedJob(metadata)
                val path = uploadPath(metadata) ?: return false
                if (owner.isBlank() || metadata.optString("file_path") != file.name) return false
                val prefs = context.getSharedPreferences(BaseBatchAudioWriter.FLUTTER_PREFS, Context.MODE_PRIVATE)
                val values = SharedPreferencesValues(prefs)
                fun permitted(token: String): Boolean =
                    uploadPermitted(values, owner, FirebaseIdTokenSource.uid(), token)

                if (metadata.optString("status") == "synced" || metadata.optBoolean("on_device_only") ||
                    metadata.optJSONObject("custody")?.optString("state") in setOf("needsUser", "serverConfirmed")) return true
                if (NativeBatchUploadState.deferred(metadata, System.currentTimeMillis())) return false
                if (jobId.isNotBlank()) {
                    return poll(context, file, journal, metadata, owner, values, jobId)
                }
                var token = values.string("nativeAuthToken").ifEmpty { values.string("authToken") }
                if (!permitted(token) || (jwtExpiryMs(token, owner) ?: 0L) <= System.currentTimeMillis() + 120_000L) {
                    val ready = java.util.concurrent.CountDownLatch(1)
                    NativeAuthTokenRenewer(prefs).renew(owner) { token = it.orEmpty(); ready.countDown() }
                    if (!ready.await(15, TimeUnit.SECONDS) || !permitted(token)) return false
                }
                val config = try { JSONObject(values.string("nativeBleStreamConfig")) } catch (_: Exception) { return false }
                val base = config.optString("apiBaseUrl").trimEnd('/')
                if (!base.startsWith("https://")) return false
                metadata.put("upload_sha256", AndroidBackgroundBatchJournal.sha256(file))
                val request = Request.Builder()
                    .url(base + path)
                    .header("Authorization", "Bearer $token")
                    .header("X-App-Platform", "android")
                    .header("X-Device-Id-Hash", values.string("deviceIdHash"))
                    .post(MultipartBody.Builder().setType(MultipartBody.FORM)
                        .addFormDataPart("files", file.name, file.asRequestBody("application/octet-stream".toMediaType()))
                        .build())
                    .build()
                if (!permitted(token)) return false
                val response = try { client.newCall(request).execute() } catch (_: Exception) { return false }
                response.use {
                    if (it.code == 401 || it.code == 403) return false
                    val body = try { JSONObject(it.body?.string().orEmpty()) } catch (_: Exception) { null }
                    if (!permitted(token)) return false
                    val now = System.currentTimeMillis()
                    val answer = NativeBatchUploadState.envelope(it.code, body, metadata.getString("upload_sha256"), now)
                        ?: return false
                    if (answer.getString("state") in setOf("serverConfirmed", "settledUnproved")) {
                        return AndroidBackgroundBatchJournal.finish(file, journal, metadata, body ?: return false)
                    }
                    NativeBatchUploadState.applyAnswer(metadata, answer, now)
                    AndroidBackgroundBatchJournal.persist(journal, metadata)
                    return when (answer.getString("state")) {
                        "serverProcessing" -> poll(context, file, journal, metadata, owner, values, answer.getString("job_id"))
                        "waitingServer" -> false
                        else -> true
                    }
                }
            }
        }

        private fun poll(
            context: Context,
            file: File,
            journal: File,
            metadata: JSONObject,
            owner: String,
            values: NativeBlePreferences,
            jobId: String,
        ): Boolean {
            var token = values.string("nativeAuthToken").ifEmpty { values.string("authToken") }
            if (!currentOwner(values, owner, token) ||
                (jwtExpiryMs(token, owner) ?: 0L) <= System.currentTimeMillis() + 120_000L) {
                val prefs = context.getSharedPreferences(BaseBatchAudioWriter.FLUTTER_PREFS, Context.MODE_PRIVATE)
                val ready = java.util.concurrent.CountDownLatch(1)
                NativeAuthTokenRenewer(prefs).renew(owner) { token = it.orEmpty(); ready.countDown() }
                if (!ready.await(15, TimeUnit.SECONDS) || !currentOwner(values, owner, token)) return false
            }
            val config = try { JSONObject(values.string("nativeBleStreamConfig")) } catch (_: Exception) { return false }
            val base = config.optString("apiBaseUrl").trimEnd('/')
            if (!base.startsWith("https://")) return false
            val deadline = System.currentTimeMillis() + TimeUnit.MINUTES.toMillis(7)
            while (System.currentTimeMillis() < deadline) {
                if (!currentOwner(values, owner, token) ||
                    (jwtExpiryMs(token, owner) ?: 0L) <= System.currentTimeMillis() + 120_000L) return false
                val request = Request.Builder()
                    .url("$base/v2/sync-local-files/${java.net.URLEncoder.encode(jobId, "UTF-8")}")
                    .header("Authorization", "Bearer $token")
                    .get().build()
                val response = try { client.newCall(request).execute() } catch (_: Exception) { return false }
                val code = response.code
                val body = response.use {
                    if (code == 404 || code == 410) null
                    else runCatching { JSONObject(it.body?.string().orEmpty()) }.getOrNull()
                }
                if (!currentOwner(values, owner, token) ||
                    (jwtExpiryMs(token, owner) ?: 0L) <= System.currentTimeMillis()) return false
                if (body != null && body.has("job_id") && body.optString("job_id") != jobId) return false
                val now = System.currentTimeMillis()
                val answer = NativeBatchUploadState.envelope(code, body, metadata.optString("upload_sha256"), now)
                when (answer?.getString("state")) {
                    "waitingServer", "needsUser", "phoneOnly" -> {
                        NativeBatchUploadState.applyAnswer(metadata, answer, now)
                        AndroidBackgroundBatchJournal.persist(journal, metadata)
                        return answer.getString("state") != "waitingServer"
                    }
                    "serverConfirmed", "settledUnproved" -> {
                        if (body == null || body.optString("job_id") != jobId ||
                            body.optString("status") !in setOf("completed", "synced")) return false
                        return AndroidBackgroundBatchJournal.finish(file, journal, metadata, body)
                    }
                }
                if (NativeBatchUploadState.dropFinishedJob(metadata, code, body)) {
                    AndroidBackgroundBatchJournal.persist(journal, metadata)
                    return false
                }
                if (body == null || code !in setOf(200, 202)) return false
                val delayMs = body.optLong("poll_after_ms", 3000L).coerceIn(1000L, 30_000L)
                Thread.sleep(delayMs)
            }
            return false
        }
    }

    override fun doWork(): Result {
        val name = inputData.getString("name") ?: return Result.success()
        val directory = applicationContext.getSharedPreferences(BaseBatchAudioWriter.FLUTTER_PREFS, Context.MODE_PRIVATE)
            .getString("flutter.batchAudioDir", null) ?: return Result.success()
        val file = File(directory, name)
        return try {
            if (upload(applicationContext, file)) Result.success() else Result.retry()
        } catch (_: Exception) {
            Result.retry()
        }
    }
}
