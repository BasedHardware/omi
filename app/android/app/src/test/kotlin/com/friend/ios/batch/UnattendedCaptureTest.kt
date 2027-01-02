package com.friend.ios.batch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class UnattendedCaptureTest {
    @Before fun resetCaptureAdmissionLatch() = CaptureAdmissionLatch.resetForTest()

    private class Phone(vararg changes: Pair<String, Any>) : NativeBlePreferences {
        val values = mutableMapOf<String, Any>(
            "backgroundModeEnabled" to true, "uid" to "account-a", "nativeBleStreamConfig" to config(),
            *changes,
        )
        var engine = false
        var firmware: String? = "3.0.23"
        val capture = UnattendedCapture(this, { engine }, { firmware }, enabled = true) { values[SWITCH] = it }
        val streaming get() = boolean(SWITCH)
        override fun contains(key: String) = key in values
        override fun string(key: String, defaultValue: String) = values[key] as? String ?: defaultValue
        override fun boolean(key: String, defaultValue: Boolean) = values[key] as? Boolean ?: defaultValue
        override fun integer(key: String, defaultValue: Int) = values[key] as? Int ?: defaultValue
        override fun long(key: String, defaultValue: Long) = (values[key] as? Number)?.toLong() ?: defaultValue
    }

    private companion object {
        const val SWITCH = "nativeBleStreamingEnabled"
        fun config(uid: String = "account-a", type: String = "omi") =
            """{"uid":"$uid","deviceId":"device","serviceUuid":"service","characteristicUuid":"audio","deviceType":"$type"}"""
        fun policy(muted: Boolean) = """{"version":1,"revision":1,"muted":$muted}"""
    }

    @Test fun `by default only Dart changes the switch even after engine death and an outage`() {
        for (initial in listOf(false, true)) {
            val phone = Phone(SWITCH to initial)
            val capture = UnattendedCapture(phone, { false }, { "3.0.24" }) { error("unexpected switch write") }
            assertNull(capture.reconcile(deliverable = true, engineEnded = true))
            assertNull(capture.reconcile(deliverable = false))
            assertNull(capture.reconcile(deliverable = true))
            assertEquals(initial, phone.streaming)
        }
    }

    @Test fun `a link drop before the engine died no longer leaves the pendant unheard`() {
        val phone = Phone()
        val changed = phone.capture.reconcile(deliverable = true)
        assertEquals("device", changed?.deviceId)
        assertTrue(phone.streaming)
        assertNull("Only a change is reported", phone.capture.reconcile(deliverable = true))
    }

    @Test fun `an undeliverable pendant is left to store its own audio`() {
        val phone = Phone()
        assertNull(phone.capture.reconcile(deliverable = false))
        assertFalse(phone.streaming)

        phone.capture.reconcile(deliverable = true)
        assertEquals("device", phone.capture.reconcile(deliverable = false)?.deviceId)
        assertFalse(phone.streaming)
        phone.capture.reconcile(deliverable = true)
        assertTrue(phone.streaming)
    }

    @Test fun `an undeliverable pendant that would not store its audio stays subscribed`() {
        for (old in listOf(null, "", "3.0.21", "2.0.12", "unknown")) {
            val phone = Phone(SWITCH to true).apply { firmware = old }
            assertNull(old, phone.capture.reconcile(deliverable = false))
            assertTrue(old, phone.streaming)
        }
        for (storing in listOf("3.0.23", "3.0.24", "3.0.26", "3.1.0", "4.0.0")) {
            val phone = Phone(SWITCH to true).apply { firmware = storing }
            assertEquals(storing, "device", phone.capture.reconcile(deliverable = false)?.deviceId)
            assertFalse(storing, phone.streaming)
        }
    }

    @Test fun `a living engine owns the switch`() {
        for (streaming in listOf(true, false)) for (deliverable in listOf(true, false)) {
            val phone = Phone(SWITCH to streaming).apply { engine = true }
            assertNull(phone.capture.reconcile(deliverable))
            assertEquals(streaming, phone.streaming)
        }
    }

    @Test fun `an engine that died before it subscribed leaves that to native`() {
        val phone = Phone(SWITCH to true)
        assertNull(phone.capture.reconcile(deliverable = true))
        assertEquals("device", phone.capture.reconcile(deliverable = true, engineEnded = true)?.deviceId)
        assertTrue(phone.streaming)

        val stopped = Phone(SWITCH to false)
        assertNull(stopped.capture.reconcile(deliverable = false, engineEnded = true))
        val muted = Phone(SWITCH to true, "capturePolicy" to policy(muted = true))
        assertNull(muted.capture.reconcile(deliverable = true, engineEnded = true))
    }

    @Test fun `every other capture choice stays as it was`() {
        for ((case, changes) in mapOf(
            "Background Mode off" to arrayOf<Pair<String, Any>>("backgroundModeEnabled" to false),
            "Transcribe Later" to arrayOf("batchModeEnabled" to true),
            "on-device overflow" to arrayOf("onDeviceOverflowActive" to true),
            "muted" to arrayOf("capturePolicy" to policy(muted = true)),
            "muted before a phone recording" to arrayOf(
                "capturePolicy" to policy(muted = false), "captureMicrophonePriorPolicy:account-a" to "muted"),
            "muted before an older phone recording" to arrayOf(
                "capturePhoneRestorePending" to true, "capturePhoneRestoreMuted" to true),
            "no raw audio to Omi" to arrayOf(
                "customSttConfig" to """{"provider":"onDeviceWhisper","send_raw_audio_to_omi":false}"""),
            "Limitless" to arrayOf("nativeBleStreamConfig" to config(type = "limitless")),
            "signed out" to arrayOf("uid" to ""),
            "another account's pendant" to arrayOf("nativeBleStreamConfig" to config(uid = "account-b")),
            "config of an older build" to arrayOf("nativeBleStreamConfig" to config(uid = "")),
            "no pendant configured" to arrayOf("nativeBleStreamConfig" to ""),
        )) for (streaming in listOf(true, false)) {
            val phone = Phone(*changes, SWITCH to streaming)
            assertNull(case, phone.capture.reconcile(deliverable = !streaming))
            assertEquals(case, streaming, phone.streaming)
        }
    }

    @Test fun `a phone recording that started unmuted does not keep the pendant silent`() {
        val phone = Phone(
            "captureMicrophonePriorPolicy:account-a" to "open",
            "capturePhoneRestorePending" to true, "capturePhoneRestoreMuted" to false,
        )
        phone.capture.reconcile(deliverable = true)
        assertTrue(phone.streaming)
    }
}
