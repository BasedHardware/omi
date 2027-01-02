//
//  SpeakerLabelFormatter.swift — what a transcript speaker is called, everywhere.
//
//  One speaker used to have up to four names depending on where you looked: "Speaker 1" in the
//  bubble, "SPEAKER_01" in the Participants line, "Speaker SPEAKER_01" in the copied transcript, and
//  "Speaker 1" again (ignoring a named person) from the row menu's copy. A label that could not be
//  parsed became "Speaker 0".
//
//  Numbering is 1-based to match mobile (`TranscriptSegment.getDisplaySpeakerId`), so the same
//  conversation shows the same speaker number on every client.
//

import Foundation
import OmiSupport

struct SpeakerLabelFormatter {
  /// Resolves `personId` to a display name.
  let names: [String: String]

  init(people: [Person]) {
    names = Dictionary(lastWriteWins: people.map { ($0.id, $0.name) })
  }

  init(names: [String: String]) {
    self.names = names
  }

  /// "You", the person's name, or "Speaker N" (1-based). Speech placed with no voice is "Speaker".
  func label(isUser: Bool, personId: String?, speakerId: Int) -> String {
    if isUser { return "You" }
    if let personId, let name = names[personId], !name.isEmpty { return name }
    return Self.anonymousLabel(speakerId: speakerId)
  }

  func label(for segment: TranscriptSegment) -> String {
    if segment.isUnplacedSpeech, !hasName(segment) { return Self.anonymousLabel(for: segment) }
    return label(isUser: segment.isUser, personId: segment.personId, speakerId: segment.speakerId)
  }

  private func hasName(_ segment: TranscriptSegment) -> Bool {
    if segment.isUser { return true }
    guard let personId = segment.personId, let name = names[personId] else { return false }
    return !name.isEmpty
  }

  /// What the segment's speaker is called before anyone names them.
  static func anonymousLabel(for segment: TranscriptSegment) -> String {
    segment.isUnplacedSpeech ? "Speaker" : anonymousLabel(speakerId: segment.speakerId)
  }

  /// The avatar's character before anyone names the speaker: their number, or "?" when no voice was placed.
  static func anonymousInitial(for segment: TranscriptSegment) -> String {
    segment.isUnplacedSpeech ? "?" : String(displayNumber(speakerId: segment.speakerId))
  }

  /// "Speaker N" for a raw diarization index. 1-based, matching mobile.
  static func anonymousLabel(speakerId: Int) -> String {
    "Speaker \(displayNumber(speakerId: speakerId))"
  }

  /// The number shown in avatars and labels for a raw diarization index.
  static func displayNumber(speakerId: Int) -> Int {
    max(0, speakerId) + 1
  }

  /// Distinct participants in order of first appearance. Unnamed speech placed with no voice is nobody
  /// in particular, so it is not one of them.
  func participants(in segments: [TranscriptSegment]) -> [String] {
    var seen = Set<String>()
    var ordered: [String] = []
    for segment in segments where !segment.isUnplacedSpeech || hasName(segment) {
      let name = label(for: segment)
      if seen.insert(name).inserted { ordered.append(name) }
    }
    return ordered
  }

  /// The plain-text transcript every copy action produces: "Name: text", blank line between turns.
  func transcript(_ segments: [TranscriptSegment]) -> String {
    segments
      .filter { !$0.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
      .map { "\(label(for: $0)): \($0.text)" }
      .joined(separator: "\n\n")
  }
}

extension TranscriptSegment {
  /// Speech the server could not place with any voice. Each stretch gets a label of its own, so the
  /// label says nothing about who spoke (`TranscriptSegment.isUnplacedSpeech` on mobile).
  var isUnplacedSpeech: Bool { speaker?.hasPrefix("BATCH_UNASSIGNED_") ?? false }
}
