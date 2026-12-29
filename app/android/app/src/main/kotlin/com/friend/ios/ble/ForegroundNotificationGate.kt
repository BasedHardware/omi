package com.friend.ios.ble

/**
 * Foreground-service notification updates wake SystemUI. Posting the same
 * title and text again does not change what the user sees.
 */
internal class ForegroundNotificationGate {
    private var title: String? = null
    private var text: String? = null

    @Synchronized
    fun shouldPost(title: String, text: String): Boolean {
        if (this.title == title && this.text == text) return false
        this.title = title
        this.text = text
        return true
    }
}
