import EventKit
import Flutter
import Foundation
import UIKit

/// Read-only bridge from EventKit calendars to Dart (`com.omi/device_calendar`).
///
/// Shapes match the Android `DeviceCalendarPlugin` so Dart parses one contract:
/// - `listCalendars` -> `[{id, title, accountName, sourceType, colorHex, isPrimary, kind}]`
/// - `getEvents` -> `[{calendarEventId, calendarId, title, startTime, endTime, participants,
///   meetingLink, platform, location, notes}]` with times in epoch milliseconds.
class DeviceCalendarService {
    private var eventStore = EKEventStore()
    private let queue = DispatchQueue(label: "com.omi.device_calendar", qos: .utility)

    private func hasAccess() -> Bool {
        let status = EKEventStore.authorizationStatus(for: .event)
        if #available(iOS 17.0, *) {
            return status == .fullAccess || status == .authorized
        }
        return status == .authorized
    }

    func handleMethodCall(_ call: FlutterMethodCall, result: @escaping FlutterResult) {
        switch call.method {
        case "hasPermission":
            result(hasAccess())
        case "requestPermission":
            requestPermission(result: result)
        case "listCalendars":
            listCalendars(result: result)
        case "getEvents":
            getEvents(call: call, result: result)
        default:
            result(FlutterMethodNotImplemented)
        }
    }

    private func requestPermission(result: @escaping FlutterResult) {
        if hasAccess() {
            result(true)
            return
        }
        Task {
            var granted = false
            do {
                if #available(iOS 17.0, *) {
                    granted = try await eventStore.requestFullAccessToEvents()
                } else {
                    granted = try await eventStore.requestAccess(to: .event)
                }
            } catch {
                granted = false
            }
            DispatchQueue.main.async {
                // A store created before the grant can keep returning an empty calendar list.
                if granted { self.eventStore = EKEventStore() }
                result(granted)
            }
        }
    }

    private func listCalendars(result: @escaping FlutterResult) {
        guard hasAccess() else {
            result([])
            return
        }
        let store = eventStore
        queue.async {
            let defaultId = store.defaultCalendarForNewEvents?.calendarIdentifier
            let calendars = store.calendars(for: .event).map { calendar -> [String: Any] in
                [
                    "id": calendar.calendarIdentifier,
                    "title": calendar.title,
                    "accountName": calendar.source?.title ?? "",
                    "sourceType": Self.sourceTypeName(calendar.source?.sourceType),
                    "colorHex": Self.hex(calendar.cgColor),
                    "isPrimary": calendar.calendarIdentifier == defaultId,
                    "kind": Self.kind(calendar),
                ]
            }
            DispatchQueue.main.async { result(calendars) }
        }
    }

    private func getEvents(call: FlutterMethodCall, result: @escaping FlutterResult) {
        guard hasAccess() else {
            result([])
            return
        }
        guard let args = call.arguments as? [String: Any],
              let startMs = (args["startMs"] as? NSNumber)?.doubleValue,
              let endMs = (args["endMs"] as? NSNumber)?.doubleValue,
              endMs > startMs else {
            result(FlutterError(code: "bad_args", message: "startMs and endMs are required", details: nil))
            return
        }
        let wanted = Set((args["calendarIds"] as? [String]) ?? [])
        let store = eventStore
        queue.async {
            let calendars = store.calendars(for: .event).filter { wanted.isEmpty || wanted.contains($0.calendarIdentifier) }
            if calendars.isEmpty {
                DispatchQueue.main.async { result([]) }
                return
            }
            let predicate = store.predicateForEvents(
                withStart: Date(timeIntervalSince1970: startMs / 1000),
                end: Date(timeIntervalSince1970: endMs / 1000),
                calendars: calendars
            )
            let events = store.events(matching: predicate).compactMap(Self.serialize)
            DispatchQueue.main.async { result(events) }
        }
    }

    private static func serialize(_ event: EKEvent) -> [String: Any]? {
        guard !event.isAllDay, event.status != .canceled,
              let start = event.startDate, let end = event.endDate, end > start else { return nil }
        let attendees = event.attendees ?? []
        if attendees.contains(where: { $0.isCurrentUser && $0.participantStatus == .declined }) {
            return nil
        }
        let startMs = CheckedIntegerConversion.epochMs(start)
        // Occurrences of a recurring event share one identifier; the start time keeps each distinct.
        let baseId = event.eventIdentifier ?? event.calendarItemIdentifier
        let participants: [[String: Any]] = attendees.compactMap { participant in
            guard participant.participantType != .room, participant.participantType != .resource else { return nil }
            var entry: [String: Any] = [:]
            if let name = participant.name, !name.isEmpty { entry["name"] = name }
            let url = participant.url.absoluteString
            if url.lowercased().hasPrefix("mailto:") {
                let email = String(url.dropFirst("mailto:".count))
                if !email.isEmpty { entry["email"] = email }
            }
            return entry.isEmpty ? nil : entry
        }
        var map: [String: Any] = [
            "calendarEventId": "\(baseId)@\(startMs)",
            "calendarId": event.calendar?.calendarIdentifier ?? "",
            "title": event.title ?? "",
            "startTime": startMs,
            "endTime": CheckedIntegerConversion.epochMs(end),
            "participants": participants,
        ]
        if let url = event.url?.absoluteString, !url.isEmpty { map["meetingLink"] = url }
        if let location = event.location, !location.isEmpty { map["location"] = location }
        if let notes = event.notes, !notes.isEmpty { map["notes"] = notes }
        return map
    }

    private static func kind(_ calendar: EKCalendar) -> String {
        if calendar.type == .birthday { return "birthday" }
        let title = calendar.title.lowercased()
        if title.contains("holiday") { return "holiday" }
        if title.contains("birthday") { return "birthday" }
        return "standard"
    }

    private static func sourceTypeName(_ type: EKSourceType?) -> String {
        switch type {
        case .local?: return "local"
        case .exchange?: return "exchange"
        case .calDAV?: return "caldav"
        case .mobileMe?: return "icloud"
        case .subscribed?: return "subscribed"
        case .birthdays?: return "birthdays"
        default: return "other"
        }
    }

    private static func hex(_ color: CGColor?) -> String {
        guard let color = color else { return "" }
        let uiColor = UIColor(cgColor: color)
        var red: CGFloat = 0, green: CGFloat = 0, blue: CGFloat = 0, alpha: CGFloat = 0
        guard uiColor.getRed(&red, green: &green, blue: &blue, alpha: &alpha) else { return "" }
        func channel(_ value: CGFloat) -> Int { Int((min(max(value, 0), 1) * 255).rounded()) }
        return String(format: "#%02X%02X%02X", channel(red), channel(green), channel(blue))
    }
}
