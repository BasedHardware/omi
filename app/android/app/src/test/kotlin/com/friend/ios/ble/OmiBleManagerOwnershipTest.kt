package com.friend.ios.ble

import android.app.Application
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattService
import android.content.Intent
import android.os.Looper
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.time.Duration
import java.util.UUID

@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [35])
class OmiBleManagerOwnershipTest {

    private lateinit var app: Application
    private lateinit var manager: OmiBleManager
    private lateinit var callback: BluetoothGattCallback

    @Before
    fun setUp() {
        app = RuntimeEnvironment.getApplication()
        manager = OmiBleManager(app)
        manager.gattReadInvoker = { _, _ -> true }
        manager.gattMtuInvoker = { _, _ -> true }
        callback = manager.createGattCallback()
    }

    @After
    fun tearDown() {
        manager.unregisterReceivers()
    }

    private fun makeGattWithChar(
        address: String,
        serviceUuid: String,
        charUuid: String,
    ): Pair<BluetoothGatt, BluetoothGattCharacteristic> {
        val device = BluetoothAdapter.getDefaultAdapter().getRemoteDevice(address)
        val gatt = device.connectGatt(app, false, callback) ?: error("Robolectric GATT unavailable")
        val service = BluetoothGattService(UUID.fromString(serviceUuid), BluetoothGattService.SERVICE_TYPE_PRIMARY)
        val characteristic = BluetoothGattCharacteristic(
            UUID.fromString(charUuid),
            BluetoothGattCharacteristic.PROPERTY_READ,
            BluetoothGattCharacteristic.PERMISSION_READ,
        )
        service.addCharacteristic(characteristic)
        shadowOf(gatt).addDiscoverableService(service)
        gatt.discoverServices()
        shadowOf(Looper.getMainLooper()).idle()
        return gatt to characteristic
    }

    private fun bondIntent(device: BluetoothDevice, state: Int, reason: Int? = null): Intent =
        Intent(BluetoothDevice.ACTION_BOND_STATE_CHANGED).apply {
            putExtra(BluetoothDevice.EXTRA_DEVICE, device)
            putExtra(BluetoothDevice.EXTRA_BOND_STATE, state)
            if (reason != null) putExtra(SecureLinkPolicy.EXTRA_UNBOND_REASON, reason)
        }

    @Test
    fun `already-bonding replacement ignores stale BOND_NONE while live OS state is BOND_BONDING`() {
        val addr = "AA:BB:CC:DD:EE:11"
        val device = BluetoothAdapter.getDefaultAdapter().getRemoteDevice(addr)
        val gatt1 = device.connectGatt(app, false, callback)!!
        val gatt2 = device.connectGatt(app, false, callback)!!

        // Link 1 awaits a bond in progress, then Link 2 replaces it while OS is still BOND_BONDING.
        shadowOf(device).setBondState(BluetoothDevice.BOND_BONDING)
        manager.connectedGatts[addr] = gatt1
        val outcomes1 = mutableListOf<BondOutcome>()
        manager.secureBond(addr) { outcomes1 += it }
        assertTrue(outcomes1.isEmpty())

        manager.connectedGatts[addr] = gatt2
        val outcomes2 = mutableListOf<BondOutcome>()
        manager.secureBond(addr) { outcomes2 += it }
        assertEquals(listOf(BondOutcome.DISCONNECTED), outcomes1)
        assertTrue(outcomes2.isEmpty())

        // A stale BOND_NONE from Link 1 arrives while OS live bondState is still BOND_BONDING.
        manager.handleBondStateIntent(bondIntent(device, BluetoothDevice.BOND_NONE, reason = 1))
        assertTrue("stale BOND_NONE must not fail an active BOND_BONDING replacement", outcomes2.isEmpty())

        // A stale BOND_BONDED while live OS bondState is still BOND_BONDING is also ignored.
        manager.handleBondStateIntent(bondIntent(device, BluetoothDevice.BOND_BONDED))
        assertTrue("stale BOND_BONDED must not admit while live state is not BOND_BONDED", outcomes2.isEmpty())

        // Once OS actually finishes bonding, Link 2 completes BONDED.
        shadowOf(device).setBondState(BluetoothDevice.BOND_BONDED)
        manager.handleBondStateIntent(bondIntent(device, BluetoothDevice.BOND_BONDED))
        assertEquals(listOf(BondOutcome.BONDED), outcomes2)
    }

