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
import java.io.FileOutputStream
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
                    if (it.code != 202) return false
                    val body = try { JSONObject(it.body?.string().orEmpty()) } catch (_: Exception) { return false }
                    if (!permitted(token)) return false
                    when (val receipt = NativeBatchUploadState.receipt(body)) {
                        NativeBatchUploadState.StartReceipt.KeptOnDevice -> {
                            metadata.put("on_device_only", true).put("captured_on_device_only", false)
                                .put("kept_for_allowance", true)
                            persist(journal, metadata)
                            return true
                        }
                        NativeBatchUploadState.StartReceipt.Retry -> return false
                        is NativeBatchUploadState.StartReceipt.Job -> {
                            val acceptedJob = receipt.id
                            if (!permitted(token)) return false
                            // The job handle becomes durable before any status poll or deletion.
                            NativeBatchUploadState.withJob(metadata, acceptedJob, System.currentTimeMillis() / 1000)
                            persist(journal, metadata)
                            return poll(context, file, journal, metadata, owner, values, acceptedJob)
                        }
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
                var delayMs = 3000L
                val status = response.use {
                    if (!it.isSuccessful) return false
                    val body = try { JSONObject(it.body?.string().orEmpty()) } catch (_: Exception) { return false }
                    delayMs = body.optLong("poll_after_ms", 3000L).coerceIn(1000L, 30_000L)
                    body.optString("status")
                }
                if (NativeBatchUploadState.mayDelete(status)) {
                    if (!currentOwner(values, owner, token) ||
                        (jwtExpiryMs(token, owner) ?: 0L) <= System.currentTimeMillis()) return false
                    // The file lock fences Dart upload/recovery through the terminal receipt and delete.
                    if (!file.delete()) return false
                    journal.delete()
                    File(file.path + ".lock").delete()
                    return true
                }
                if (status == "failed" || status == "partial_failure" || status == "privacy_blocked") return false
                Thread.sleep(delayMs)
            }
            return false
        }

        private fun persist(journal: File, metadata: JSONObject) {
            val temp = File(journal.path + ".tmp")
            FileOutputStream(temp).use { out ->
                out.write(metadata.toString().toByteArray(Charsets.UTF_8))
                out.flush()
                out.fd.sync()
            }
            if (!temp.renameTo(journal)) throw java.io.IOException("journal update failed")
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
