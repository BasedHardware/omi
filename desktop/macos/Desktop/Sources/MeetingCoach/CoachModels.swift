import Foundation
import GRDB

// Owns the private coach's identity and persisted record types.
// The coach runs only under its own bundle identifier and never shares main Omi records.

enum PrivateCoachIdentity {
  static let bundleIdentifier = "com.omi.omi-coach"

  static func isPrivateCoach(bundleIdentifier: String?) -> Bool {
    bundleIdentifier == Self.bundleIdentifier
  }
}

enum CoachSessionStyle: String, Codable, CaseIterable, Sendable {
  case meeting
  case interview

  var title: String {
    switch self {
    case .meeting: "Meeting"
    case .interview: "Interview"
    }
  }
}

/// Audio source of a committed turn. The system tap carries whatever the Mac plays,
/// so it names a channel, never a person.
enum CoachChannel: String, Codable, CaseIterable, Sendable {
  case microphone
  case system

  var title: String {
    switch self {
    case .microphone: "Microphone"
    case .system: "System audio"
    }
  }
}

enum CoachMeetingState: String, Codable, Sendable {
  case active
  case ended
  /// Reopened after a crash or forced quit. Never an upload job.
  case interrupted
}

enum CoachExtractionState: String, Codable, Sendable {
  case notProcessed
  case processed
  case failed
}

enum CoachSegmentKind: String, Codable, Sendable {
  case speech
  /// A window the recognizer failed on. Shown so a lost turn is visible.
  case gap
}

enum CoachSourceKind: String, Codable, Sendable {
  case meeting
  case chat
}

enum CoachCandidateState: String, Codable, Sendable {
  case pending
  case accepted
  case dismissed
}

enum CoachChatRole: String, Codable, Sendable {
  case user
  case assistant
}

struct CoachMeeting: Codable, FetchableRecord, PersistableRecord, Identifiable, Equatable, Sendable {
  static let databaseTableName = "meeting"

  var id: String
  var title: String
  var style: CoachSessionStyle
  var goal: String
  var examples: String
  var startedAt: Date
  var endedAt: Date?
  var state: CoachMeetingState
  var usesMicrophone: Bool
  var usesSystemAudio: Bool
  var extractionCursor: Int
  var extraction: CoachExtractionState
}

struct CoachSegment: Codable, FetchableRecord, PersistableRecord, Identifiable, Equatable, Sendable {
  static let databaseTableName = "segment"

  var id: String
  var meetingId: String
  var seq: Int
  var channel: CoachChannel
  var startOffset: Double
  var endOffset: Double
  var text: String
  var kind: CoachSegmentKind
  var committedAt: Date
}

struct CoachCandidate: Codable, FetchableRecord, PersistableRecord, Identifiable, Equatable, Sendable {
  static let databaseTableName = "candidate"

  var id: String
  /// Stable dedup scope: `meeting:<id>` or `chat:<app bundle id>`.
  var sourceKey: String
  var sourceKind: CoachSourceKind
  var meetingId: String?
  /// Segment ID for meetings; capture ID for chat windows.
  var evidenceId: String
  var sourceLabel: String
  var quote: String
  var title: String
  var owner: String
  /// Local calendar day, `yyyy-MM-dd`.
  var dueDate: String?
  var fingerprint: String
  var state: CoachCandidateState
  var taskId: String?
  var capturedAt: Date
  var createdAt: Date
}

struct CoachTask: Codable, FetchableRecord, PersistableRecord, Identifiable, Equatable, Sendable {
  static let databaseTableName = "task"

  var id: String
  var title: String
  var owner: String
  var dueDate: String?
  var completedAt: Date?
  var createdAt: Date
  var updatedAt: Date
  var revision: Int
  var sourceKind: CoachSourceKind?
  var meetingId: String?
  var evidenceId: String?
  var sourceLabel: String?
  var sourceQuote: String?
  var sourceCapturedAt: Date?
  var sourceRemoved: Bool
}

struct CoachChatMessage: Codable, FetchableRecord, PersistableRecord, Identifiable, Equatable, Sendable {
  static let databaseTableName = "chatMessage"

  var id: String
  var role: CoachChatRole
  var text: String
  /// Evidence and task IDs cited by an answer, newline-separated.
  var citations: String
  var createdAt: Date

  var citationIDs: [String] { citations.split(separator: "\n").map(String.init) }
}

enum CoachText {
  /// Lowercased words of letters and digits. Used for dedup fingerprints and
  /// quote verification, so OCR punctuation and spacing noise cannot split a commitment.
  static func normalized(_ text: String) -> String {
    words(text).joined(separator: " ")
  }

  static func words(_ text: String) -> [String] {
    text.lowercased()
      .split(whereSeparator: { !($0.isLetter || $0.isNumber) })
      .map(String.init)
  }

  /// Word-set overlap, for offering Link to Existing Task.
  static func similarity(_ lhs: String, _ rhs: String) -> Double {
    let a = Set(words(lhs))
    let b = Set(words(rhs))
    guard !a.isEmpty, !b.isEmpty else { return 0 }
    return Double(a.intersection(b).count) / Double(a.union(b).count)
  }
}

enum CoachDay {
  static func string(from date: Date, calendar: Calendar = .current) -> String {
    let parts = calendar.dateComponents([.year, .month, .day], from: date)
    return String(format: "%04d-%02d-%02d", parts.year ?? 0, parts.month ?? 0, parts.day ?? 0)
  }

  static func date(from day: String, calendar: Calendar = .current) -> Date? {
    let parts = day.split(separator: "-").compactMap { Int($0) }
    guard parts.count == 3 else { return nil }
    let date = calendar.date(from: DateComponents(year: parts[0], month: parts[1], day: parts[2]))
    guard let date, string(from: date, calendar: calendar) == day else { return nil }
    return date
  }
}
