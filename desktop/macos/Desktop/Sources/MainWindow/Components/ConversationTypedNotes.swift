import OmiTheme
import SwiftUI

/// Notes the user typed while this conversation was recording. They live only in
/// this Mac's database, so a conversation recorded elsewhere shows nothing here.
struct ConversationTypedNotes: View {
  let conversationID: String
  @State private var notes: [LiveNoteRecord] = []

  var body: some View {
    // The group stays mounted while empty so its load still runs.
    VStack(alignment: .leading, spacing: 0) {
      if !notes.isEmpty { ConversationTypedNotesList(notes: notes).padding(.top, OmiSpacing.xxl) }
    }
    .task(id: conversationID) {
      notes = (try? await NoteStorage.shared.getTypedNotes(conversationID: conversationID)) ?? []
    }
  }
}

struct ConversationTypedNotesList: View {
  let notes: [LiveNoteRecord]

  var body: some View {
    VStack(alignment: .leading, spacing: OmiSpacing.sm) {
      DetailSectionHeader(title: "Your Notes", systemImage: "note.text", count: notes.count)
      ForEach(notes) { note in
        HStack(alignment: .firstTextBaseline, spacing: OmiSpacing.md) {
          Text(note.timestamp, style: .time)
            .scaledFont(size: OmiType.caption)
            .monospacedDigit()
            .foregroundColor(Ink.secondary)
          Text(note.text)
            .scaledFont(size: OmiType.body)
            .foregroundColor(Ink.primary)
            .fixedSize(horizontal: false, vertical: true)
        }
      }
    }
  }
}