    @Test
    fun `bond timeout from an earlier GATT generation never cancels a replacement bond`() {
        val addr = "AA:BB:CC:DD:EE:12"
        val device = BluetoothAdapter.getDefaultAdapter().getRemoteDevice(addr)
        val gatt1 = device.connectGatt(app, false, callback)!!
        val gatt2 = device.connectGatt(app, false, callback)!!

        shadowOf(device).setBondState(BluetoothDevice.BOND_BONDING)
        manager.connectedGatts[addr] = gatt1
        val outcomes1 = mutableListOf<BondOutcome>()
        manager.secureBond(addr) { outcomes1 += it }

        // Advance 20s, then replace with gatt2 (which gets a fresh 30s timeout).
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(20))
        manager.connectedGatts[addr] = gatt2
        val outcomes2 = mutableListOf<BondOutcome>()
        manager.secureBond(addr) { outcomes2 += it }
        assertEquals(listOf(BondOutcome.DISCONNECTED), outcomes1)

        // Advance 15s (past gatt1's original 30s mark, but only 15s into gatt2's budget).
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(15))
        assertTrue("old generation's timeout must not expire the replacement bond", outcomes2.isEmpty())

        shadowOf(device).setBondState(BluetoothDevice.BOND_BONDED)
        manager.handleBondStateIntent(bondIntent(device, BluetoothDevice.BOND_BONDED))
        assertEquals(listOf(BondOutcome.BONDED), outcomes2)
    }

    @Test
    fun `late read callback after timeout or replacement never settles a newer read`() {
        val addr = "AA:BB:CC:DD:EE:22"
        val svc = SecureLinkPolicy.PROBE_SERVICE
        val chr = SecureLinkPolicy.PROBE_CHAR
        val (gatt1, char1) = makeGattWithChar(addr, svc, chr)
        val (gatt2, char2) = makeGattWithChar(addr, svc, chr)

        // Start read 1 with a short timeout on gatt1.
        manager.connectedGatts[addr] = gatt1
        val results1 = mutableListOf<Result<ByteArray>>()
        manager.readCharacteristicWithin(addr, svc, chr, timeoutMs = 100L) { results1 += it }
        shadowOf(Looper.getMainLooper()).idle()

        // Timeout read 1 before its callback arrives.
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(150))
        assertEquals(1, results1.size)
        assertTrue(results1.single().isFailure)

        // Replace link with gatt2 and enqueue read 2 on the same characteristic.
        manager.connectedGatts[addr] = gatt2
        val results2 = mutableListOf<Result<ByteArray>>()
        manager.readCharacteristicWithin(addr, svc, chr, timeoutMs = 5_000L) { results2 += it }
        shadowOf(Looper.getMainLooper()).idle()

        // Late callback from gatt1 arrives: must be ignored and never settle read 2.
        callback.onCharacteristicRead(gatt1, char1, byteArrayOf(1, 2, 3, 4), BluetoothGatt.GATT_SUCCESS)
        shadowOf(Looper.getMainLooper()).idle()
        assertTrue("stale gatt1 callback must not settle gatt2 read", results2.isEmpty())

        // Matching callback for gatt2 settles read 2 with its own bytes.
        callback.onCharacteristicRead(gatt2, char2, byteArrayOf(9, 8, 7, 6), BluetoothGatt.GATT_SUCCESS)
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(1, results2.size)
        assertArrayEquals(byteArrayOf(9, 8, 7, 6), results2.single().getOrThrow())
    }

    @Test
    fun `two back-to-back reads of the same characteristic on one GATT both keep their own callbacks`() {
        val addr = "AA:BB:CC:DD:EE:33"
        val svc = SecureLinkPolicy.PROBE_SERVICE
        val chr = SecureLinkPolicy.PROBE_CHAR
        val (gatt, characteristic) = makeGattWithChar(addr, svc, chr)
        manager.connectedGatts[addr] = gatt

        val results1 = mutableListOf<Result<ByteArray>>()
        val results2 = mutableListOf<Result<ByteArray>>()
        manager.readCharacteristic(addr, svc, chr) { results1 += it }
        manager.readCharacteristic(addr, svc, chr) { results2 += it }
        shadowOf(Looper.getMainLooper()).idle()

        // First callback belongs only to read 1, then queue advances to read 2.
        callback.onCharacteristicRead(gatt, characteristic, byteArrayOf(0x11), BluetoothGatt.GATT_SUCCESS)
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(1, results1.size)
        assertArrayEquals(byteArrayOf(0x11), results1.single().getOrThrow())
        assertTrue("second read must wait for its own callback", results2.isEmpty())

        callback.onCharacteristicRead(gatt, characteristic, byteArrayOf(0x22), BluetoothGatt.GATT_SUCCESS)
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(1, results2.size)
        assertArrayEquals(byteArrayOf(0x22), results2.single().getOrThrow())
    }

    @Test
    fun `two overlapping MTU requests own their own GATT and never clobber each other`() {
        val addrA = "AA:BB:CC:DD:EE:44"
        val addrB = "AA:BB:CC:DD:EE:55"
        val devA = BluetoothAdapter.getDefaultAdapter().getRemoteDevice(addrA)
        val devB = BluetoothAdapter.getDefaultAdapter().getRemoteDevice(addrB)
        val gattA = devA.connectGatt(app, false, callback)!!
        val gattB = devB.connectGatt(app, false, callback)!!
        manager.connectedGatts[addrA] = gattA
        manager.connectedGatts[addrB] = gattB

        val mtuA = mutableListOf<Result<Int>>()
        val mtuB = mutableListOf<Result<Int>>()
        manager.requestMtu(addrA, gattA, 512) { mtuA += it }
        manager.requestMtu(addrB, gattB, 247) { mtuB += it }
        shadowOf(Looper.getMainLooper()).idle()

        // A stray/early callback for gattB while gattA owns the command slot is ignored.
        callback.onMtuChanged(gattB, 247, BluetoothGatt.GATT_SUCCESS)
        shadowOf(Looper.getMainLooper()).idle()
        assertTrue(mtuA.isEmpty())
        assertTrue(mtuB.isEmpty())

        // gattA's callback settles A and advances the queue to gattB.
        callback.onMtuChanged(gattA, 512, BluetoothGatt.GATT_SUCCESS)
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(listOf(512), mtuA.map { it.getOrThrow() })
        assertTrue(mtuB.isEmpty())

        // Now gattB's callback settles B without having been clobbered by A.
        callback.onMtuChanged(gattB, 247, BluetoothGatt.GATT_SUCCESS)
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(listOf(247), mtuB.map { it.getOrThrow() })
    }

    @Test
    fun `delayed MTU request from replaced GATT never completes or clobbers current GATT MTU`() {
        val addr = "AA:BB:CC:DD:EE:66"
        val dev = BluetoothAdapter.getDefaultAdapter().getRemoteDevice(addr)
        val gatt1 = dev.connectGatt(app, false, callback)!!
        val gatt2 = dev.connectGatt(app, false, callback)!!

        // Start MTU on gatt1, then replace with gatt2 and start MTU on gatt2.
        manager.connectedGatts[addr] = gatt1
        val mtu1 = mutableListOf<Result<Int>>()
        manager.requestMtu(addr, gatt1, 512, timeoutMs = 100L) { mtu1 += it }
        shadowOf(Looper.getMainLooper()).idle()

        // Time out gatt1's MTU and switch connectedGatts to gatt2.
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(150))
        assertEquals(1, mtu1.size)
        assertTrue(mtu1.single().isFailure)

        manager.connectedGatts[addr] = gatt2
        val mtu2 = mutableListOf<Result<Int>>()
        manager.requestMtu(addr, gatt2, 512) { mtu2 += it }
        shadowOf(Looper.getMainLooper()).idle()

        // Late onMtuChanged for gatt1 must not settle gatt2.
        callback.onMtuChanged(gatt1, 247, BluetoothGatt.GATT_SUCCESS)
        shadowOf(Looper.getMainLooper()).idle()
        assertTrue(mtu2.isEmpty())

        // Matching onMtuChanged for gatt2 settles gatt2 cleanly.
        callback.onMtuChanged(gatt2, 512, BluetoothGatt.GATT_SUCCESS)
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(listOf(512), mtu2.map { it.getOrThrow() })
    }
}
