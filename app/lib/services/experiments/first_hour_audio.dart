// Read-only first-hour measurements from the account's durable iPhone recording ledger.
// Only session and timing evidence crosses the worker boundary. No audio files are opened.
import 'dart:io';

import 'package:path_provider/path_provider.dart';
import 'package:sqlite3/sqlite3.dart' show SqliteException;

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/capture/capture_coordinator.dart';
import 'package:omi/services/experiments/first_hour.dart';
import 'package:omi/services/wals/wal_sqlite_index.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/utils/off_ui_isolate.dart';

typedef FirstHourMeasurement = ({Duration progress, DateTime? returnedAt});

abstract final class FirstHourAudio {
  /// Supply the paired device captured at assignment and current account's Home page.
  /// A missing or retired SQLite ledger is unknown, never a reset to zero.
  static Future<FirstHourMeasurement?> read({
    required String uid,
    required String deviceId,
    required DateTime assignedAt,
    required DateTime? startedAt,
    required DateTime now,
    Iterable<ServerConversation> conversations = const [],
  }) async {
    if (uid.isEmpty || deviceId.isEmpty || deviceId == 'phone' || deviceId == 'phone-mic') return null;
    final speech = <String, DateTime>{};
    if (now.difference(assignedAt) >= FirstHour.day) {
      for (final conversation in conversations.take(32)) {
        final start = conversation.startedAt;
        if (start == null ||
            start.isAfter(now) ||
            conversation.id.isEmpty ||
            conversation.deleted ||
            conversation.isMergedDonor ||
            conversation.isFoldedNoise ||
            (conversation.source != ConversationSource.omi && conversation.source != ConversationSource.sdcard)) {
          continue;
        }
        if (conversation.hasOwnerSpeech == true ||
            (conversation.homeListTranscriptEvidence?.durationSeconds ?? 0) > 0 ||
            conversation.transcriptSegments.take(128).any((segment) => segment.text.trim().isNotEmpty)) {
          speech[conversation.id] = start;
        }
      }
    }
    final path = walSqlitePath((await getApplicationDocumentsDirectory()).path);
    if (!await File(path).exists()) return null;
    try {
      return await _read(path, uid, deviceId, assignedAt, startedAt, now, speech);
    } on SqliteException {
      return null;
    }
  }

  static Future<FirstHourMeasurement?> _read(String path, String uid, String deviceId, DateTime assignedAt,
          DateTime? startedAt, DateTime now, Map<String, DateTime> speech) =>
      offUiIsolate(() {
        final store = WalSqliteStore.openReader(path);
        try {
          if (!store.authoritative) return null;
          final rows = store.recordedInWindow(uid,
              from: assignedAt.millisecondsSinceEpoch ~/ 1000,
              until: assignedAt.add(FirstHour.day * 2).millisecondsSinceEpoch ~/ 1000 + 1);
          if (!store.authoritative) return null;
          final spans = <FirstHourSpan>[];
          final starts = <String, DateTime>{};
          final spoken = <String>{};
          for (final row in rows) {
            if (row['owner_uid'] != uid ||
                row['storage'] != 'disk' ||
                row['status'] == 'corrupted' ||
                row['clock_run'] != null ||
                row['playback_copy'] == true ||
                row['recovered_orphan'] == true ||
                row['mic_epoch'] != null ||
                (row['device_type'] != null && row['device_type'] != 'omi') ||
                (row['live_device_id'] ?? row['device']) != deviceId) {
              continue;
            }
            final seconds = row['seconds'];
            final timer = row['timer_start'];
            final frames = row['total_frames'];
            if (timer is! int || seconds is! int || seconds <= 0 || frames is! int || frames <= 0) continue;
            final start = DateTime.fromMillisecondsSinceEpoch(timer * 1000, isUtc: true);
            if (start.isAfter(now)) continue;
            if (startedAt != null && start.isBefore(assignedAt.add(FirstHour.day))) {
              spans.add((
                start: start,
                end: start.add(Duration(seconds: seconds)),
                device: DeviceType.omi,
                source: CaptureSource.pendant,
                sample: false
              ));
            }
            final session = row['recording_session_id'];
            final conversation = row['conversation_id'];
            final key = session is String && session.isNotEmpty
                ? 'session:$session'
                : conversation is String && conversation.isNotEmpty
                    ? 'conversation:$conversation'
                    : null;
            if (key == null) continue;
            final original = speech[conversation];
            final earliest = original != null && original.isBefore(start) ? original : start;
            if (!starts.containsKey(key) || earliest.isBefore(starts[key]!)) starts[key] = earliest;
            if (original != null || row['speech_detected_no_text'] == true) spoken.add(key);
          }
          DateTime? returnedAt;
          for (final key in spoken) {
            final start = starts[key]!;
            if (FirstHour.countsAsReturn(
                    assignedAt: assignedAt,
                    sessionStartedAt: start,
                    source: CaptureSource.pendant,
                    device: DeviceType.omi,
                    hasSpeech: true) &&
                (returnedAt == null || start.isBefore(returnedAt))) {
              returnedAt = start;
            }
          }
          return (
            progress: FirstHour.progress(assignedAt: assignedAt, startedAt: startedAt, now: now, spans: spans),
            returnedAt: returnedAt
          );
        } finally {
          store.dispose();
        }
      }, size: 1, threshold: 0, debugName: 'first_hour_audio');
}
