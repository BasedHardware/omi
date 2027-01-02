package com.friend.ios.batch

import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import org.junit.Assert.*
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.json.JSONObject
import java.io.File
import java.util.Base64
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

class OmiBackgroundAudioStreamerTest {
    @get:Rule val temp = TemporaryFolder()

    @Before fun resetCaptureAdmissionLatch() {
        CaptureAdmissionLatch.resetForTest()
    }

    private class Preferences : NativeBlePreferences {
        val values = ConcurrentHashMap<String, Any>(mapOf(
            "nativeBleStreamingEnabled" to true,
            "nativeBleStreamConfig" to """{"deviceId":"device","serviceUuid":"service","characteristicUuid":"audio","deviceType":"omi"}""",
            "uid" to "account-a", "nativeAuthToken" to "token-a",
        ))
        @Volatile var afterBooleanRead: ((String) -> Unit)? = null
        override fun claimJournalHandoff(uid: String, deviceId: String, session: String) =
            values.put("handoff:$uid:${deviceId.lowercase()}", session) != session
        override fun string(key: String, defaultValue: String) = values[key] as? String ?: defaultValue
        override fun boolean(key: String, defaultValue: Boolean): Boolean {
            val result = values[key] as? Boolean ?: defaultValue
            afterBooleanRead?.invoke(key)
            return result
        }
        override fun integer(key: String, defaultValue: Int) = values[key] as? Int ?: defaultValue
        override fun long(key: String, defaultValue: Long) = (values[key] as? Number)?.toLong() ?: defaultValue
    }

    private class Socket(private val request: Request, val listener: WebSocketListener) : WebSocket {
        val frames = mutableListOf<ByteString>()
        var closed = false
        var opened = false
        var accept = true
        override fun request() = request
        override fun queueSize() = 0L
        override fun send(text: String): Boolean = error("not used")
        override fun send(bytes: ByteString): Boolean { if (accept) frames.add(bytes); return accept }
        override fun close(code: Int, reason: String?): Boolean { closed = true; return true }
        override fun cancel() { closed = true }
        fun open() = opened().onOpen(this, Response.Builder().request(request).protocol(Protocol.HTTP_1_1)
            .code(101).message("Switching Protocols").build())
        private fun opened() = listener.also { opened = true }
        fun refuse(code: Int) = listener.onFailure(this, IllegalStateException("refused"),
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(code).message("refused").build())
        fun values() = frames.map { it[0].toInt() }
        fun ids() = frames.map { (it[0].toInt() and 0xff) or ((it[1].toInt() and 0xff) shl 8) }
        fun closeCleanly(code: Int) = listener.onClosed(this, code, "")
    }

    private class Harness(unattendedCaptureEnabled: Boolean = UNATTENDED_CAPTURE_ENABLED) {
        val prefs = Preferences()
        val stateLock = Any()
        var foreground = false
        var time = 10_000L
        val sockets = mutableListOf<Socket>()
        val renewals = mutableListOf<Pair<String, (String?) -> Unit>>()
        val streamer = OmiBackgroundAudioStreamer(prefs,
            { request, listener -> Socket(request, listener).also { sockets.add(it) } },
            { foreground }, { time }, { _, _ -> }, { uid, onResult -> renewals.add(uid to onResult) }, stateLock,
            unattendedCaptureEnabled = unattendedCaptureEnabled)
        fun frame(value: Int = 1) = streamer.handleCharacteristic("device", "service", "audio", byteArrayOf(0, 0, 0, value.toByte()))
        // Like the real renewer: store the token where the streamer reads it, then report it.
        fun renewed(token: String) {
            prefs.values["nativeAuthToken"] = token
            renewals.last().second(token)
        }
    }

    private fun jwt(expiresAtMs: Long) = "header." + Base64.getUrlEncoder().withoutPadding()
        .encodeToString("""{"exp":${expiresAtMs / 1000}}""".toByteArray()) + ".signature"

    @Test fun `unchanged frames reuse parsed config and socket`() {
        val h = Harness()
        val reader = NativeBleStreamSettingsReader(h.prefs)
        assertSame(reader.config(), reader.config())
        h.frame()
        h.sockets.single().open()
        repeat(1000) { h.frame() }
        assertEquals(1, h.sockets.size)
        assertEquals(1001, h.sockets.single().frames.size)
    }

    @Test fun `token refresh uses fresh auth and retains buffered audio`() {
        val h = Harness()
        h.frame(1)
        val original = h.sockets.single()
        h.prefs.values["nativeAuthToken"] = "token-b"
        h.frame(2)
        val refreshed = h.sockets.last()
        assertTrue(original.closed)
        assertEquals("Bearer token-b", refreshed.request().header("Authorization"))
        original.open()
        assertTrue(original.frames.isEmpty())
        refreshed.open()
        assertEquals(listOf(1, 2), refreshed.values())
    }

