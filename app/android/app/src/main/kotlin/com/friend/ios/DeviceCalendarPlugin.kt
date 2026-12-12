package com.friend.ios

import android.Manifest
import android.app.Activity
import android.content.ContentUris
import android.content.Context
import android.content.pm.PackageManager
import android.os.Handler
import android.os.Looper
import android.provider.CalendarContract
import android.util.Log
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.util.concurrent.Executors

/**
 * Read-only bridge from CalendarContract to Dart (`com.omi/device_calendar`).
 *
 * Returns the same normalized shapes as iOS `DeviceCalendarService.swift`:
 * - `listCalendars` -> `[{id, title, accountName, sourceType, colorHex, isPrimary, kind}]`
 * - `getEvents` -> `[{calendarEventId, calendarId, title, startTime, endTime, participants,
 *   location, notes}]` with times in epoch milliseconds.
 */
class DeviceCalendarPlugin private constructor(
    private val activity: Activity,
) : MethodChannel.MethodCallHandler {

    private val context: Context = activity.applicationContext
    private val executor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())
    private val pendingPermissionResults = mutableListOf<MethodChannel.Result>()

    companion object {
        private const val TAG = "DeviceCalendarPlugin"
        private const val CHANNEL = "com.omi/device_calendar"
        const val PERMISSION_REQUEST_CODE = 47201
        private const val HOLIDAY_OWNER_SUFFIX = "#holiday@group.v.calendar.google.com"
        private const val BIRTHDAY_OWNER_SUFFIX = "#contacts@group.v.calendar.google.com"

        fun register(flutterEngine: FlutterEngine, activity: Activity): DeviceCalendarPlugin {
            val plugin = DeviceCalendarPlugin(activity)
            MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL).setMethodCallHandler(plugin)
            return plugin
        }
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "hasPermission" -> result.success(hasPermission())
            "requestPermission" -> requestPermission(result)
            "listCalendars" -> runQuery(result) { listCalendars() }
            "getEvents" -> {
                val startMs = call.argument<Number>("startMs")?.toLong()
                val endMs = call.argument<Number>("endMs")?.toLong()
                if (startMs == null || endMs == null || endMs <= startMs) {
                    result.error("bad_args", "startMs and endMs are required", null)
                    return
                }
                val calendarIds = call.argument<List<String>>("calendarIds") ?: emptyList()
                runQuery(result) { getEvents(startMs, endMs, calendarIds) }
            }
            else -> result.notImplemented()
        }
    }

    private fun hasPermission(): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALENDAR) ==
            PackageManager.PERMISSION_GRANTED

    private fun requestPermission(result: MethodChannel.Result) {
        if (hasPermission()) {
            result.success(true)
            return
        }
        pendingPermissionResults.add(result)
        // One system dialog answers every caller waiting on it.
        if (pendingPermissionResults.size == 1) {
            ActivityCompat.requestPermissions(
                activity,
                arrayOf(Manifest.permission.READ_CALENDAR),
                PERMISSION_REQUEST_CODE,
            )
        }
    }

    /** Returns true when the result belonged to this plugin. */
    fun onRequestPermissionsResult(requestCode: Int, grantResults: IntArray): Boolean {
        if (requestCode != PERMISSION_REQUEST_CODE) return false
        val granted = grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED
        val waiting = pendingPermissionResults.toList()
        pendingPermissionResults.clear()
        waiting.forEach { it.success(granted) }
        return true
    }

    private fun runQuery(result: MethodChannel.Result, query: () -> List<Map<String, Any?>>) {
        if (!hasPermission()) {
            result.success(emptyList<Map<String, Any?>>())
            return
        }
        executor.execute {
            try {
                val rows = query()
                mainHandler.post { result.success(rows) }
            } catch (e: Exception) {
                Log.w(TAG, "Calendar query failed: ${e.javaClass.simpleName}")
                mainHandler.post { result.error("query_failed", e.javaClass.simpleName, null) }
            }
        }
    }

    private fun listCalendars(): List<Map<String, Any?>> {
        val projection = arrayOf(
            CalendarContract.Calendars._ID,
            CalendarContract.Calendars.CALENDAR_DISPLAY_NAME,
            CalendarContract.Calendars.ACCOUNT_NAME,
            CalendarContract.Calendars.ACCOUNT_TYPE,
            CalendarContract.Calendars.CALENDAR_COLOR,
            CalendarContract.Calendars.IS_PRIMARY,
            CalendarContract.Calendars.OWNER_ACCOUNT,
        )
        val calendars = mutableListOf<Map<String, Any?>>()
        context.contentResolver.query(
            CalendarContract.Calendars.CONTENT_URI,
            projection,
            "${CalendarContract.Calendars.VISIBLE} = 1",
            null,
            null,
        )?.use { cursor ->
            while (cursor.moveToNext()) {
                val title = cursor.getString(1) ?: ""
                val owner = cursor.getString(6) ?: ""
                calendars.add(
                    mapOf(
                        "id" to cursor.getLong(0).toString(),
                        "title" to title,
                        "accountName" to (cursor.getString(2) ?: ""),
                        "sourceType" to sourceType(cursor.getString(3)),
                        "colorHex" to String.format("#%06X", cursor.getInt(4) and 0xFFFFFF),
                        "isPrimary" to (cursor.getInt(5) == 1),
                        "kind" to kind(title, owner),
                    ),
                )
            }
        }
        return calendars
    }

    private fun getEvents(startMs: Long, endMs: Long, calendarIds: List<String>): List<Map<String, Any?>> {
        val uriBuilder = CalendarContract.Instances.CONTENT_URI.buildUpon()
        ContentUris.appendId(uriBuilder, startMs)
        ContentUris.appendId(uriBuilder, endMs)
        val projection = arrayOf(
            CalendarContract.Instances.EVENT_ID,
            CalendarContract.Instances.BEGIN,
            CalendarContract.Instances.END,
            CalendarContract.Instances.TITLE,
            CalendarContract.Instances.ALL_DAY,
            CalendarContract.Instances.STATUS,
            CalendarContract.Instances.CALENDAR_ID,
            CalendarContract.Instances.EVENT_LOCATION,
            CalendarContract.Instances.DESCRIPTION,
            CalendarContract.Instances.SELF_ATTENDEE_STATUS,
        )
        val ids = calendarIds.mapNotNull { it.toLongOrNull() }
        val selection = if (ids.isEmpty()) null else
            "${CalendarContract.Instances.CALENDAR_ID} IN (${ids.joinToString(",") { "?" }})"
        val args = if (ids.isEmpty()) null else ids.map { it.toString() }.toTypedArray()

        val events = mutableListOf<MutableMap<String, Any?>>()
        val eventIds = mutableSetOf<Long>()
        context.contentResolver.query(
            uriBuilder.build(), projection, selection, args, "${CalendarContract.Instances.BEGIN} ASC",
        )?.use { cursor ->
            while (cursor.moveToNext()) {
                val begin = cursor.getLong(1)
                val end = cursor.getLong(2)
                if (cursor.getInt(4) == 1 || end <= begin) continue
                if (cursor.getInt(5) == CalendarContract.Events.STATUS_CANCELED) continue
                if (cursor.getInt(9) == CalendarContract.Attendees.ATTENDEE_STATUS_DECLINED) continue
                val eventId = cursor.getLong(0)
                eventIds.add(eventId)
                events.add(
                    mutableMapOf(
                        // Instances of a recurring event share EVENT_ID; BEGIN keeps each one distinct.
                        "calendarEventId" to "$eventId@$begin",
                        "eventId" to eventId,
                        "calendarId" to cursor.getLong(6).toString(),
                        "title" to (cursor.getString(3) ?: ""),
                        "startTime" to begin,
                        "endTime" to end,
                        "location" to cursor.getString(7)?.takeIf { it.isNotBlank() },
                        "notes" to cursor.getString(8)?.takeIf { it.isNotBlank() },
                    ),
                )
            }
        }
        val attendees = attendeesFor(eventIds)
        return events.map { event ->
            val eventId = event.remove("eventId") as Long
            event["participants"] = attendees[eventId] ?: emptyList<Map<String, String>>()
            event
        }
    }

    private fun attendeesFor(eventIds: Set<Long>): Map<Long, List<Map<String, String>>> {
        if (eventIds.isEmpty()) return emptyMap()
        val byEvent = mutableMapOf<Long, MutableList<Map<String, String>>>()
        // Chunk the IN list so a busy calendar never exceeds SQLite's bound-argument limit.
        eventIds.chunked(500).forEach { chunk ->
            context.contentResolver.query(
                CalendarContract.Attendees.CONTENT_URI,
                arrayOf(
                    CalendarContract.Attendees.EVENT_ID,
                    CalendarContract.Attendees.ATTENDEE_NAME,
                    CalendarContract.Attendees.ATTENDEE_EMAIL,
                    CalendarContract.Attendees.ATTENDEE_TYPE,
                ),
                "${CalendarContract.Attendees.EVENT_ID} IN (${chunk.joinToString(",") { "?" }})",
                chunk.map { it.toString() }.toTypedArray(),
                null,
            )?.use { cursor ->
                while (cursor.moveToNext()) {
                    if (cursor.getInt(3) == CalendarContract.Attendees.TYPE_RESOURCE) continue
                    val entry = mutableMapOf<String, String>()
                    cursor.getString(1)?.takeIf { it.isNotBlank() }?.let { entry["name"] = it }
                    cursor.getString(2)?.takeIf { it.isNotBlank() }?.let { entry["email"] = it }
                    if (entry.isNotEmpty()) byEvent.getOrPut(cursor.getLong(0)) { mutableListOf() }.add(entry)
                }
            }
        }
        return byEvent
    }

    private fun kind(title: String, ownerAccount: String): String {
        val owner = ownerAccount.lowercase()
        val lowerTitle = title.lowercase()
        return when {
            owner.endsWith(HOLIDAY_OWNER_SUFFIX) || lowerTitle.contains("holiday") -> "holiday"
            owner.endsWith(BIRTHDAY_OWNER_SUFFIX) || lowerTitle.contains("birthday") -> "birthday"
            else -> "standard"
        }
    }

    private fun sourceType(accountType: String?): String = when (accountType) {
        "com.google" -> "google"
        "com.microsoft.exchange", "com.google.android.gm.exchange", "com.android.exchange" -> "exchange"
        CalendarContract.ACCOUNT_TYPE_LOCAL -> "local"
        null -> "other"
        else -> accountType
    }
}
