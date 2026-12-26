package com.friend.ios.limitless

import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.security.MessageDigest

/**
 * Holds back the ACK of a damaged page (Dart: `LimitlessPageCheck` in `limitless_page_check.dart`, iOS:
 * `LimitlessPageCheck` in `LimitlessFlashDrainEngine.swift`). An ACK covers every page up to its number and
 * the pendant then erases them. Pages are numbered without gaps, so a skipped number is a page lost on the
 * way. A lost or unreadable page is asked for [ASK_AGAIN_LIMIT] more times and then given up, so one bad
 * page never stops a drain. Not thread-safe; the drain engine confines it to its executor.
 */
internal class LimitlessPageCheck {
    enum class Step { SKIP, KEEP, ASK_AGAIN, GIVE_UP }

    /** [missing]: pages before this one that never arrived and are given up. */
    data class Checked(val missing: Int, val step: Step)

    companion object {
        const val ASK_AGAIN_LIMIT = 3
    }

    private var device: String? = null
    private var next = 0
    private var lastReceived = -1
    private var awaitingRestart = false

    /** How often a page was found damaged. Kept when the link drops, so the limit still holds. */
    private val found = mutableMapOf<Int, Int>()

    fun begin(device: String, oldestPage: Int) {
        if (device != this.device) found.clear()
        this.device = device
        next = oldestPage
        lastReceived = -1
        awaitingRestart = false
    }

    fun take(index: Int, readable: Boolean): Checked {
        // Numbers only go back when the pendant starts over; until then pages are from the earlier request.
        val restarted = index <= lastReceived
        lastReceived = index
        if (awaitingRestart && !restarted) {
            if (!readable) count(index)
            return Checked(0, Step.SKIP)
        }
        awaitingRestart = false
        if (index < next) return Checked(0, Step.SKIP)
        if (!readable) count(index)
        var missing = 0
        if (index > next) {
            count(next)
            if (askable(next)) return Checked(0, Step.ASK_AGAIN)
            missing = index - next
            next = index
        }
        if (!readable && askable(index)) return Checked(missing, Step.ASK_AGAIN)
        next = index + 1
        if (readable) found.remove(index)
        return Checked(missing, if (readable) Step.KEEP else Step.GIVE_UP)
    }

    private fun count(page: Int) {
        found[page] = (found[page] ?: 0) + 1
    }

    private fun askable(page: Int): Boolean {
        awaitingRestart = (found[page] ?: 0) <= ASK_AGAIN_LIMIT
        return awaitingRestart
    }
}

/**
 * Keeps the raw bytes of a page the drain gives up on, in the folder the Dart sync uses and clears with the
 * account (`DamagedPages` in `limitless_page_check.dart`).
 */
internal object LimitlessDamagedPages {
    fun save(raw: ByteArray, session: Int?, page: Int, owner: String?, base: File): Boolean {
        if (owner.isNullOrEmpty()) return false
        val account = MessageDigest.getInstance("SHA-256").digest(owner.toByteArray())
            .joinToString("") { "%02x".format(it) }
        val folder = File(base, "limitless_damaged_pages/$account")
        return try {
            folder.mkdirs()
            FileOutputStream(File(folder, "${session ?: 0}_$page.page")).use {
                it.write(raw)
                it.fd.sync()
            }
            true
        } catch (_: IOException) {
            false
        }
    }
}