    @Test fun `account switch clears audio and cached or late transcripts`() {
        OmiBackgroundAudioStreamer.drainCachedTranscriptMessages()
        val h = Harness()
        h.frame(1)
        val original = h.sockets.single()
        original.listener.onMessage(original, "{\"text\":\"old\"}")
        h.prefs.values["uid"] = "account-b"
        h.prefs.values["nativeAuthToken"] = "token-b"
        h.frame(2)
        original.open()
        original.listener.onMessage(original, "{\"text\":\"late\"}")
        h.sockets.last().open()
        assertTrue(original.frames.isEmpty())
        assertEquals(listOf(2), h.sockets.last().values())
        assertTrue(OmiBackgroundAudioStreamer.drainCachedTranscriptMessages().isEmpty())
    }

    @Test fun `custom stt changes fail closed and recovery drops revoked frames`() {
        val h = Harness()
        h.frame(1)
        val original = h.sockets.single()
        h.prefs.values["customSttConfig"] = """{"provider":"deepgram","send_raw_audio_to_omi":false}"""
        h.frame(2)
        assertTrue(original.closed)
        h.prefs.values["customSttConfig"] = "malformed"
        h.frame(3)
        assertEquals(1, h.sockets.size)
        h.prefs.values.remove("customSttConfig")
        h.frame(4)
        h.sockets.last().open()
        assertEquals(listOf(4), h.sockets.last().values())
    }

    @Test fun `missing credentials stop forwarding and legacy auth still works`() {
        for (key in listOf("uid", "nativeAuthToken")) {
            val h = Harness()
            h.frame()
            h.prefs.values.remove(key)
            h.frame()
            assertTrue(h.sockets.single().closed)
            h.prefs.values[key] = "replacement"
            h.frame()
            assertEquals(2, h.sockets.size)
        }
        val h = Harness()
        h.prefs.values.remove("nativeAuthToken")
        h.prefs.values["authToken"] = "legacy-token"
        h.frame()
        assertEquals("Bearer legacy-token", h.sockets.single().request().header("Authorization"))
    }

    @Test fun `native streaming never declares local preview`() {
        // This path has no batch journal: a declared, admitted session would
        // receive its pendant audio anyway and silently open the deferred
        // cloud stream. Without the flag it stays an ordinary cloud session.
        val h = Harness()
        h.frame()
        assertNull(h.sockets.single().request().url.queryParameter("local_preview"))
    }

    @Test fun `journal kill switch defaults off and keeps the existing live socket path`() {
        val prefs = Preferences()
        var uploads = 0
        val sockets = mutableListOf<Socket>()
        val streamer = OmiBackgroundAudioStreamer(
            prefs,
            { request, listener -> Socket(request, listener).also { sockets.add(it) } },
            { false }, { 10_000L }, { _, _ -> }, { _, _ -> }, Any(), { _, _ -> uploads++ },
        )
        streamer.handleCharacteristic("device", "service", "audio", byteArrayOf(0, 0, 0, 9))
        assertEquals(1, sockets.size)
        assertTrue(sockets.single().request().url.encodedPath.endsWith("/v4/listen"))
        assertEquals(0, uploads)
    }

    @Test fun `foreground gate and settings changes apply before next send`() {
        val h = Harness()
        h.frame()
        h.foreground = true
        h.prefs.values["nativeBleForegroundReady"] = true
        h.frame()
        assertTrue(h.sockets.single().closed)
        h.foreground = false
        h.prefs.values.putAll(mapOf("hasSetPrimaryLanguage" to true, "userPrimaryLanguage" to "fr",
            "vadGateEnabled" to true, "conversationSilenceDuration" to 45,
            "transcriptionModel3" to "deepgram", "deviceIdHash" to "hash-b"))
        h.frame()
        val request = h.sockets.last().request()
        assertEquals("fr", request.url.queryParameter("language"))
        assertEquals("enabled", request.url.queryParameter("vad_gate"))
        assertEquals("45", request.url.queryParameter("conversation_timeout"))
        assertEquals("deepgram", request.url.queryParameter("stt_service"))
        assertEquals("hash-b", request.header("X-Device-Id-Hash"))
        h.prefs.values["nativeBleStreamConfig"] = "broken"
        h.frame()
        assertTrue(h.sockets.last().closed)
    }

    @Test fun `failure backoff and failed drain retain unsent audio`() {
        val h = Harness()
        h.frame(1)
        val original = h.sockets.single()
        original.listener.onFailure(original, IllegalStateException("offline"), null)
        h.time += 1000
        h.frame(2)
        assertEquals(1, h.sockets.size)
        h.time += 2000
        h.frame(3)
        val retry = h.sockets.last()
        retry.accept = false
        retry.open()
        assertTrue(retry.frames.isEmpty())
        retry.listener.onFailure(retry, IllegalStateException("offline again"), null)
        h.time += 3000
        h.frame(4)
        h.sockets.last().open()
        assertEquals(listOf(1, 2, 3, 4), h.sockets.last().values())
    }
    @Test fun `geolocation metadata refresh preserves buffered frames`() {
        val h = Harness()
        h.frame(1)
        val raw = h.prefs.values["nativeBleStreamConfig"] as String
        h.prefs.values["nativeBleStreamConfig"] = raw.dropLast(1) + ",\"geolocation\":{\"latitude\":1,\"longitude\":2}}"
        h.frame(2)
        assertEquals(2, h.sockets.size)
        h.sockets.last().open()
        assertEquals(listOf(1, 2), h.sockets.last().values())
    }

