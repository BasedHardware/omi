package com.friend.ios.ble

import java.util.Calendar

/**
 * Local-midnight millis for packet-day counters. [Calendar] is built only when
 * the clock leaves the current local day, including a backward step.
 */
internal class LocalDayStart(
    private val newCalendar: () -> Calendar = { Calendar.getInstance() },
) {
    private var startMs = Long.MIN_VALUE
    private var nextMs = Long.MIN_VALUE

    @Synchronized
    fun at(nowMs: Long): Long {
        if (nowMs >= startMs && nowMs < nextMs) return startMs
        val calendar = newCalendar().apply {
            timeInMillis = nowMs
            set(Calendar.HOUR_OF_DAY, 0)
            set(Calendar.MINUTE, 0)
            set(Calendar.SECOND, 0)
            set(Calendar.MILLISECOND, 0)
        }
        startMs = calendar.timeInMillis
        calendar.add(Calendar.DATE, 1)
        nextMs = calendar.timeInMillis
        return startMs
    }
}
