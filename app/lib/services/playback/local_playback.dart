import 'dart:io';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/playback/local_conversation_audio.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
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

  /// The signed-in account's ledger rows, matched by [LocalConversationAudio.match]. A matched file
  /// that is gone from disk (deleted, cleared by the OS) makes the match partial: the server plays.
  static Future<LocalConversationAudio> findInLedger(ServerConversation conversation) async {
    try {
      if (AnalyticsManager().isBooleanFeatureEnabledCached(offFlag)) return LocalConversationAudio.none;
      final uid = SharedPreferencesUtil().uid;
      if (uid.isEmpty) return LocalConversationAudio.none;
      final wals = await ServiceManager.instance().wal.getSyncs().phone.getAllWals();
      final audio = LocalConversationAudio.match(conversation, wals, ownerUid: uid);
      if (audio.coverage != LocalAudioCoverage.full) return audio;
      for (final part in audio.parts) {
        final path = await Wal.getFilePath(part.wal.filePath);
        if (path == null || !await File(path).exists()) return LocalConversationAudio.partialMissingFile;
      }
      return audio;
    } catch (_) {
      // Local playback is an optimisation: any failure leaves the server path exactly as before.
      return LocalConversationAudio.none;
    }
  }
}