    @Test fun `by default adding the config writer to old settings preserves queued audio`() {
        val h = Harness()
        h.frame(7)
        val old = h.prefs.values["nativeBleStreamConfig"] as String
        h.prefs.values["nativeBleStreamConfig"] = old.dropLast(1) + ",\"uid\":\"account-a\"}"
        h.frame(8)
        h.sockets.single().open()
        assertEquals(listOf(7, 8), h.sockets.single().values())
    }

    @Test fun `by default an outage never requests release and a clean close retries immediately`() {
        val h = Harness()
        assertEquals(0, h.speak(65))
        h.sockets.single().open()
        h.sockets.single().closeCleanly(1011)
        h.frame(7)
        assertEquals(2, h.sockets.size)
        h.sockets.last().open()
        assertEquals(listOf(7), h.sockets.last().values())
    }

    @Test fun `by default a failure still waits for the original backoff if the clock moves back`() {
        val h = Harness()
        h.frame()
        h.sockets.single().refuse(500)
        h.time -= 1_000
        h.frame()
        assertEquals(1, h.sockets.size)
        h.time += 4_000
        h.frame()
        assertEquals(2, h.sockets.size)
    }

    @Test fun `a pendant that returns after the engine died is heard and handed back`() {
        val h = Harness(unattendedCaptureEnabled = true)
        // What a link drop leaves behind when the engine dies before the pendant is back.
        h.prefs.values["nativeBleStreamingEnabled"] = false
        h.prefs.values["backgroundModeEnabled"] = true
        h.prefs.values["nativeBleStreamConfig"] = """{"uid":"account-a","deviceId":"device","serviceUuid":"service","characteristicUuid":"audio","deviceType":"omi"}"""
        assertNull(h.streamer.configuredAudioTargetFor("device"))

        UnattendedCapture(h.prefs, { h.foreground }, { null }, enabled = true) { h.prefs.values["nativeBleStreamingEnabled"] = it }
            .reconcile(deliverable = true)
        assertEquals("service" to "audio", h.streamer.configuredAudioTargetFor("device"))
        h.frame(7)
        h.sockets.single().open()
        assertEquals(listOf(7), h.sockets.single().values())

        h.foreground = true
        h.frame(8)
        assertEquals("Native keeps the audio until Dart is ready", listOf(7, 8), h.sockets.single().values())
        h.prefs.values["nativeBleForegroundReady"] = true
        h.frame(9)
        assertTrue(h.sockets.single().closed)
        assertEquals(listOf(7, 8), h.sockets.single().values())
    }

    /** Speech: a frame every 100 ms. Returns how often the audio was reported as undeliverable. */
    private fun Harness.speak(seconds: Int, afterFrame: () -> Unit = {}): Int {
        var reports = 0
        repeat(seconds * 10) {
            time += 100
            frame()
            afterFrame()
            if (streamer.undeliverable()) reports++
        }
        return reports
    }

    @Test fun `audio that no socket takes is reported after every 30 seconds of it`() {
        val h = Harness(unattendedCaptureEnabled = true)
        assertFalse("Nothing waits yet", h.streamer.undeliverable())
        assertEquals(0, h.speak(28))
        assertEquals(1, h.speak(3))
        assertEquals(1, h.speak(30))
        h.sockets.single().open()
        assertEquals("An open socket takes the audio", 0, h.speak(60))
    }

    @Test fun `short sentences in a quiet room add up`() {
        // Firmware 3.0.23 and newer sends nothing while the room is quiet.
        val h = Harness(unattendedCaptureEnabled = true)
        val reports = (1..6).sumOf { h.speak(15).also { _ -> h.time += 30_000 } }
        assertTrue("90 seconds of speech, got $reports reports", reports in 2..3)
    }

    @Test fun `a server that closes each socket again takes nothing`() {
        for (closesAfterMs in listOf(0L, 12_000L, 40_000L)) {
            val h = Harness(unattendedCaptureEnabled = true)
            var openedAt = 0L
            val reports = h.speak(90) {
                val socket = h.sockets.last()
                if (socket.closed) return@speak
                if (!socket.opened) { socket.open(); openedAt = h.time }
                if (h.time - openedAt >= closesAfterMs) { socket.closeCleanly(1011); socket.closed = true }
            }
            assertTrue("closed after $closesAfterMs ms: $reports reports", reports in 1..3)
            if (closesAfterMs == 0L) assertTrue("Refusals keep the 3 second backoff", h.sockets.size in 25..32)
        }
    }

    @Test fun `a socket that stayed open starts the count again and is replaced at once`() {
        val h = Harness(unattendedCaptureEnabled = true)
        h.speak(25)
        h.sockets.single().open()
        h.speak(46)
        // A frame between the server's close and its confirmation finds no taker.
        h.sockets.single().accept = false
        h.frame()
        h.sockets.single().closeCleanly(1000)
        h.frame()
        assertEquals("No backoff after a socket that had stayed open", 2, h.sockets.size)
        assertEquals(0, h.speak(25))
        h.streamer.stop("disabled")
        assertEquals("A new start counts from its own first frame", 0, h.speak(25))
    }

