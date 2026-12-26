import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/audio/playback_readiness.dart';

final _now = DateTime.utc(2026, 11, 29, 12);

ServerConversation _conversation({DateTime? startedAt, DateTime? finishedAt, DateTime? createdAt}) =>
    ServerConversation(
      id: 'c',
      createdAt: createdAt ?? _now,
      startedAt: startedAt,
      finishedAt: finishedAt,
      structured: Structured('t', ''),
    );

void main() {
  group('conversation age at play', () {
    test('counts whole hours from when the recording ended', () {
      final conversation = _conversation(
        startedAt: _now.subtract(const Duration(days: 3, hours: 2)),
        finishedAt: _now.subtract(const Duration(days: 3, minutes: 30)),
      );
      expect(PlaybackReadiness.conversationAgeHours(conversation, _now), 72);
    });

    test('falls back to the start, then to creation', () {
      expect(
        PlaybackReadiness.conversationAgeHours(_conversation(startedAt: _now.subtract(const Duration(hours: 5))), _now),
        5,
      );
      expect(
        PlaybackReadiness.conversationAgeHours(_conversation(createdAt: _now.subtract(const Duration(hours: 9))), _now),
        9,
      );
    });

    test('a future clock reports unknown, never a fresh play', () {
      final conversation = _conversation(finishedAt: _now.add(const Duration(days: 400)));
      expect(PlaybackReadiness.conversationAgeHours(conversation, _now), -1);
    });
  });

  test('server sources name the artifact that played', () {
    expect(PlaybackReadiness.serverSource(singleArtifact: true), ConversationAudioReadySource.serverConversation);
    expect(PlaybackReadiness.serverSource(singleArtifact: false), ConversationAudioReadySource.serverParts);
    expect(
      PlaybackReadiness.serverSource(singleArtifact: true, afterLocalFailure: true),
      ConversationAudioReadySource.serverAfterLocalFailure,
    );
  });

  test('the readiness event carries only registered fields', () {
    const event = ConversationAudioReady(
      source: ConversationAudioReadySource.local,
      localCoverage: ConversationAudioReadyLocalCoverage.full,
      loadMs: 120,
      pollCount: 0,
      conversationAgeHours: 30,
    );
    expect(event.wireName, 'Conversation Audio Ready');
    expect(event.properties, {
      'source': 'local',
      'local_coverage': 'full',
      'load_ms': 120,
      'poll_count': 0,
      'conversation_age_hours': 30,
    });
  });

  group('Audio Playback Failed reasons', () {
    test('every failure kind the player reports keeps its name', () {
      for (final reason in [
        'pending_timeout',
        'no_matching_sources',
        'no_audio_files',
        'transport',
        'load_failed',
        'stream_error',
        'unmappable',
        'unavailable',
        'http_503',
        'http_404',
        'seek_failed',
        'local_audio_missing',
        'http_rateLimited',
        'http_decode',
      ]) {
        expect(AnalyticsManager.audioPlaybackFailureReason(reason), reason, reason: reason);
      }
    });

    test('free text never leaves the phone', () {
      expect(AnalyticsManager.audioPlaybackFailureReason('PlatformException(-11800, boom)'), 'unknown');
      expect(AnalyticsManager.audioPlaybackFailureReason('http_${'x' * 40}'), 'unknown');
      expect(AnalyticsManager.audioPlaybackFailureReason(''), 'unknown');
    });
  });
}
