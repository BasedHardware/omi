package com.friend.ios.batch

import com.friend.ios.BuildConfig

import com.friend.ios.ble.OmiBleManager

import android.content.Context
import android.os.StatFs
import android.util.Log
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import java.net.URLEncoder
import java.io.File
import java.util.ArrayDeque
import java.util.Base64
import java.util.Locale
import java.util.concurrent.TimeUnit

class OmiBackgroundAudioStreamer internal constructor(
    private val preferences: NativeBlePreferences,
    private val openSocket: (Request, WebSocketListener) -> WebSocket,
    private val flutterAlive: () -> Boolean,
    private val nowMs: () -> Long,
    private val log: (Int, String) -> Unit,
    private val renewToken: (uid: String, onResult: (String?) -> Unit) -> Unit,
    private val lock: Any = Any(),
    private val dispatchUpload: (file: File, connected: Boolean) -> Unit = { _, _ -> },
    private val availableBytes: (File) -> Long = { StatFs(it.absolutePath).availableBytes },
    private val unattendedCaptureEnabled: Boolean = UNATTENDED_CAPTURE_ENABLED,
) {
    constructor(context: Context) : this(
        SharedPreferencesValues(context.getSharedPreferences(FLUTTER_PREFS, Context.MODE_PRIVATE)),
        OkHttpClient.Builder().pingInterval(20, TimeUnit.SECONDS).connectTimeout(15, TimeUnit.SECONDS)
            .build().let { client -> { request, listener -> client.newWebSocket(request, listener) } },
        { OmiBleManager.isFlutterAlive },
        System::currentTimeMillis,
        { priority, message -> Log.println(priority, TAG, message) },
        NativeAuthTokenRenewer(context.getSharedPreferences(FLUTTER_PREFS, Context.MODE_PRIVATE))::renew,
        dispatchUpload = { file, connected -> AndroidBackgroundBatchUploadWorker.dispatch(context, file, connected) },
    )
    companion object {
        private const val TAG = "OmiBle.BgAudio"
        private const val FLUTTER_PREFS = "FlutterSharedPreferences"
        private const val DEFAULT_API_BASE_URL = "https://api.omiapi.com/"
        private const val MAX_PENDING_FRAMES = 200
        private const val RECONNECT_BACKOFF_MS = 3_000L
        private const val TOKEN_EXPIRY_MARGIN_MS = 5 * 60_000L
        private const val RENEW_TIMEOUT_MS = 15_000L
        private const val EARLY_RENEW_WAIT_MS = 2_000L
        private const val RENEW_MIN_INTERVAL_MS = 30_000L
        private const val MAX_CACHED_TRANSCRIPT_MESSAGES = 200
        private const val UNDELIVERABLE_AFTER_MS = 30_000L
        // The 20 second ping needs up to 40 seconds to notice that an open socket is dead.
        private const val KEPT_AFTER_MS = 45_000L
        private val transcriptCacheLock = Any()
        private val cachedTranscriptMessages = ArrayDeque<String>()
        @Volatile
        private var cachedTranscriptUid: String? = null

        fun drainCachedTranscriptMessages(): List<String> =
            synchronized(transcriptCacheLock) {
                if (cachedTranscriptMessages.isEmpty()) {
                    emptyList()
                } else {
                    val messages = cachedTranscriptMessages.toList()
                    cachedTranscriptMessages.clear()
                    messages
                }
            }
    }

    private val settingsReader = NativeBleStreamSettingsReader(preferences, readConfigUid = unattendedCaptureEnabled)

    @Volatile
    private var hasNativeState = false
    private data class PendingFrame(
        val bytes: ByteArray,
        val admittedPolicy: CaptureAdmissionPolicy,
    )

    private val pendingFrames = ArrayDeque<PendingFrame>()
    private var socket: WebSocket? = null
    private var connecting = false
    private var connected = false
    private var activeSettings: NativeBleStreamSettings? = null
    private var batchJournal: AndroidBackgroundBatchJournal? = null
    private var sentFrames = 0
    @Volatile
    private var lastFailureAtMs = 0L

    // How much audio came since a socket last stayed open for KEPT_AFTER_MS. Quiet and muted time do
    // not count: the pendant sends nothing then. A socket that closes sooner does not end the count:
    // in a transcription outage the server accepts one and closes it again.
    @Volatile
    private var undeliveredMs = 0L
    private var lastFrameAtMs = 0L
    private var openedAtMs = 0L

    private class Renewal(val uid: String, val staleToken: String, val startedAtMs: Long, val refused: Boolean) {
        var dispatched = false
    }

    // The ID token lasts an hour and only Dart renews it, so renew here when Flutter is gone.
    private var renewal: Renewal? = null
    private var nextRenewalAtMs = 0L
    private var nextRefusedRenewalAtMs = 0L

    fun isConfiguredFor(address: String): Boolean {
        val config = settingsReader.config() ?: return false
        return config.deviceId.equals(address, ignoreCase = true)
    }

    fun seal(reason: String) = sealBatchJournal(reason)

    fun configuredAudioTargetFor(address: String): Pair<String, String>? {
        val config = settingsReader.config() ?: return null
        if (!config.deviceId.equals(address, ignoreCase = true)) return null
        return config.serviceUuid to config.characteristicUuid
    }

    /** True after every 30 seconds of audio that no socket stayed open to take. */
    fun undeliverable(): Boolean {
        if (undeliveredMs < UNDELIVERABLE_AFTER_MS) return false
        return synchronized(lock) {
            (!connected && undeliveredMs >= UNDELIVERABLE_AFTER_MS).also { if (it) undeliveredMs = 0L }
        }
    }

    // Caller holds lock. A clock set back must not make an old socket look new.
    private fun socketKept() = connected && nowMs() - openedAtMs !in 0L until KEPT_AFTER_MS

    // Caller holds lock.
    private fun countUndelivered() {
        val now = nowMs()
        undeliveredMs = if (socketKept()) 0L else undeliveredMs + (now - lastFrameAtMs).coerceIn(0L, 1_000L)
        lastFrameAtMs = now
    }

    // Caller holds lock. Returns whether the socket had stayed open.
    private fun forgetSocket(): Boolean {
        val kept = unattendedCaptureEnabled && socketKept()
        if (kept) undeliveredMs = 0L
        socket = null
        connecting = false
        connected = false
        return kept
    }

    fun stop(reason: String) {
        sealBatchJournal(reason)
        var socketToClose: WebSocket? = null
        synchronized(lock) {
            socketToClose = socket
            if (socketToClose != null) {
                log(Log.INFO, "Stopping background transcription websocket ($reason)")
            }
            socket = null
            connecting = false
            connected = false
            activeSettings = null
            renewal = null
            nextRenewalAtMs = 0L
            nextRefusedRenewalAtMs = 0L
            undeliveredMs = 0L
            pendingFrames.clear()
            clearTranscriptsIfAccountChanged()
            hasNativeState = false
        }
        socketToClose?.close(1000, reason)
    }

    fun handleCharacteristic(address: String, serviceUuid: String, characteristicUuid: String, value: ByteArray) {
        val admission = CaptureAdmissionPolicy.load(preferences)
        if (!preferences.boolean("androidBgBatchJournalEnabled")) sealBatchJournal("flag_off")
        if (admission.muted) {
            sealBatchJournal("muted")
            // Legacy booleans have revision 0 and therefore cannot identify a
            // mute transition. Drop queued work when mute is observed so it
            // cannot be released later if the user unmutes before a revisioned
            // policy is written.
            synchronized(lock) { pendingFrames.clear() }
            return
        }
        val inactiveReason = when {
            flutterAlive() && preferences.boolean("nativeBleForegroundReady") -> "foreground_ready"
            !preferences.boolean("nativeBleStreamingEnabled") -> "disabled"
            else -> null
        }
        if (inactiveReason != null) {
            if (inactiveReason == "foreground_ready") sealBatchJournal("foreground_handover")
            clearTranscriptsIfAccountChanged()
            if (hasNativeState) {
                synchronized(lock) {
                    // A stale gate read must not tear down a newly enabled session.
                    if (flutterAlive() && preferences.boolean("nativeBleForegroundReady")) {
                        stop("foreground_ready")
                    } else if (!preferences.boolean("nativeBleStreamingEnabled")) {
                        stop("disabled")
                    }
                }
            }
            return
        }
        var socketToClose: WebSocket? = null
        synchronized(lock) {
            // Publish activation before re-reading gates. A racing disabled callback either
            // stops this state, or this callback observes the gate before opening a socket.
            hasNativeState = true
            if (flutterAlive() && preferences.boolean("nativeBleForegroundReady")) {
                stop("foreground_ready")
                return
            }
            val settings = settingsReader.settings()
            if (settings == null) {
                stop("disabled")
                return
            }
            val config = settings.config
            if (!config.deviceId.equals(address, ignoreCase = true) ||
                !matches(config, serviceUuid, characteristicUuid)) {
                hasNativeState = activeSettings != null || batchJournal != null
                return
            }

            val frames = transformFrames(config, value)
            if (frames.isEmpty()) {
                hasNativeState = activeSettings != null || batchJournal != null
                return
            }
            // Re-read immediately before admission. This protects the sink
            // against a policy transition while config/frame extraction ran.
            val currentAdmission = CaptureAdmissionPolicy.load(preferences)
            if (!currentAdmission.permits(admission.revision)) {
                hasNativeState = activeSettings != null || batchJournal != null
                return
            }
            var countedUndelivered = false
            for (frame in frames) {
                if (appendBatchJournalIfAdmitted(settings, frame)) {
                    if (socket != null || activeSettings != null || pendingFrames.isNotEmpty()) {
                        socketToClose = closeLiveSocketLocked("batch_journal_active") ?: socketToClose
                    }
                    continue
                }
                ensureSocket(settings)
                if (unattendedCaptureEnabled && !countedUndelivered) {
                    countUndelivered()
                    countedUndelivered = true
                }
                sendOrQueue(frame, admission)
            }
        }
        socketToClose?.close(1000, "batch_journal_active")
        dispatchRenewal()
    }

    private fun clearTranscriptsIfAccountChanged() {
        val uid = preferences.string("uid")
        if (cachedTranscriptUid == uid) return
        synchronized(transcriptCacheLock) {
            if (cachedTranscriptUid != uid) {
                cachedTranscriptMessages.clear()
                cachedTranscriptUid = uid
            }
        }
    }

    // Caller holds lock. Tears down an idle live socket when batch journaling takes over.
    private fun closeLiveSocketLocked(reason: String): WebSocket? {
        val socketToClose = socket
        if (socketToClose != null) {
            log(Log.INFO, "Closing background transcription websocket ($reason)")
        }
        forgetSocket()
        activeSettings = null
        renewal = null
        pendingFrames.clear()
        undeliveredMs = 0L
        return socketToClose
    }

    private fun openBatchJournal(
        directory: File,
        settings: NativeBleStreamSettings,
        session: String,
    ): AndroidBackgroundBatchJournal? = try {
        AndroidBackgroundBatchJournal(
            directory = directory,
            ownerUid = settings.uid,
            recordingSessionId = session,
            postHandoff = !preferences.claimJournalHandoff(settings.uid, settings.config.deviceId, session),
            codec = settings.config.codec,
            deviceId = settings.config.deviceId,
            startEpochSeconds = nowMs() / 1000,
            nowMs = nowMs,
            availableBytes = { availableBytes(directory) },
        ).also { batchJournal = it }
    } catch (_: Exception) {
        null
    }

    private fun appendBatchJournalIfAdmitted(settings: NativeBleStreamSettings, frame: ByteArray): Boolean {
        if (!journalAdmissionAllowed(settings)) {
            sealBatchJournal("admission_closed")
            return false
        }
        val session = settings.config.recordingSessionId ?: return false
        val directoryPath = preferences.string("batchAudioDir")
        if (directoryPath.isBlank()) return false
        val directory = File(directoryPath)
        var journal = batchJournal
        if (journal != null && (!journal.isOpen ||
                journal.ownerUid != settings.uid ||
                journal.recordingSessionId != session ||
                journal.codec != settings.config.codec ||
                journal.file.parentFile?.absolutePath != directory.absolutePath)) {
            sealBatchJournal("journal_rotated")
            journal = null
        }
        if (journal == null) {
            journal = openBatchJournal(directory, settings, session) ?: return false
        }
        if (journal.append(frame)) return true
        if (!journal.isOpen && journal.sealReason == "duration") {
            sealBatchJournal("duration")
            val nextJournal = openBatchJournal(directory, settings, session) ?: return false
            if (nextJournal.append(frame)) return true
            sealBatchJournal(nextJournal.sealReason ?: "write_error")
            return false
        }
        sealBatchJournal(journal.sealReason ?: "write_error")
        return false
    }

    private fun journalAdmissionAllowed(settings: NativeBleStreamSettings): Boolean {
        val grantExpiry = preferences.long("nativeLocalPreviewGrantExpiresAtMs", 0L)
        return preferences.boolean("androidBgBatchJournalEnabled") &&
            settings.config.codec in listOf("opus", "opus_fs320") &&
            settings.config.recordingSessionId?.isNotBlank() == true &&
            preferences.string("uid") == settings.uid &&
            preferences.boolean("autoSyncOfflineRecordings", true) &&
            preferences.boolean("nativeBackgroundPrivateCloudSyncEnabled") &&
            preferences.string("nativeBackgroundPrivateCloudSyncUid") == settings.uid &&
            preferences.string("customSttConfig").isEmpty() &&
            preferences.string("nativeLocalPreviewGrantUid") == settings.uid &&
            grantExpiry > nowMs()
    }

    private fun sealBatchJournal(reason: String) {
        val journal = batchJournal ?: return
        batchJournal = null
        journal.seal(reason)
        if (journal.file.isFile && journal.file.length() > 0) {
            dispatchUpload(journal.file, connected)
        }
    }

    private fun matches(config: NativeBleStreamConfig, serviceUuid: String, characteristicUuid: String): Boolean =
        config.serviceUuid.equals(serviceUuid, ignoreCase = true) &&
            config.characteristicUuid.equals(characteristicUuid, ignoreCase = true)

    private fun transformFrames(config: NativeBleStreamConfig, value: ByteArray): List<ByteArray> =
        when (config.deviceType) {
            "omi", "openglass" -> {
                if (value.size <= 3) emptyList() else listOf(value.copyOfRange(3, value.size))
            }
            "friendPendant" -> {
                if (value.size <= 5) {
                    emptyList()
                } else {
                    val payload = value.copyOfRange(0, value.size - 5)
                    val frames = mutableListOf<ByteArray>()
                    var offset = 0
                    while (offset + 30 <= payload.size) {
                        frames.add(payload.copyOfRange(offset, offset + 30))
                        offset += 30
                    }
                    frames
                }
            }
            else -> {
                log(Log.WARN, "Unsupported background BLE audio device type: ${config.deviceType}")
                emptyList()
            }
        }

    // Caller holds lock, including forwarding, so reconfiguration cannot leak queued frames.
    private fun ensureSocket(settings: NativeBleStreamSettings) {
        if (activeSettings != settings) {
            val previous = activeSettings
            val incompatible = previous != null &&
                (previous.uid != settings.uid ||
                    previous.config.copy(geolocation = null) != settings.config.copy(geolocation = null))
            synchronized(transcriptCacheLock) {
                if (cachedTranscriptUid != settings.uid) cachedTranscriptMessages.clear()
                cachedTranscriptUid = settings.uid
            }
            socket?.close(1000, "reconfigure")
            forgetSocket()
            if (incompatible) pendingFrames.clear()
            activeSettings = settings
        }
        if ((connecting || connected) && socket != null) return
        val sinceFailure = nowMs() - lastFailureAtMs
        if (sinceFailure < RECONNECT_BACKOFF_MS && (!unattendedCaptureEnabled || sinceFailure >= 0L)) return
        if (awaitingRenewal(settings)) return

        val request = buildRequest(buildUrl(settings), settings)
        connecting = true
        connected = false
        sentFrames = 0
        log(Log.INFO, "Opening background transcription websocket (codec=${settings.config.codec}, source=${settings.config.source})")
        socket = openSocket(request, listener())
    }

    // Caller holds lock. True while the socket must wait for a fresh token.
    private fun awaitingRenewal(settings: NativeBleStreamSettings): Boolean {
        val now = nowMs()
        val expiresAtMs = jwtExpiryMs(settings.token)
        val pending = renewal
        if (pending != null) {
            // A token the server still accepts waits only briefly: a slow early renewal must not cost audio.
            val usable = !pending.refused && expiresAtMs != null && expiresAtMs > now
            val limit = if (usable) EARLY_RENEW_WAIT_MS else RENEW_TIMEOUT_MS
            if (pending.uid == settings.uid && now - pending.startedAtMs < limit) return true
            // Account changed or the call is slow: its result is ignored and capture goes on.
            renewal = null
        }
        if (expiresAtMs == null) return false
        return expiresAtMs - now < TOKEN_EXPIRY_MARGIN_MS && requestRenewal(settings, now, refused = false)
    }

    // Caller holds lock. Rate limited so a refused account cannot hammer the token endpoint. A refusal
    // has its own limit: the server rejecting the token must not wait out an early renewal's interval.
    private fun requestRenewal(settings: NativeBleStreamSettings, now: Long, refused: Boolean): Boolean {
        if (renewal != null || now < (if (refused) nextRefusedRenewalAtMs else nextRenewalAtMs)) return false
        renewal = Renewal(settings.uid, settings.token, now, refused)
        nextRenewalAtMs = now + RENEW_MIN_INTERVAL_MS
        if (refused) nextRefusedRenewalAtMs = nextRenewalAtMs
        return true
    }

    // Runs outside lock: the renewer may answer synchronously.
    private fun dispatchRenewal() {
        val pending = synchronized(lock) {
            renewal?.takeUnless { it.dispatched }?.also { it.dispatched = true }
        } ?: return
        log(Log.INFO, "Renewing background transcription auth token")
        renewToken(pending.uid) { token -> onRenewed(pending, token) }
    }

    private fun onRenewed(pending: Renewal, token: String?) {
        val renewed = synchronized(lock) {
            // Ignore results that outlived stop(), the timeout or the account.
            if (renewal !== pending) return
            renewal = null
            if (preferences.string("uid") != pending.uid) return
            val fresh = !token.isNullOrEmpty() && token != pending.staleToken
            if (fresh) lastFailureAtMs = 0L
            fresh
        }
        if (renewed) log(Log.INFO, "Background auth token renewed")
        else log(Log.WARN, "Background auth token renewal failed")
    }

    private fun listener(): WebSocketListener = object : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
            synchronized(lock) {
                if (webSocket != socket) return
                if (flutterAlive() && preferences.boolean("nativeBleForegroundReady")) {
                    stop("foreground_ready")
                    return
                }
                val settings = settingsReader.settings()
                if (settings == null) {
                    stop("disabled")
                    return
                }
                if (settings != activeSettings) {
                    ensureSocket(settings)
                    return@synchronized
                }
                connecting = false
                connected = true
                if (unattendedCaptureEnabled) openedAtMs = nowMs()
                log(Log.INFO, "Background transcription socket connected")
                while (pendingFrames.isNotEmpty()) {
                    val pending = pendingFrames.removeFirst()
                    if (!sendFrame(webSocket, pending.bytes, pending.admittedPolicy)) {
                        pendingFrames.addFirst(pending)
                        break
                    }
                }
            }
            dispatchRenewal()
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            synchronized(lock) {
                if (webSocket != socket) return
                val settings = settingsReader.settings()
                if (settings == null || settings.uid != activeSettings?.uid) {
                    stop("disabled")
                    return
                }
                cacheTranscriptMessage(text)
            }
            log(Log.DEBUG, "Background transcription message received (${text.length} chars)")
        }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
            webSocket.close(code, reason)
        }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
            synchronized(lock) {
                if (webSocket != socket) return
                // 1012 (restart) and 1013 ask for a new socket at once; any other early close is a refusal.
                val kept = forgetSocket()
                if (unattendedCaptureEnabled && !kept && code != 1012 && code != 1013) lastFailureAtMs = nowMs()
            }
            log(Log.INFO, "Background transcription socket closed (code=$code)")
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            synchronized(lock) {
                if (webSocket != socket) return
                forgetSocket()
                lastFailureAtMs = nowMs()
                val refused = activeSettings
                if (refused != null && (response?.code == 401 || response?.code == 403)) {
                    requestRenewal(refused, lastFailureAtMs, refused = true)
                }
            }
            dispatchRenewal()
            log(Log.WARN, "Background transcription socket failed: ${t.message}")
        }
    }

    private fun sendOrQueue(frame: ByteArray, admittedPolicy: CaptureAdmissionPolicy) {
        if (!CaptureAdmissionPolicy.load(preferences).permits(admittedPolicy.revision)) return
        var target: WebSocket? = null
        synchronized(lock) {
            target = if (connected) socket else null
            if (target == null) {
                queueFrameLocked(frame, admittedPolicy)
                return
            }
        }
        val webSocket = target ?: return
        if (!sendFrame(webSocket, frame, admittedPolicy)) {
            synchronized(lock) {
                queueFrameLocked(frame, admittedPolicy)
            }
        }
    }

    private fun sendFrame(
        webSocket: WebSocket,
        frame: ByteArray,
        admittedPolicy: CaptureAdmissionPolicy,
    ): Boolean {
        // A stale frame is considered consumed (rather than a failed send) so
        // it is never requeued after mute or a newer policy revision.
        if (!CaptureAdmissionPolicy.load(preferences).permits(admittedPolicy.revision)) return true
        val sent = webSocket.send(frame.toByteString())
        if (sent) {
            val totalSent = synchronized(lock) {
                sentFrames += 1
                sentFrames
            }
            if (totalSent % 100 == 0) {
                log(Log.INFO, "Sent $totalSent background BLE audio frames")
            }
        }
        return sent
    }

    private fun cacheTranscriptMessage(text: String) {
        val trimmed = text.trimStart()
        if (!trimmed.startsWith("[") && !trimmed.startsWith("{")) return

        synchronized(transcriptCacheLock) {
            if (cachedTranscriptMessages.size >= MAX_CACHED_TRANSCRIPT_MESSAGES) {
                cachedTranscriptMessages.removeFirst()
            }
            cachedTranscriptMessages.addLast(text)
        }
    }

    private fun queueFrameLocked(frame: ByteArray, admittedPolicy: CaptureAdmissionPolicy) {
        if (pendingFrames.size >= MAX_PENDING_FRAMES) {
            pendingFrames.removeFirst()
        }
        pendingFrames.addLast(PendingFrame(frame.copyOf(), admittedPolicy))
    }

    private fun buildRequest(url: String, settings: NativeBleStreamSettings): Request {
        val builder = Request.Builder()
            .url(url)
            .header("Authorization", "Bearer ${settings.token}")
            .header("X-Request-Start-Time", (nowMs().toDouble() / 1000.0).toString())
            .header("X-App-Platform", "android")
            .header("X-Device-Id-Hash", settings.deviceIdHash)
            .header("X-App-Version", BuildConfig.VERSION_NAME)
        return addConversationGeolocationHeader(builder, settings.config.geolocation).build()
    }

    private fun buildUrl(settings: NativeBleStreamSettings): String {
        val config = settings.config
        val base = normalizeBaseUrl(config.apiBaseUrl.ifEmpty { DEFAULT_API_BASE_URL })
        val params = mutableListOf(
            "language=${enc(settings.language)}",
            "sample_rate=${config.sampleRate}",
            "codec=${enc(config.codec)}",
            "uid=${enc(settings.uid)}",
            "include_speech_profile=true",
            "stt_service=${enc(settings.sttService)}",
            "conversation_timeout=${settings.timeout}"
        )
        if (config.source.isNotEmpty()) params.add("source=${enc(config.source)}")
        params.add("speaker_auto_assign=enabled")
        if (settings.vadGate) params.add("vad_gate=enabled")
        return "${base}v4/listen?${params.joinToString("&")}"
    }

    private fun normalizeBaseUrl(value: String): String {
        var base = value.trim().ifEmpty { DEFAULT_API_BASE_URL }
        val lowerBase = base.lowercase(Locale.US)
        if (lowerBase.startsWith("wss://") || lowerBase.startsWith("ws://")) {
            base = lowerBase.substringBefore("://") + "://" + base.substringAfter("://")
            return if (base.endsWith("/")) base else "$base/"
        }
        base = when {
            lowerBase.startsWith("https://") -> "wss://" + base.substring("https://".length)
            lowerBase.startsWith("http://") -> "ws://" + base.substring("http://".length)
            else -> "wss://$base"
        }
        return if (base.endsWith("/")) base else "$base/"
    }

    private fun enc(value: String): String = URLEncoder.encode(value, "UTF-8")
}

/** Expiry of a JWT in epoch millis, or null when the token is not a readable JWT. */
internal fun jwtExpiryMs(token: String, owner: String? = null): Long? = try {
    val parts = token.split('.')
    if (parts.size != 3) null else {
        val claims = JSONObject(String(Base64.getUrlDecoder().decode(parts[1]), Charsets.UTF_8))
        if (claims.has("exp") && (owner == null || claims.optString("sub") == owner)) claims.getLong("exp") * 1000 else null
    }
} catch (_: Exception) {
    null
}