    @Test fun `quiet time after a socket opened counts as open time`() {
        val h = Harness(unattendedCaptureEnabled = true)
        h.speak(25)
        h.sockets.single().open()
        h.time += 600_000
        h.sockets.single().closeCleanly(1000)
        assertEquals(0, h.speak(25))
    }

    @Test fun `a clock set back neither stops the report nor makes an old socket look new`() {
        val refused = Harness(unattendedCaptureEnabled = true).apply { time = 10_000_000 }
        refused.speak(10)
        refused.time -= 3_600_000
        assertEquals(1, refused.speak(25))
        refused.sockets.single().refuse(500)
        refused.time -= 3_600_000
        refused.frame()
        assertEquals("The next socket does not wait for the clock", 2, refused.sockets.size)

        val healthy = Harness(unattendedCaptureEnabled = true).apply { time = 10_000_000 }
        healthy.speak(1)
        healthy.sockets.single().open()
        healthy.speak(46)
        healthy.time -= 3_600_000
        healthy.speak(40)
        healthy.sockets.single().closeCleanly(1000)
        healthy.frame()
        assertFalse(healthy.streamer.undeliverable())
    }

    @Test fun `policy revoked before onOpen cannot drain queued audio`() {
        val h = Harness()
        h.frame()
        h.prefs.values["nativeBleStreamingEnabled"] = false
        h.sockets.single().open()
        assertTrue(h.sockets.single().closed)
        assertTrue(h.sockets.single().frames.isEmpty())
    }

    @Test fun `capture mute drops queued live audio and explicit unmute admits new audio`() {
        val h = Harness()
        h.frame(1)
        h.prefs.values["capturePolicy"] = "{\"version\":1,\"revision\":1,\"muted\":true}"
        h.frame(2)
        h.sockets.single().open()
        assertTrue(h.sockets.single().frames.isEmpty())

        h.prefs.values["capturePolicy"] = "{\"version\":1,\"revision\":2,\"muted\":false}"
        h.frame(3)
        assertEquals(listOf(3), h.sockets.single().values())
    }

    @Test fun `invalid capture policy fails closed until a valid revision is written`() {
        val h = Harness()
        h.prefs.values["capturePolicy"] = "{\"version\":1,\"revision\":1,\"muted\":1}"
        h.frame(1)
        assertTrue(h.sockets.isEmpty())

        h.prefs.values["capturePolicy"] = "{\"version\":1,\"revision\":2,\"muted\":false}"
        h.frame(2)
        h.sockets.single().open()
        assertEquals(listOf(2), h.sockets.single().values())
    }

    @Test fun `new capture revision retires already queued live audio`() {
        val h = Harness()
        h.prefs.values["capturePolicy"] = "{\"version\":1,\"revision\":1,\"muted\":false}"
        h.frame(1)
        h.prefs.values["capturePolicy"] = "{\"version\":1,\"revision\":2,\"muted\":false}"
        h.sockets.single().open()
        assertTrue(h.sockets.single().frames.isEmpty())

        h.frame(2)
        assertEquals(listOf(2), h.sockets.single().values())
    }

    @Test fun `auth refreshed before onOpen reconnects and preserves queue`() {
        val h = Harness()
        h.frame(1)
        h.prefs.values["nativeAuthToken"] = "token-b"
        h.sockets.single().open()
        assertEquals(2, h.sockets.size)
        h.sockets.last().open()
        assertEquals(listOf(1), h.sockets.last().values())
    }

    @Test fun `disabling streaming preserves already received same account transcripts`() {
        OmiBackgroundAudioStreamer.drainCachedTranscriptMessages()
        val h = Harness()
        h.frame()
        val socket = h.sockets.single()
        socket.listener.onMessage(socket, "{\"text\":\"captured\"}")
        h.prefs.values["nativeBleStreamingEnabled"] = false
        h.frame()
        assertEquals(listOf("{\"text\":\"captured\"}"), OmiBackgroundAudioStreamer.drainCachedTranscriptMessages())
    }

    @Test fun `inactive gates never wait for streamer state lock`() {
        for (foreground in listOf(false, true)) {
            val h = Harness()
            h.foreground = foreground
            h.prefs.values["nativeBleForegroundReady"] = foreground
            h.prefs.values["nativeBleStreamingEnabled"] = foreground
            h.streamer.stop("prime")
            val executor = Executors.newSingleThreadExecutor()
            try {
                synchronized(h.stateLock) {
                    executor.submit { repeat(1000) { h.frame() } }.get(5, TimeUnit.SECONDS)
                }
                assertTrue(h.sockets.isEmpty())
            } finally { executor.shutdownNow() }
        }
    }

    @Test fun `activation rechecks gates after waiting for state lock`() {
        val h = Harness()
        val read = CountDownLatch(1)
        h.prefs.afterBooleanRead = { key ->
            if (key == "nativeBleStreamingEnabled") {
                h.prefs.afterBooleanRead = null
                read.countDown()
            }
        }
        val executor = Executors.newSingleThreadExecutor()
        try {
            val future = synchronized(h.stateLock) {
                val pending = executor.submit { h.frame() }
                assertTrue(read.await(5, TimeUnit.SECONDS))
                h.prefs.values["nativeBleStreamingEnabled"] = false
                h.frame() // inactive and no state yet, so this need not wait for pending activation
                pending
            }
            future.get(5, TimeUnit.SECONDS)
            assertTrue(h.sockets.isEmpty())
        } finally { executor.shutdownNow() }
    }

