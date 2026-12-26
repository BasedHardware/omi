import 'dart:io';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/playback/local_conversation_audio.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/waiting_audio_file.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_cold_history.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Where the conversation player looks for the phone's own recordings of a conversation.
/// Replaceable so widget tests and visual audits never touch the real ledger.
abstract final class LocalPlayback {
  /// Kill switch: only an explicit `true` turns local playback off; unknown keeps it on.
  static const offFlag = 'local_conversation_playback_off';

  static Future<LocalConversationAudio> Function(ServerConversation conversation) find = findInLedger;

  /// Keeps retention from deleting the files being played until [release].
  static void Function(Iterable<String> walIds) lease = (ids) => _ledger()?.leasePlayback(ids);
  static void Function(Iterable<String> walIds) release = (ids) => _ledger()?.releasePlayback(ids);

  static LocalWalSyncImpl? _ledger() {
    try {
      return ServiceManager.instance().wal.getSyncs().phone;
    } catch (_) {
      return null;
    }
  }

  /// Cold history rows that could hold [conversation]'s audio (stamped with it,
  /// or overlapping its window with [LocalConversationAudio.windowSlackSeconds]).
  static Future<List<Wal>> coldCandidates(LocalWalSyncImpl ledger, ServerConversation conversation, String uid,
      {void Function(WalColdPage)? onPage}) {
    if (!ledger.hasColdHistory) return Future.value(const []);
    final start = (conversation.startedAt ?? conversation.createdAt).millisecondsSinceEpoch ~/ 1000;
    final finished = conversation.finishedAt;
    final segments = conversation.transcriptSegments;
    final lastEnd = segments.isEmpty ? 0.0 : segments.map((s) => s.end).reduce((a, b) => a > b ? a : b);
    final end = finished != null ? finished.millisecondsSinceEpoch ~/ 1000 : start + lastEnd.ceil();
    const slack = LocalConversationAudio.windowSlackSeconds;
    final window = LocalConversationAudio.playbackWindow(conversation);
    return ledger.coldPlaybackCandidates(conversation.id, uid,
        startSeconds: start - slack, endSeconds: end + slack, window: window, onPage: onPage);
  }

  /// The signed-in account's ledger rows, matched by [LocalConversationAudio.match]. A matched file
  /// that is gone from disk (deleted, cleared by the OS) makes the match partial: the server plays.
  static Future<LocalConversationAudio> findInLedger(ServerConversation conversation) async {
    try {
      if (AnalyticsManager().isBooleanFeatureEnabledCached(offFlag)) return LocalConversationAudio.none;
      final uid = SharedPreferencesUtil().uid;
      if (uid.isEmpty) return LocalConversationAudio.none;
      final ledger = ServiceManager.instance().wal.getSyncs().phone;
      final wals = await ledger.getAllWals();
      // One pass over the warm ledger; a cold retry reuses its candidates instead of rescanning it.
      final warm = LocalConversationAudio.candidates(conversation, wals, ownerUid: uid);
      var audio = LocalConversationAudio.matchCandidates(conversation, warm);
      if (audio.coverage != LocalAudioCoverage.full) {
        // Older audio can sit outside the ledger's RAM working set: wal_index.sqlite still knows it (SCA-6336).
        final cold = await coldCandidates(ledger, conversation, uid);
        if (cold.isNotEmpty) {
          audio = LocalConversationAudio.matchCandidates(conversation, [...warm, ...cold]);
        }
      }
      if (SharedPreferencesUtil().uid != uid) return LocalConversationAudio.none;
      if (audio.coverage != LocalAudioCoverage.full) return audio;
      for (final part in audio.parts) {
        final path = await Wal.getFilePath(part.wal.filePath);
        if (path == null || WaitingAudioFile.waits(path) || !await File(path).exists()) {
          return LocalConversationAudio.partialMissingFile;
        }
      }
      return SharedPreferencesUtil().uid == uid ? audio : LocalConversationAudio.none;
    } catch (_) {
      // Local playback is an optimisation: any failure leaves the server path exactly as before.
      return LocalConversationAudio.none;
    }
  }
}
