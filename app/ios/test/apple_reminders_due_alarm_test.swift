import EventKit
import Foundation

// Stub only the Flutter channel. The service operates on real, unsaved EventKit objects.
struct FlutterMethodCall {
    let method: String
    let arguments: Any?
}
typealias FlutterResult = (Any?) -> Void
let FlutterMethodNotImplemented = NSObject()
struct FlutterError {
    let code: String
    let message: String
    let details: Any?
}

@main
struct AppleRemindersDueAlarmTest {
    static func main() {
        let parse = AppleRemindersService.batchDueDate
        let utc = parse("2030-01-02T05:02:00Z")!
        precondition(parse("2030-01-02T00:02:00.500000-05:00") == utc.addingTimeInterval(0.5))
        precondition(parse("") == nil)

        let store = EKEventStore()
        let reminder = EKReminder(eventStore: store)
        let due = Calendar.current.date(from: DateComponents(year: 2030, month: 1, day: 2, hour: 0, minute: 2))!
        let moved = due.addingTimeInterval(3600)
        let apply = AppleRemindersService.applyDueDate

        apply(nil, reminder)
        precondition(reminder.dueDateComponents == nil && !reminder.hasAlarms)

        apply(due, reminder)
        precondition(Calendar.current.date(from: reminder.dueDateComponents!) == due)
        precondition(reminder.startDateComponents?.date == due)
        precondition(reminder.alarms?.map(\.absoluteDate) == [due])

        // A lost export receipt can leave a legacy reminder with a date but no alarm.
        reminder.alarms = nil
        reminder.startDateComponents = nil
        precondition(AppleRemindersService.restoreDueAlarm(on: reminder))
        precondition(reminder.startDateComponents?.date == due)
        precondition(!AppleRemindersService.restoreDueAlarm(on: reminder))
        precondition(reminder.alarms?.map(\.absoluteDate) == [due])

        reminder.addAlarm(EKAlarm(relativeOffset: -600))
        apply(moved, reminder)
        apply(moved, reminder)
        precondition(Calendar.current.date(from: reminder.dueDateComponents!) == moved)
        precondition(reminder.startDateComponents?.date == moved)
        precondition(reminder.alarms?.compactMap(\.absoluteDate) == [moved])
        precondition(reminder.alarms?.contains { $0.relativeOffset == -600 } == true)

        reminder.isCompleted = true
        apply(nil, reminder)
        precondition(!reminder.hasAlarms && Calendar.current.date(from: reminder.dueDateComponents!) == moved)
        precondition(!AppleRemindersService.restoreDueAlarm(on: reminder))
        apply(due, reminder)
        precondition(!reminder.hasAlarms && Calendar.current.date(from: reminder.dueDateComponents!) == due)

        reminder.isCompleted = false
        apply(nil, reminder)
        apply(nil, reminder)
        precondition(reminder.alarms?.map(\.absoluteDate) == [due])

        reminder.startDateComponents = DateComponents(year: 2030, month: 1, day: 1, hour: 12)
        let start = reminder.startDateComponents
        apply(moved, reminder)
        precondition(reminder.startDateComponents == start)

        // The person's own start date and relative alert survive a cleared due date.
        AppleRemindersService.clearDueDate(of: reminder)
        apply(nil, reminder)
        precondition(reminder.dueDateComponents == nil && reminder.startDateComponents == start)
        precondition(!reminder.hasAlarms)

        let dated = EKReminder(eventStore: store)
        apply(due, dated)
        dated.addAlarm(EKAlarm(relativeOffset: -600))
        AppleRemindersService.clearDueDate(of: dated)
        apply(nil, dated)
        precondition(dated.dueDateComponents == nil && dated.startDateComponents == nil)
        precondition(dated.alarms?.map(\.relativeOffset) == [-600] && dated.alarms?.first?.absoluteDate == nil)

        let marker = AppleRemindersService.taskMarker(owner: "alice", taskID: "task")
        precondition(marker == AppleRemindersService.taskMarker(owner: "alice", taskID: "task"))
        precondition(marker != AppleRemindersService.taskMarker(owner: "bob", taskID: "task"))

        let allDay = EKReminder(eventStore: store)
        allDay.dueDateComponents = DateComponents(year: 2030, month: 1, day: 2)
        apply(nil, allDay)
        precondition(!allDay.hasAlarms)
    }
}