    @Test fun `stale inactive gate does not stop newly enabled session`() {
        val h = Harness()
        h.prefs.values["nativeBleStreamingEnabled"] = false
        h.prefs.afterBooleanRead = { key ->
            if (key == "nativeBleStreamingEnabled") {
                h.prefs.afterBooleanRead = null
                h.prefs.values["nativeBleStreamingEnabled"] = true
                h.frame(2)
            }
        }
        h.frame(1)
        assertFalse(h.sockets.single().closed)
        h.sockets.single().open()
        assertEquals(listOf(2), h.sockets.single().values())
    }

    @Test fun `inactive gate clears queued native frames during reconnect backoff`() {
        val h = Harness()
        h.frame(1)
        h.sockets.single().listener.onFailure(h.sockets.single(), IllegalStateException("offline"), null)
        h.time += 1000
        h.frame(2)
        h.prefs.values["nativeBleStreamingEnabled"] = false
        h.frame(3)
        h.prefs.values["nativeBleStreamingEnabled"] = true
        h.time += 3000
        h.frame(4)
        h.sockets.last().open()
        assertEquals(listOf(4), h.sockets.last().values())
    }

    @Test fun `every stop reason clears cached transcripts after account change`() {
        for (reason in listOf("service_destroyed", "foreground_ready", "disabled")) {
            OmiBackgroundAudioStreamer.drainCachedTranscriptMessages()
            val h = Harness()
            h.frame()
            val socket = h.sockets.single()
            socket.listener.onMessage(socket, "{\"text\":\"old\"}")
            h.prefs.values["uid"] = "account-b"
            h.streamer.stop(reason)
            assertTrue(OmiBackgroundAudioStreamer.drainCachedTranscriptMessages().isEmpty())
        }
    }

    @Test fun `inactive gate clears previous account transcripts without native state`() {
        OmiBackgroundAudioStreamer.drainCachedTranscriptMessages()
        val h = Harness()
        h.frame()
        val socket = h.sockets.single()
        socket.listener.onMessage(socket, "{\"text\":\"old\"}")
        h.streamer.stop("service_destroyed") // still same UID: retain legitimate transcript
        h.prefs.values["uid"] = "account-b"
        h.prefs.values["nativeBleStreamingEnabled"] = false
        val executor = Executors.newSingleThreadExecutor()
        try {
            synchronized(h.stateLock) { executor.submit { h.frame() }.get(5, TimeUnit.SECONDS) }
            assertTrue(OmiBackgroundAudioStreamer.drainCachedTranscriptMessages().isEmpty())
        } finally { executor.shutdownNow() }
    }

    @Test fun `refused handshake renews the token and reconnects without backoff`() {
        for (code in listOf(401, 403)) {
            val h = Harness()
            h.frame(1)
            h.sockets.single().refuse(code)
            assertEquals(listOf("account-a"), h.renewals.map { it.first })
            h.frame(2)
            assertEquals(1, h.sockets.size)
            h.renewed("token-b")
            h.frame(3)
            assertEquals(2, h.sockets.size)
            assertEquals("Bearer token-b", h.sockets.last().request().header("Authorization"))
            h.sockets.last().open()
            assertEquals(listOf(1, 2, 3), h.sockets.last().values())
            assertEquals(1, h.renewals.size)
        }
    }

    @Test fun `failures other than refused auth keep the backoff without renewing`() {
        val h = Harness()
        h.frame(1)
        h.sockets.single().listener.onFailure(h.sockets.single(), IllegalStateException("offline"), null)
        h.time += 3000
        h.frame(2)
        h.sockets.last().refuse(500)
        h.time += 1000
        h.frame(3)
        assertEquals(2, h.sockets.size)
        assertTrue(h.renewals.isEmpty())
    }

    @Test fun `failed renewal keeps the backoff and is not repeated within 30 seconds`() {
        val h = Harness()
        h.frame(1)
        h.sockets.single().refuse(403)
        h.renewals.single().second(null)
        h.time += 1000
        h.frame(2)
        assertEquals(1, h.sockets.size)
        h.time += 2000
        h.frame(3)
        assertEquals("Bearer token-a", h.sockets.last().request().header("Authorization"))
        h.sockets.last().refuse(403)
        h.time += 26_999
        h.frame(4)
        h.sockets.last().refuse(403)
        assertEquals(3, h.sockets.size)
        assertEquals(1, h.renewals.size)
        h.time += 3000
        h.frame(5)
        h.sockets.last().refuse(403)
        assertEquals(2, h.renewals.size)
    }

