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
import org.junit.Assert.assertEquals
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
    fun `a bounded read completes once and ignores the late reply`() {
        val addr = "AA:BB:CC:DD:EE:13"
        val (gatt, characteristic) = makeGattWithChar(addr, SecureLinkPolicy.FEATURES_SERVICE, SecureLinkPolicy.FEATURES_CHAR)
        manager.connectedGatts[addr] = gatt
        val results = mutableListOf<Result<ByteArray>>()
        manager.readCharacteristicWithin(
            addr, SecureLinkPolicy.FEATURES_SERVICE, SecureLinkPolicy.FEATURES_CHAR, 2_000L,
        ) { results += it }
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(3))
        assertEquals(1, results.size)
        assertTrue(results.single().isFailure)

        callback.onCharacteristicRead(gatt, characteristic, byteArrayOf(0, 0x14, 0, 0), BluetoothGatt.GATT_SUCCESS)
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals("a late reply must not complete the read again", 1, results.size)
    }
}
