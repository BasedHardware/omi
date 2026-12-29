import CryptoKit
import Foundation
import EventKit
import Flutter

class AppleRemindersService {
    private struct PendingTaskExport {
        let owner: String
        let call: FlutterMethodCall
        var waiters: [FlutterResult]
    }

    private let eventStore = EKEventStore()
    // Method-channel handlers and all mutations of this table run on the main queue.
    private var pendingTaskExports: [URL: PendingTaskExport] = [:]

    private func hasRemindersAccess() -> Bool {
        let status = EKEventStore.authorizationStatus(for: .reminder)
        if #available(iOS 17.0, *) {
            return status == .fullAccess || status == .authorized
        } else {
            return status == .authorized
        }
    }

    static let iso8601DateFormatter = ISO8601DateFormatter()

    func handleMethodCall(_ call: FlutterMethodCall, result: @escaping FlutterResult) {
        switch call.method {
        case "hasPermission":
            hasRemindersPermission(result: result)
        case "requestPermission":
            requestRemindersPermission(result: result)
        case "addReminder":
            addReminder(call: call, result: result)
        case "exportTaskReminder":
            exportTaskReminder(call: call, result: result)
        case "getReminders":
            getReminders(call: call, result: result)
        case "completeReminder":
            completeReminder(call: call, result: result)
        case "syncFromFCM":
            syncFromFCM(call: call, result: result)
        case "getRemindersStatus":
            getRemindersStatus(call: call, result: result)
        case "updateReminder":
            updateReminder(call: call, result: result)
        case "deleteReminder":
            deleteReminder(call: call, result: result)
        default:
            result(FlutterMethodNotImplemented)
        }
    }

    // Dart omits the date on title and completion updates. Keep the existing schedule
    // in that case, but restore a missing alarm on a timed reminder (including reopen).
    static func applyDueDate(_ dueDate: Date?, to reminder: EKReminder) {
        if let dueDate {
            let components = Calendar.current.dateComponents([.year, .month, .day, .hour, .minute], from: dueDate)
            // iOS requires a start date for a due date. Preserve a distinct user-set start.
            let start = reminder.startDateComponents
            if start == nil || start?.date == reminder.dueDateComponents?.date {
                reminder.startDateComponents = components
            }
            reminder.dueDateComponents = components
        }

        if reminder.isCompleted {
            reminder.alarms = nil
        } else if let dueDate {
            // Keep relative and location alerts when moving the absolute due-time alarm.
            let otherAlarms = (reminder.alarms ?? []).filter { $0.absoluteDate == nil }
            reminder.alarms = [EKAlarm(absoluteDate: dueDate)] + otherAlarms
        } else {
            restoreDueAlarm(on: reminder)
        }
    }

    /// The task has no date any more: drop the reminder's date and the alert at it. Relative and
    /// location alerts, and a start date the person set, stay.
    static func clearDueDate(of reminder: EKReminder) {
        if reminder.startDateComponents?.date == reminder.dueDateComponents?.date {
            reminder.startDateComponents = nil
        }
        reminder.dueDateComponents = nil
        reminder.alarms = (reminder.alarms ?? []).filter { $0.absoluteDate == nil }
    }

    /// Saved with the reminder: one task of one account has one reminder, whichever path made it.
    static func taskMarker(owner: String, taskID: String) -> URL? {
        let identity = Data("\(owner.utf8.count):\(owner)\(taskID)".utf8)
        let digest = SHA256.hash(data: identity).map { String(format: "%02x", $0) }.joined()
        return URL(string: "omi-reminder://task/\(digest)")
    }

    @discardableResult
    static func restoreDueAlarm(on reminder: EKReminder) -> Bool {
        guard !reminder.isCompleted, let components = reminder.dueDateComponents, components.hour != nil,
              let date = Calendar.current.date(from: components) else { return false }
        let alerts = (reminder.alarms ?? []).compactMap(\.absoluteDate)
        guard !alerts.contains(where: { Calendar.current.isDate($0, equalTo: date, toGranularity: .minute) }) else {
            return false
        }
        if reminder.startDateComponents == nil { reminder.startDateComponents = components }
        reminder.addAlarm(EKAlarm(absoluteDate: date))
        return true
    }

    // Python's isoformat() includes fractional seconds only when they are nonzero.
    static func batchDueDate(_ value: String) -> Date? {
        iso8601DateFormatter.date(from: value)
            ?? (try? Date(value, strategy: Date.ISO8601FormatStyle(includingFractionalSeconds: true)))
    }

    // MARK: - Batch Sync (FCM path)

    /// Core batch sync logic shared by both the foreground MethodChannel path
    /// and the background silent-push path (called from AppDelegate).
    /// Returns an array of mappings: [{"actionItemId": "...", "calendarItemIdentifier": "..."}]
    func syncBatchFromJSON(_ itemsJson: String) -> [[String: String]] {
        guard let data = itemsJson.data(using: .utf8),
              let items = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]],
              !items.isEmpty else {
            return []
        }

        guard hasRemindersAccess() else { return [] }
        guard let calendar = eventStore.defaultCalendarForNewReminders() else { return [] }

        let owner = UserDefaults.standard.string(forKey: "flutter.uid") ?? ""

        var createdReminders: [(EKReminder, String)] = [] // (reminder, actionItemId)

        for item in items {
            guard let actionItemId = item["id"] as? String,
                  let reminderTitle = item["description"] as? String else {
                continue
            }

            let dueDate = (item["due_at"] as? String).flatMap(Self.batchDueDate)

            let reminder = EKReminder(eventStore: eventStore)
            reminder.title = reminderTitle
            reminder.notes = "From Omi"
            reminder.calendar = calendar
            if !owner.isEmpty { reminder.url = Self.taskMarker(owner: owner, taskID: actionItemId) }

            Self.applyDueDate(dueDate, to: reminder)

            do {
                try eventStore.save(reminder, commit: false)
                createdReminders.append((reminder, actionItemId))
            } catch {
                continue
            }
        }

        guard !createdReminders.isEmpty else { return [] }

        do {
            try eventStore.commit()
        } catch {
            return []
        }

        // Build mappings with calendarItemIdentifier
        return createdReminders.map { reminder, actionItemId in
            [
                "actionItemId": actionItemId,
                "calendarItemIdentifier": reminder.calendarItemIdentifier
            ]
        }
    }

    /// Handle sync triggered from Flutter foreground FCM handler via MethodChannel.
    private func syncFromFCM(call: FlutterMethodCall, result: @escaping FlutterResult) {
        guard let args = call.arguments as? [String: Any],
              let itemsJson = args["items"] as? String else {
            result(FlutterError(code: "INVALID_ARGUMENTS", message: "Missing or invalid items payload", details: nil))
            return
        }
        result(syncBatchFromJSON(itemsJson))
    }

    // MARK: - Bidirectional Sync Methods

    /// Batch lookup reminder status by calendarItemIdentifier.
    /// Input: {"mappings": {"actionItemId": "calendarItemIdentifier", ...}}
    /// Output: {"actionItemId": {"exists": bool, "completed": bool, "title": str, ...}, ...}
    private func getRemindersStatus(call: FlutterMethodCall, result: @escaping FlutterResult) {
        guard let args = call.arguments as? [String: Any],
              let mappings = args["mappings"] as? [String: String] else {
            result(FlutterError(code: "INVALID_ARGUMENTS", message: "Missing mappings", details: nil))
            return
        }

        guard hasRemindersAccess() else {
            result(FlutterError(code: "PERMISSION_DENIED", message: "No reminders access", details: nil))
            return
        }

        var statuses: [String: [String: Any]] = [:]

        for (actionItemId, calendarItemId) in mappings {
            guard let calendarItem = eventStore.calendarItem(withIdentifier: calendarItemId),
                  let reminder = calendarItem as? EKReminder else {
                statuses[actionItemId] = ["exists": false]
                continue
            }

            var status: [String: Any] = [
                "exists": true,
                "completed": reminder.isCompleted,
                "title": reminder.title ?? "",
            ]

            if let completionDate = reminder.completionDate {
                status["completionDate"] = AppleRemindersService.iso8601DateFormatter.string(from: completionDate)
            }

            if let dueDateComponents = reminder.dueDateComponents,
               let dueDate = Calendar.current.date(from: dueDateComponents) {
                status["dueDate"] = AppleRemindersService.iso8601DateFormatter.string(from: dueDate)
            }

            if let lastModified = reminder.lastModifiedDate {
                status["lastModifiedDate"] = AppleRemindersService.iso8601DateFormatter.string(from: lastModified)
            }

            statuses[actionItemId] = status
        }

        result(statuses)
    }

    /// Update an existing reminder by calendarItemIdentifier.
    private func updateReminder(call: FlutterMethodCall, result: @escaping FlutterResult) {
        guard let args = call.arguments as? [String: Any],
              let calendarItemId = args["calendarItemIdentifier"] as? String else {
            result(FlutterError(code: "INVALID_ARGUMENTS", message: "Missing calendarItemIdentifier", details: nil))
            return
        }

        guard hasRemindersAccess() else {
            result(["success": false, "exists": false])
            return
        }

        guard let calendarItem = eventStore.calendarItem(withIdentifier: calendarItemId),
              let reminder = calendarItem as? EKReminder else {
            result(["success": false, "exists": false])
            return
        }

        if let title = args["title"] as? String {
            reminder.title = title
        }

        if let completed = args["completed"] as? Bool {
            reminder.isCompleted = completed
            if completed {
                reminder.completionDate = Date()
            }
        }

        let dueDate = (args["dueDate"] as? Int64).map { Date(timeIntervalSince1970: TimeInterval($0) / 1000.0) }
        if args["clearDueDate"] as? Bool == true { Self.clearDueDate(of: reminder) }
        Self.applyDueDate(dueDate, to: reminder)

        do {
            try eventStore.save(reminder, commit: true)
            result(["success": true, "exists": true])
        } catch {
            result(["success": false, "exists": true])
        }
    }

    /// Delete a reminder by calendarItemIdentifier. Idempotent.
    private func deleteReminder(call: FlutterMethodCall, result: @escaping FlutterResult) {
        guard let args = call.arguments as? [String: Any],
              let calendarItemId = args["calendarItemIdentifier"] as? String else {
            result(FlutterError(code: "INVALID_ARGUMENTS", message: "Missing calendarItemIdentifier", details: nil))
            return
        }

        guard hasRemindersAccess() else {
            result(["success": false, "existed": false])
            return
        }

        guard let calendarItem = eventStore.calendarItem(withIdentifier: calendarItemId),
              let reminder = calendarItem as? EKReminder else {
            // Already gone — idempotent success
            result(["success": true, "existed": false])
            return
        }

        do {
            try eventStore.remove(reminder, commit: true)
            result(["success": true, "existed": true])
        } catch {
            result(["success": false, "existed": true])
        }
    }

    // MARK: - Permission Methods

    private func hasRemindersPermission(result: @escaping FlutterResult) {
        result(hasRemindersAccess())
    }

    private func requestRemindersPermission(result: @escaping FlutterResult) {
        if hasRemindersAccess() {
            result(true)
            return
        }

        let status = EKEventStore.authorizationStatus(for: .reminder)
        if status == .denied || status == .restricted {
            result(false)
            return
        }

        Task {
            do {
                var granted: Bool
                if #available(iOS 17.0, *) {
                    granted = try await eventStore.requestFullAccessToReminders()
                } else {
                    granted = try await eventStore.requestAccess(to: .reminder)
                }
                DispatchQueue.main.async { result(granted) }
            } catch {
                DispatchQueue.main.async { result(false) }
            }
        }
    }

    // MARK: - Single Reminder CRUD

    /// The task marker is saved with the reminder, so a missing server receipt
    /// or an EventKit identifier change cannot make a retry create a second one.
    private func exportTaskReminder(call: FlutterMethodCall, result: @escaping FlutterResult) {
        guard let args = call.arguments as? [String: Any],
              let owner = args["ownerUid"] as? String, !owner.isEmpty,
              let taskID = args["actionItemId"] as? String, !taskID.isEmpty,
              owner == UserDefaults.standard.string(forKey: "flutter.uid"),
              hasRemindersAccess() else {
            result(FlutterError(code: "EXPORT_UNAVAILABLE", message: "Task reminder export is unavailable", details: nil))
            return
        }

        guard let marker = Self.taskMarker(owner: owner, taskID: taskID) else {
            result(FlutterError(code: "EXPORT_UNAVAILABLE", message: "Invalid task reminder identity", details: nil))
            return
        }
        if pendingTaskExports[marker] != nil {
            pendingTaskExports[marker]?.waiters.append(result)
            return
        }
        let lookupInProgress = !pendingTaskExports.isEmpty
        pendingTaskExports[marker] = PendingTaskExport(owner: owner, call: call, waiters: [result])
        guard !lookupInProgress else { return }

        // Concurrent exports share a lookup across readable lists, including
        // completed reminders and reminders moved out of the original list.
        let predicate = eventStore.predicateForReminders(in: nil)
        eventStore.fetchReminders(matching: predicate) { reminders in
            let existing = reminders?.reduce(into: [URL: EKReminder]()) { index, reminder in
                guard let url = reminder.url, url.scheme == "omi-reminder", url.host == "task" else { return }
                if index[url] == nil {
                    index[url] = reminder
                }
            }
            DispatchQueue.main.async {
                let exports = self.pendingTaskExports
                self.pendingTaskExports.removeAll()
                for (marker, export) in exports {
                    let finish: FlutterResult = { receipt in export.waiters.forEach { $0(receipt) } }
                    guard let existing,
                          export.owner == UserDefaults.standard.string(forKey: "flutter.uid"),
                          self.hasRemindersAccess() else {
                        finish(FlutterError(code: "EXPORT_UNAVAILABLE", message: "Task reminder lookup is unavailable", details: nil))
                        continue
                    }
                    if let reminder = existing[marker] {
                        // A retry may find a pre-alarm export. Keep edits made in Reminders
                        // and only save when the current due time needs an alert.
                        let args = export.call.arguments as? [String: Any]
                        do {
                            if args?["completed"] as? Bool != true, Self.restoreDueAlarm(on: reminder) {
                                try self.eventStore.save(reminder, commit: true)
                            }
                            finish(reminder.calendarItemIdentifier)
                        } catch {
                            finish(FlutterError(code: "SAVE_FAILED", message: "Could not restore reminder alert", details: nil))
                        }
                    } else {
                        self.addReminder(call: export.call, marker: marker, result: finish)
                    }
                }
            }
        }
    }

    private func addReminder(
        call: FlutterMethodCall,
        marker: URL? = nil,
        result: @escaping FlutterResult
    ) {
        guard let args = call.arguments as? [String: Any] else {
            result(FlutterError(code: "INVALID_ARGUMENTS", message: "Invalid arguments", details: nil))
            return
        }

        guard let title = args["title"] as? String else {
            result(FlutterError(code: "MISSING_TITLE", message: "Title is required", details: nil))
            return
        }

        let notes = args["notes"] as? String
        let listName = args["listName"] as? String
        let completed = args["completed"] as? Bool ?? false
        let dueDate = (args["dueDate"] as? Int64).map { Date(timeIntervalSince1970: TimeInterval($0) / 1000.0) }

        guard hasRemindersAccess() else {
            result(FlutterError(code: "PERMISSION_DENIED", message: "Reminders permission not granted", details: nil))
            return
        }

        // Never auto-create a list: title matching ("Reminders") fails on
        // non-English systems (e.g. "提醒事项") and used to spawn one list per task.
        var targetCalendar: EKCalendar?
        if let name = listName, !name.isEmpty {
            targetCalendar = eventStore.calendars(for: .reminder).first { $0.title == name }
        }
        if targetCalendar == nil {
            targetCalendar = eventStore.defaultCalendarForNewReminders()
        }

        guard let calendar = targetCalendar else {
            result(FlutterError(code: "NO_CALENDAR", message: "No reminders calendar available", details: nil))
            return
        }

        let reminder = EKReminder(eventStore: eventStore)
        reminder.title = title
        reminder.notes = notes
        reminder.url = marker
        reminder.calendar = calendar
        if completed {
            reminder.isCompleted = true
            reminder.completionDate = Date()
        }

        Self.applyDueDate(dueDate, to: reminder)

        do {
            try eventStore.save(reminder, commit: true)
            // Return the calendarItemIdentifier for storage
            result(reminder.calendarItemIdentifier)
        } catch {
            result(FlutterError(code: "SAVE_FAILED", message: "Failed to save reminder: \(error.localizedDescription)", details: nil))
        }
    }

    private func getReminders(call: FlutterMethodCall, result: @escaping FlutterResult) {
        guard let args = call.arguments as? [String: Any] else {
            result(FlutterError(code: "INVALID_ARGUMENTS", message: "Invalid arguments", details: nil))
            return
        }

        let listName = args["listName"] as? String

        guard hasRemindersAccess() else {
            result([])
            return
        }

        var targetCalendar: EKCalendar?
        if let name = listName, !name.isEmpty {
            targetCalendar = eventStore.calendars(for: .reminder).first { $0.title == name }
        }
        if targetCalendar == nil {
            targetCalendar = eventStore.defaultCalendarForNewReminders()
        }
        guard let calendar = targetCalendar else {
            result([])
            return
        }

        let predicate = eventStore.predicateForReminders(in: [calendar])

        eventStore.fetchReminders(matching: predicate) { reminders in
            DispatchQueue.main.async {
                let reminderTitles = reminders?.compactMap { $0.title } ?? []
                result(reminderTitles)
            }
        }
    }

    private func completeReminder(call: FlutterMethodCall, result: @escaping FlutterResult) {
        guard let args = call.arguments as? [String: Any] else {
            result(FlutterError(code: "INVALID_ARGUMENTS", message: "Invalid arguments", details: nil))
            return
        }

        guard let title = args["title"] as? String else {
            result(FlutterError(code: "MISSING_TITLE", message: "Title is required", details: nil))
            return
        }

        let listName = args["listName"] as? String

        guard hasRemindersAccess() else {
            result(false)
            return
        }

        var targetCalendar: EKCalendar?
        if let name = listName, !name.isEmpty {
            targetCalendar = eventStore.calendars(for: .reminder).first { $0.title == name }
        }
        if targetCalendar == nil {
            targetCalendar = eventStore.defaultCalendarForNewReminders()
        }
        guard let calendar = targetCalendar else {
            result(false)
            return
        }

        let predicate = eventStore.predicateForReminders(in: [calendar])

        eventStore.fetchReminders(matching: predicate) { reminders in
            DispatchQueue.main.async {
                guard let targetReminder = reminders?.first(where: { $0.title == title && !$0.isCompleted }) else {
                    result(false)
                    return
                }

                targetReminder.isCompleted = true
                Self.applyDueDate(nil, to: targetReminder)

                do {
                    try self.eventStore.save(targetReminder, commit: true)
                    result(true)
                } catch {
                    result(false)
                }
            }
        }
    }
}