    @Test fun `expiring token is renewed before the first socket and queued audio follows in order`() {
        for (remainingMs in listOf(-60_000L, 4 * 60_000L)) {
            val h = Harness()
            h.prefs.values["nativeAuthToken"] = jwt(h.time + remainingMs)
            h.frame(1)
            h.frame(2)
            assertTrue(h.sockets.isEmpty())
            assertEquals(listOf("account-a"), h.renewals.map { it.first })
            val fresh = jwt(h.time + 3_600_000)
            h.renewed(fresh)
            h.frame(3)
            assertEquals("Bearer $fresh", h.sockets.single().request().header("Authorization"))
            h.sockets.single().open()
            assertEquals(listOf(1, 2, 3), h.sockets.single().values())
            assertEquals(1, h.renewals.size)
        }
    }

    @Test fun `opaque and fresh tokens open at once without renewal`() {
        assertNull(jwtExpiryMs("token-a"))
        assertNull(jwtExpiryMs("a.b.c"))
        assertEquals(1_700_000_000_000L, jwtExpiryMs(jwt(1_700_000_000_000L)))
        for (token in listOf("token-a", "a.b.c", jwt(10_000L + 6 * 60_000L))) {
            val h = Harness()
            h.prefs.values["nativeAuthToken"] = token
            h.frame()
            assertEquals("Bearer $token", h.sockets.single().request().header("Authorization"))
            assertTrue(h.renewals.isEmpty())
        }
    }

    @Test fun `renewal result after stop account change or foreground handoff is ignored`() {
        val invalidations = listOf<Pair<String, (Harness) -> Unit>>(
            "token-a" to { h: Harness -> h.streamer.stop("service_destroyed") },
            "token-b" to { h: Harness -> h.prefs.values.putAll(mapOf("uid" to "account-b", "nativeAuthToken" to "token-b")) },
            "token-a" to { h: Harness ->
                h.foreground = true
                h.prefs.values["nativeBleForegroundReady"] = true
                h.frame()
                h.foreground = false
            },
        )
        for ((expectedToken, invalidate) in invalidations) {
            val h = Harness()
            h.frame(1)
            h.sockets.single().refuse(403)
            invalidate(h)
            h.renewals.single().second("token-late")
            h.time += 1000
            h.frame(2)
            // An accepted result would have lifted the backoff and reopened at once.
            assertEquals(1, h.sockets.size)
            h.time += 2000
            h.frame(3)
            assertEquals(2, h.sockets.size)
            assertEquals("Bearer $expectedToken", h.sockets.last().request().header("Authorization"))
        }
    }

    @Test fun `renewal that never returns stops blocking after 15 seconds`() {
        val h = Harness()
        val stale = jwt(h.time - 60_000)
        h.prefs.values["nativeAuthToken"] = stale
        h.frame(1)
        h.time += 14_999
        h.frame(2)
        assertTrue(h.sockets.isEmpty())
        h.time += 1
        h.frame(3)
        assertEquals("Bearer $stale", h.sockets.single().request().header("Authorization"))
        h.renewals.single().second("token-late")
        h.sockets.single().open()
        assertEquals(listOf(1, 2, 3), h.sockets.single().values())
        assertEquals(1, h.renewals.size)
    }

    @Test fun `slow early renewal of a still valid token holds the socket for 2 seconds only`() {
        val h = Harness()
        val valid = jwt(h.time + 4 * 60_000)
        h.prefs.values["nativeAuthToken"] = valid
        h.frame(1)
        h.time += 1_999
        h.frame(2)
        assertTrue(h.sockets.isEmpty())
        h.time += 1
        h.frame(3)
        assertEquals("Bearer $valid", h.sockets.single().request().header("Authorization"))
        h.sockets.single().open()
        assertEquals(listOf(1, 2, 3), h.sockets.single().values())
        assertEquals(1, h.renewals.size)
    }

    @Test fun `handshake refused after a slow early renewal renews once more and holds the socket`() {
        val h = Harness()
        h.prefs.values["nativeAuthToken"] = jwt(h.time + 4 * 60_000)
        h.frame(1)
        h.time += 2_000
        h.frame(2)
        h.sockets.single().refuse(401)
        assertEquals(2, h.renewals.size)
        // Held behind the refusal's renewal, not reopened with the rejected token.
        h.time += 14_999
        h.frame(3)
        assertEquals(1, h.sockets.size)
        h.renewed("token-b")
        h.frame(4)
        assertEquals("Bearer token-b", h.sockets.last().request().header("Authorization"))
        h.sockets.last().open()
        assertEquals(listOf(1, 2, 3, 4), h.sockets.last().values())
        // A second refusal inside the interval does not renew again.
        h.sockets.last().refuse(401)
        assertEquals(2, h.renewals.size)
    }

    @Test fun `refused token that still looks valid waits the full renewal timeout`() {
        val h = Harness()
        h.prefs.values["nativeAuthToken"] = jwt(h.time + 6 * 60_000)
        h.frame(1)
        h.sockets.single().refuse(403)
        assertEquals(1, h.renewals.size)
        h.time += 14_999
        h.frame(2)
        assertEquals(1, h.sockets.size)
        h.time += 1
        h.frame(3)
        assertEquals(2, h.sockets.size)
    }

    @Test fun `streamer restarted after stop renews an expired token at once`() {
        val h = Harness()
        h.prefs.values["nativeAuthToken"] = jwt(h.time - 60_000)
        h.frame(1)
        assertEquals(1, h.renewals.size)
        h.streamer.stop("service_destroyed")
        h.time += 1_000
        h.frame(2)
        assertEquals(2, h.renewals.size)
        assertTrue(h.sockets.isEmpty())
    }

