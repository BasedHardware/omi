@preconcurrency import GRDB

func addingSpeakerLabelSourceMigration(_ original: DatabaseMigrator) -> DatabaseMigrator {
  var migrator = original
  migrator.registerMigration("v20261022_speaker_label_source") { db in
    try db.alter(table: "transcription_segments") { t in t.add(column: "speakerLabelSource", .text) }
  }
  return migrator
}
