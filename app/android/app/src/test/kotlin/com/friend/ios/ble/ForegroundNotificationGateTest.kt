package com.friend.ios.ble

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ForegroundNotificationGateTest {
    @Test fun `identical title and text are posted once`() {
        val gate = ForegroundNotificationGate()

        assertTrue(gate.shouldPost("Omi", "Connecting to Omi..."))
        assertFalse(gate.shouldPost("Omi", "Connecting to Omi..."))
        assertTrue(gate.shouldPost("Omi", "Connected"))
        assertFalse(gate.shouldPost("Omi", "Connected"))
        assertTrue(gate.shouldPost("Omi", "Connecting to Omi..."))
        assertTrue(gate.shouldPost("Omi status", "Connecting to Omi..."))
    }
}