    // SCA-9445 review F4: this stream is the only copy of the audio it carries, so a 1013 close must not add a
    // reconnect delay. A cooldown queued past the 200 frame bound at 100 frames/s, and handback cleared it.
    private fun Harness.idFrame(id: Int) =
        streamer.handleCharacteristic("device", "service", "audio", byteArrayOf(0, 0, 0, id.toByte(), (id shr 8).toByte()))

    @Test fun `a 1013 close reconnects on the next frame and numbered frames survive a delayed open`() {
        val h = Harness()
        h.idFrame(0)
        h.sockets.single().open()
        h.sockets.single().closeCleanly(1013)
        // 100 frames/s; the new socket takes 1.5 s to open.
        for (id in 1..150) {
            h.idFrame(id)
            assertEquals("reconnect starts on the first frame after the close", 2, h.sockets.size)
            h.time += 10
        }
        h.sockets.last().open()
        assertEquals((1..150).toList(), h.sockets.last().ids())
        assertEquals(listOf(0), h.sockets.first().ids())
    }

    @Test fun `unlock after a 1013 reconnect drops no numbered frame`() {
        val h = Harness()
        h.idFrame(0)
        h.sockets.single().open()
        h.sockets.single().closeCleanly(1013)
        for (id in 1..100) {
            h.idFrame(id)
            if (id == 10) h.sockets.last().open()
            h.time += 10
        }
        // Unlock: Flutter takes the stream back on the next frame.
        h.foreground = true
        h.prefs.values["nativeBleForegroundReady"] = true
        h.idFrame(101)
        assertEquals(2, h.sockets.size)
        assertTrue(h.sockets.last().closed)
        assertEquals((1..100).toList(), h.sockets.last().ids())
    }

    private fun enableBatchJournal(
        prefs: Preferences,
        directory: File,
        grantExpiresAtMs: Long,
        codec: String = "opus",
    ) {
        prefs.values["nativeBleStreamConfig"] =
            """{"deviceId":"device","serviceUuid":"service","characteristicUuid":"audio","deviceType":"omi","codec":"$codec","recordingSessionId":"session-1"}"""
        prefs.values["androidBgBatchJournalEnabled"] = true
        prefs.values["batchAudioDir"] = directory.absolutePath
        prefs.values["autoSyncOfflineRecordings"] = true
        prefs.values["nativeBackgroundPrivateCloudSyncEnabled"] = true
        prefs.values["nativeBackgroundPrivateCloudSyncUid"] = "account-a"
        prefs.values["nativeLocalPreviewGrantUid"] = "account-a"
        prefs.values["nativeLocalPreviewGrantExpiresAtMs"] = grantExpiresAtMs
    }

    @Test fun `admitted batch journal suppresses live socket and closes idle live socket on transition`() {
        val directory = temp.newFolder()
        val prefs = Preferences()
        var now = 1_766_850_000_000L
        val sockets = mutableListOf<Socket>()
        val dispatched = mutableListOf<File>()
        val streamer = OmiBackgroundAudioStreamer(
            prefs,
            { request, listener -> Socket(request, listener).also { sockets.add(it) } },
            { false },
            { now },
            { _, _ -> },
            { _, _ -> },
            Any(),
            { file, _ -> dispatched.add(file) },
            { 1024L * 1024 * 1024 },
        )

        // Start with flag OFF: live socket opens and receives frame 1.
        streamer.handleCharacteristic("device", "service", "audio", byteArrayOf(0, 0, 0, 1))
        assertEquals(1, sockets.size)
        sockets.single().open()
        assertEquals(listOf(1), sockets.single().values())

        // Enable batch journaling mid-session with realistic 64-bit epoch-ms grant expiry.
        enableBatchJournal(prefs, directory, now + 300_000L, codec = "opus")
        streamer.handleCharacteristic("device", "service", "audio", byteArrayOf(0, 0, 0, 2))
        streamer.handleCharacteristic("device", "service", "audio", byteArrayOf(0, 0, 0, 3))

        assertTrue("Previous live socket must be closed when batch journaling takes over", sockets.single().closed)
        assertEquals("No new live socket may open while batch journaling admits frames", 1, sockets.size)
        assertEquals("Journaled frames must not be sent live", listOf(1), sockets.single().values())

        streamer.seal("test_end")
        assertEquals(1, dispatched.size)
        val metadata = JSONObject(File(dispatched.single().path + ".batch-journal").readText())
        assertEquals(2, metadata.getInt("total_frames"))
        assertEquals(160, metadata.getInt("frame_size"))
    }

