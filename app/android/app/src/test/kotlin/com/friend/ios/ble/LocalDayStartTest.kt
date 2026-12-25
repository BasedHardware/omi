package com.friend.ios.ble

import org.junit.Assert.assertEquals
import org.junit.Test
import java.util.Calendar
import java.util.TimeZone

class LocalDayStartTest {
    @Test fun `one local day builds a calendar once`() {
        var builds = 0
        val days = LocalDayStart {
            builds += 1
            Calendar.getInstance(TimeZone.getTimeZone("UTC"))
        }
        val midnight = utc(2026, Calendar.DECEMBER, 5, 0, 0)

        assertEquals(midnight, days.at(utc(2026, Calendar.DECEMBER, 5, 1, 0)))
        assertEquals(midnight, days.at(utc(2026, Calendar.DECEMBER, 5, 23, 0)))
        assertEquals(1, builds)

        assertEquals(utc(2026, Calendar.DECEMBER, 6, 0, 0), days.at(utc(2026, Calendar.DECEMBER, 6, 0, 30)))
        assertEquals(2, builds)
    }

    @Test fun `a backward clock recomputes the local day`() {
        var builds = 0
        val days = LocalDayStart {
            builds += 1
            Calendar.getInstance(TimeZone.getTimeZone("UTC"))
        }

        days.at(utc(2026, Calendar.DECEMBER, 6, 0, 30))
        assertEquals(utc(2026, Calendar.DECEMBER, 5, 0, 0), days.at(utc(2026, Calendar.DECEMBER, 5, 12, 0)))
        assertEquals(2, builds)
    }

    @Test fun `a daylight-saving day ends at the next local midnight`() {
        val zone = TimeZone.getTimeZone("America/New_York")
        val days = LocalDayStart { Calendar.getInstance(zone) }
        val start = local(zone, 2026, Calendar.MARCH, 8, 0, 0)

        assertEquals(start, days.at(local(zone, 2026, Calendar.MARCH, 8, 1, 30)))
        assertEquals(start, days.at(local(zone, 2026, Calendar.MARCH, 8, 3, 30)))
        assertEquals(local(zone, 2026, Calendar.MARCH, 9, 0, 0), days.at(local(zone, 2026, Calendar.MARCH, 9, 0, 30)))
    }

    private fun utc(year: Int, month: Int, date: Int, hour: Int, minute: Int): Long =
        local(TimeZone.getTimeZone("UTC"), year, month, date, hour, minute)

    private fun local(zone: TimeZone, year: Int, month: Int, date: Int, hour: Int, minute: Int): Long =
        Calendar.getInstance(zone).apply {
            set(year, month, date, hour, minute, 0)
            set(Calendar.MILLISECOND, 0)
        }.timeInMillis
}
