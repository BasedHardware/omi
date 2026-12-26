import 'dart:math' as math;

import 'package:clock/clock.dart';

import 'package:omi/backend/http/api/audio.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/providers/transcription_pending_conversations.dart';
import 'package:omi/services/playback/local_conversation_audio.dart';
import 'package:omi/services/playback/local_playback.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart' show walTimerStartPlausible;

/// Whether the player's place says "Audio for this recording isn't available. Your transcript is
/// safe." (`mobile-retention-tuning` payload key `audio_unavailable_line`, 0 by default).
///
/// The line makes two claims, so both need evidence: the words are complete and no sound can still
/// arrive. Anything missing, unknown or unreadable keeps the bar as it is without the line.
/// Conditions and what stays without a line: app/docs/audio-unavailable-line.md.
abstract final class AudioUnavailableLine {
  /// Uploads, transcription and the server's audio repair all finish well inside this.
  static const settleAfter = Duration(hours: 24);

  /// A longer stretch without words may be words that are missing: with no sound, nobody can tell.
  /// Equal to the silence that ends a conversation by default.
  static const longestSilence = Duration(minutes: 2);

  static bool get enabled => RetentionKnob.audioUnavailableLine.value == 1;

  /// True when this phone (and the pendant files it has listed) holds nothing that could be the
  /// conversation's sound. Replaceable so widget tests never touch the real ledger.
  static Future<bool> Function(ServerConversation conversation) phoneHoldsNothing = ledgerHoldsNothing;

  /// The part of the rule the conversation alone answers. Read again on every build, so a newer
  /// copy that no longer qualifies takes the line away at once.
  static bool qualifies(ServerConversation conversation) =>
      enabled && transcriptIsComplete(conversation) && soundIsSettled(conversation, clock.now());

  /// The whole rule. [answer] is the server's `/urls` answer when the player already has one;
  /// otherwise the server is asked, last, and only for a conversation that passed the rest.
  static Future<bool> applies(
    ServerConversation conversation, {
    AudioUrlsResponse? answer,
    Future<ApiResult<AudioUrlsResponse>> Function(String conversationId) fetch = getConversationAudioSignedUrls,
  }) async {
    if (!qualifies(conversation)) return false;
    // Files are listed: only the player's own failed attempt says whether they are gone.
    if (answer == null && conversation.hasAudio()) return false;
    try {
      if (!await phoneHoldsNothing(conversation)) return false;
      if (answer != null) return serverHasNoSound(answer);
      return switch (await fetch(conversation.id)) {
        ApiSuccess<AudioUrlsResponse>(:final data) => serverHasNoSound(data),
        ApiFailure<AudioUrlsResponse>() => false,
      };
    } catch (_) {
      return false;
    }
  }

  static bool transcriptIsComplete(ServerConversation conversation) {
    if (conversation.captureCoverage != 'mapped' || conversation.transcriptPartial) return false;
    if (conversation.transcriptCarried) return false;
    return !_hasLongSilence(conversation);
  }

  static bool _hasLongSilence(ServerConversation conversation) {
    final started = conversation.startedAt, finished = conversation.finishedAt;
    if (started == null || finished == null) return true;
    final lines = conversation.transcriptSegments.where((s) => s.text.trim().isNotEmpty).toList()
      ..sort((a, b) => a.start.compareTo(b.start));
    if (lines.isEmpty) return true;
    final limit = longestSilence.inSeconds;
    var heard = 0.0;
    for (final line in lines) {
      if (line.start - heard > limit) return true;
      heard = math.max(heard, line.end);
    }
    return finished.difference(started).inMilliseconds / 1000 - heard > limit;
  }

  static bool soundIsSettled(ServerConversation conversation, DateTime now) {
    // Not saving sound, or keeping it on the phone, is the person's own choice.
    if (!conversation.cloudAudioOn ||
        conversation.id.startsWith('ondevice-') ||
        conversation.onDeviceProvenance != null ||
        conversation.clientProcessing != null) {
      return false;
    }
    if (conversation.status != ConversationStatus.completed ||
        conversation.isHiddenFromDefaultList ||
        conversation.isLocked ||
        conversation.processingDeferred ||
        conversation.transcriptionWait != null ||
        conversation.transcriptionAdmission != null ||
        TranscriptionPendingConversations.shows(conversation) ||
        (conversation.homeStep != null && conversation.homeStep != 'ready')) {
      return false;
    }
    final v3 = conversation.v3;
    if (v3 != null &&
        (v3.recording ||
            v3.recordingPieces.isNotEmpty ||
            (v3.tileState != null && v3.tileState != ConversationTileState.done))) {
      return false;
    }
    final finished = conversation.finishedAt;
    return finished != null &&
        now.difference(finished) >= settleAfter &&
        now.difference(conversation.createdAt) >= settleAfter;
  }

  /// The server lists no file, or calls every listed one unavailable, and prepares nothing.
  static bool serverHasNoSound(AudioUrlsResponse urls) =>
      (urls.pollAfterMs ?? 0) <= 0 &&
      (urls.conversationAudio == null || urls.conversationAudio!.status == 'unavailable') &&
      urls.files.every((file) => file.status == 'unavailable');

  static Future<bool> ledgerHoldsNothing(ServerConversation conversation) async {
    final uid = SharedPreferencesUtil().uid;
    if (uid.isEmpty) return false;
    final syncs = ServiceManager.instance().wal.getSyncs();
    final List<Wal> rows = await syncs.getAllWals();
    if (rows.any((wal) => mayHoldSound(wal, conversation, uid))) return false;
    final cold = await LocalPlayback.coldCandidates(syncs.phone, conversation, uid);
    return !cold.any((wal) => mayHoldSound(wal, conversation, uid));
  }

  /// Whether [wal] could be, or could have been by the person's choice, this conversation's sound.
  static bool mayHoldSound(Wal wal, ServerConversation conversation, String uid) {
    if (wal.ownerUid != null && wal.ownerUid != uid) return false;
    if (!_mayBelongTo(wal, conversation)) return false;
    if (wal.onDeviceOnly || wal.capturedOnDeviceOnly == true || wal.holdForUser || wal.keptForAllowance) return true;
    return !(wal.audioReclaimed && wal.status == WalStatus.synced);
  }

  static bool _mayBelongTo(Wal wal, ServerConversation conversation) {
    if (wal.conversationId == conversation.id || wal.onDeviceConversation?['id'] == conversation.id) return true;
    // A file whose time is only estimated could be from any conversation.
    if (wal.conversationId == null && (wal.clockRun != null || !walTimerStartPlausible(wal.timerStart))) return true;
    const slack = LocalConversationAudio.windowSlackSeconds;
    final started = (conversation.startedAt ?? conversation.createdAt).millisecondsSinceEpoch / 1000 - slack;
    final finished = (conversation.finishedAt ?? conversation.createdAt).millisecondsSinceEpoch / 1000 + slack;
    return wal.timerStart < finished && wal.timerStart + wal.seconds > started;
  }
}