    @Test fun `batch journal never opens a live socket from cold start`() {
        val directory = temp.newFolder()
        val prefs = Preferences()
        val now = 1_766_850_000_000L
        enableBatchJournal(prefs, directory, now + 300_000L, codec = "opus_fs320")
        val sockets = mutableListOf<Socket>()
        val dispatched = mutableListOf<File>()
        val streamer = OmiBackgroundAudioStreamer(
            prefs,
            { request, listener -> Socket(request, listener).also { sockets.add(it) } },
            { false },
            { now },
            { _, _ -> },
            { _, _ -> },
            Any(),
            { file, _ -> dispatched.add(file) },
            { 1024L * 1024 * 1024 },
        )

        streamer.handleCharacteristic("device", "service", "audio", byteArrayOf(0, 0, 0, 11))
        streamer.handleCharacteristic("device", "service", "audio", byteArrayOf(0, 0, 0, 12))
        assertTrue("No live socket should open when batch journaling admits frames", sockets.isEmpty())
        streamer.seal("done")
        assertEquals(1, dispatched.size)
    }

    @Test fun `expired 64-bit grant or disk full falls back cleanly to live socket without frame loss`() {
        val directory = temp.newFolder()
        val prefs = Preferences()
        val now = 1_766_850_000_000L
        var freeBytes = 1024L * 1024 * 1024
        enableBatchJournal(prefs, directory, now - 1L, codec = "opus")
        val sockets = mutableListOf<Socket>()
        val streamer = OmiBackgroundAudioStreamer(
            prefs,
            { request, listener -> Socket(request, listener).also { sockets.add(it) } },
            { false },
            { now },
            { _, _ -> },
            { _, _ -> },
            Any(),
            { _, _ -> },
            { freeBytes },
        )

        // Expired grant: falls back to live socket immediately.
        streamer.handleCharacteristic("device", "service", "audio", byteArrayOf(0, 0, 0, 5))
        assertEquals(1, sockets.size)
        sockets.single().open()
        assertEquals(listOf(5), sockets.single().values())

        // Valid grant + low disk: journal append fails, frame 6 still routes live without loss.
        prefs.values["nativeLocalPreviewGrantExpiresAtMs"] = now + 300_000L
        freeBytes = AndroidBackgroundBatchJournal.MIN_FREE_BYTES - 1L
        streamer.handleCharacteristic("device", "service", "audio", byteArrayOf(0, 0, 0, 6))
        assertEquals(listOf(5, 6), sockets.single().values())
    }

    @Test fun `60 second duration rotation journals boundary frame into segment two without sending live`() {
        val directory = temp.newFolder()
        val prefs = Preferences()
        var now = 1_766_850_000_000L
        enableBatchJournal(prefs, directory, now + 600_000L, codec = "opus")
        val sockets = mutableListOf<Socket>()
        val dispatched = mutableListOf<File>()
        val streamer = OmiBackgroundAudioStreamer(
            prefs,
            { request, listener -> Socket(request, listener).also { sockets.add(it) } },
            { false },
            { now },
            { _, _ -> },
            { _, _ -> },
            Any(),
            { file, _ -> dispatched.add(file) },
            { 1024L * 1024 * 1024 },
        )

        streamer.handleCharacteristic("device", "service", "audio", byteArrayOf(0, 0, 0, 21))
        now += 60_000L
        // Boundary frame triggers 60s rotation: segment #1 seals & dispatches, frame 22 goes into segment #2.
        streamer.handleCharacteristic("device", "service", "audio", byteArrayOf(0, 0, 0, 22))

        assertTrue("Boundary frame must not open or send to a live socket", sockets.isEmpty())
        assertEquals("Segment #1 must be dispatched immediately on rotation", 1, dispatched.size)
        val seg1Meta = JSONObject(File(dispatched[0].path + ".batch-journal").readText())
        assertEquals(1, seg1Meta.getInt("total_frames"))

        streamer.seal("end")
        assertEquals("Segment #2 must hold the boundary frame", 2, dispatched.size)
        assertNotEquals(dispatched[0].name, dispatched[1].name)
        val seg2Meta = JSONObject(File(dispatched[1].path + ".batch-journal").readText())
        assertEquals(1, seg2Meta.getInt("total_frames"))
        assertEquals("session-1", seg1Meta.getString("recording_session_id"))
        assertEquals("/v2/sync-local-files?recording_session_id=session-1",
            AndroidBackgroundBatchUploadWorker.uploadPath(seg1Meta))
        assertNull(AndroidBackgroundBatchUploadWorker.uploadPath(JSONObject()))
        assertEquals(listOf(null, "/v2/sync-local-files"),
            listOf(seg2Meta.opt("recording_session_id"), AndroidBackgroundBatchUploadWorker.uploadPath(seg2Meta)))
        val seg2Bytes = dispatched[1].readBytes()
        assertEquals(22.toByte(), seg2Bytes[4])

        fun nextPath(): String? {
            streamer.handleCharacteristic("device", "service", "audio", byteArrayOf(0, 0, 0, 23))
            streamer.seal("ble_disconnected")
            return AndroidBackgroundBatchUploadWorker.uploadPath(JSONObject(File(dispatched.last().path + ".batch-journal").readText()))
        }
        assertEquals("/v2/sync-local-files", nextPath())
        assertEquals("/v2/sync-local-files", nextPath())
        prefs.values["nativeBleStreamConfig"] = prefs.string("nativeBleStreamConfig").replace("session-1", "session-2")
        assertEquals("/v2/sync-local-files?recording_session_id=session-2", nextPath())
        assertEquals("/v2/sync-local-files", nextPath())
        assertTrue(sockets.isEmpty())
    }
}
