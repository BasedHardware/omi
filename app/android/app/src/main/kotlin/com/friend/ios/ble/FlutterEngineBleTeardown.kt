package com.friend.ios.ble

internal fun stopActiveBleScanIfInitialized(isInitialized: Boolean, stopScan: () -> Unit): Boolean {
    if (!isInitialized) return false
    stopScan()
    return true
}
