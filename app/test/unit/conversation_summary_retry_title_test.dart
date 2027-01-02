import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:intl/date_symbol_data_local.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/ui/format/omi_date_format.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/conversations/conversation_title.dart';

TranscriptSegment _segment(String text) {
  return TranscriptSegment(
    id: 'seg',
    text: text,
    speaker: 'SPEAKER_00',
    isUser: false,
    personId: null,
    start: 0,
    end: 1,
    translations: [],
  );
}

ServerConversation _conversation({
  String id = 'c1',
  String title = '',
  ConversationStatus status = ConversationStatus.completed,
  List<TranscriptSegment> segments = const [],
  bool discarded = false,
  bool isLocked = false,
  bool summaryRetryable = false,
  DateTime? createdAt,
}) {
  return ServerConversation(
    id: id,
    createdAt: createdAt ?? DateTime.utc(2020),
    structured: Structured(title, ''),
    status: status,
    transcriptSegments: segments,
    discarded: discarded,
    isLocked: isLocked,
    summaryRetryable: summaryRetryable,
  );
}

Map<String, dynamic> _wire({Object? summaryRetryable, bool includeKey = true}) => {
      'id': 'c1',
      'created_at': '2026-09-30T12:00:00Z',
      'started_at': '2026-09-30T12:00:00Z',
      'finished_at': '2026-09-30T12:05:00Z',
      'structured': {'title': 'Venue planning', 'overview': ''},
      if (includeKey) 'summary_retryable': summaryRetryable,
    };

void main() {
  setUpAll(() => initializeDateFormatting());
  final l10n = lookupAppLocalizations(const Locale('en'));
  final emitted = <ConversationUntitledRendered>[];

  setUp(() {
    emitted.clear();
    UntitledConversationTelemetry.resetForTest();
    UntitledConversationTelemetry.sinkOverride = emitted.add;
  });

  tearDown(UntitledConversationTelemetry.resetForTest);

  group('ServerConversation.summaryRetryable wire', () {
    test('true parses and survives the cache round trip', () {
      final conversation = ServerConversation.fromJson(_wire(summaryRetryable: true));
      expect(conversation.summaryRetryable, isTrue);
      expect(ServerConversation.fromJson(conversation.toJson()).summaryRetryable, isTrue);
      expect(conversation.toGenerated().summaryRetryable, isTrue);
    });

    test('absent and null mean not retryable (every released server)', () {
      expect(ServerConversation.fromJson(_wire(includeKey: false)).summaryRetryable, isFalse);
      expect(ServerConversation.fromJson(_wire(summaryRetryable: null)).summaryRetryable, isFalse);
      expect(ServerConversation.fromJson(_wire(summaryRetryable: false)).summaryRetryable, isFalse);
      expect(ServerConversation.fromJson(_wire(includeKey: false)).toJson().containsKey('summary_retryable'), isFalse);
    });
  });

  group('ServerConversation.showsSummaryRetry', () {
    test('only the server marker offers Retry', () {
      expect(_conversation(summaryRetryable: true).showsSummaryRetry, isTrue);
      // A legacy empty-title row with a long transcript no longer guesses a retry.
      expect(_conversation(segments: [_segment('one two three four five six')]).showsSummaryRetry, isFalse);
    });

    test('discarded, locked and in-flight rows stay quiet', () {
      expect(_conversation(summaryRetryable: true, discarded: true).showsSummaryRetry, isFalse);
      expect(_conversation(summaryRetryable: true, isLocked: true).showsSummaryRetry, isFalse);
      expect(_conversation(summaryRetryable: true, status: ConversationStatus.processing).showsSummaryRetry, isFalse);
    });
  });

  group('deterministicTranscriptTitle', () {
    // The full server-parity vectors live in contracts/parity/deterministic_title.json and run in
    // test/parity/parity_contracts_test.dart; these pin the reviewed defects directly.
    test('the first sentence spans segments', () {
      final conversation = _conversation(segments: [_segment('We'), _segment('agreed on Friday.'), _segment('Next.')]);
      expect(deterministicTranscriptTitle(conversation), 'We agreed on Friday.');
    });

    test('long text is cut at a word boundary within the server budget, with no ellipsis', () {
      final words = List.filled(20, 'venue').join(' ');
      final title = deterministicTranscriptTitle(_conversation(segments: [_segment(words)]))!;
      expect(title.endsWith('…'), isFalse);
      expect(title.runes.length, lessThanOrEqualTo(conversationFallbackTitleMaxChars));
      expect(title.split(' ').every((word) => word == 'venue'), isTrue);
    });

    test('no transcript text is null', () {
      expect(deterministicTranscriptTitle(_conversation()), isNull);
      expect(deterministicTranscriptTitle(_conversation(segments: [_segment(' ')])), isNull);
    });
  });

  group('conversationDisplayTitle', () {
    test('a real title wins and emits nothing', () {
      final title = conversationDisplayTitle(
        _conversation(title: ' Standup '),
        l10n,
        surface: ConversationUntitledRenderedSurface.list,
      );
      expect(title, 'Standup');
      expect(emitted, isEmpty);
    });

    test('date fallback respects the supplied 24-hour formatter without changing the model', () {
      final conversation = _conversation(createdAt: DateTime(2026, 10, 1, 15, 12));
      final title = conversationDisplayTitle(
        conversation,
        l10n,
        surface: ConversationUntitledRenderedSurface.list,
        dates: OmiDateFormat(locale: const Locale('en'), use24HourFormat: true, l10n: l10n),
      );
      expect(title, 'Oct 1, 2026 15:12');
      expect(conversation.structured.title, isEmpty);
      expect(conversation.showsSummaryRetry, isFalse);
    });

    test('an untitled row with a transcript shows its date without changing telemetry', () {
      final title = conversationDisplayTitle(
        _conversation(segments: [_segment('Lunch plans for Friday')]),
        l10n,
        surface: ConversationUntitledRenderedSurface.list,
      );
      expect(title, recordingFallbackTitle(_conversation(), l10n));
      expect(emitted, isEmpty);
    });

    test('missing title renders a recording date and reports once per row and surface', () {
      final conversation = _conversation(createdAt: DateTime.now().subtract(const Duration(days: 3)));
      for (var i = 0; i < 3; i++) {
        expect(
          conversationDisplayTitle(conversation, l10n, surface: ConversationUntitledRenderedSurface.list),
          OmiDateFormat(
            locale: const Locale('en'),
            use24HourFormat: false,
            l10n: l10n,
          ).dateTime(conversation.createdAt.toLocal()),
        );
      }
      conversationDisplayTitle(conversation, l10n, surface: ConversationUntitledRenderedSurface.map);
      conversationDisplayTitle(_conversation(id: 'c2'), l10n, surface: ConversationUntitledRenderedSurface.list);

      expect(emitted.map((event) => event.surface), [
        ConversationUntitledRenderedSurface.list,
        ConversationUntitledRenderedSurface.map,
        ConversationUntitledRenderedSurface.list,
      ]);
      expect(emitted.first.ageBucket, ConversationUntitledRenderedAgeBucket.under7d);
      // Bounded properties only: no id, title or transcript leaves the device.
      expect(emitted.first.properties.keys.toSet(), {'surface', 'age_bucket', 'summary_retryable'});
      expect(emitted.first.properties.values.whereType<String>().any((value) => value.contains('c1')), isFalse);
    });
  });

  test('the session budget saturates: past the cap nothing reports, and no earlier row re-reports', () {
    const cap = UntitledConversationTelemetry.maxReportsPerSession;
    for (var i = 0; i < cap + 10; i++) {
      conversationDisplayTitle(_conversation(id: 'row-$i'), l10n, surface: ConversationUntitledRenderedSurface.list);
    }
    expect(emitted, hasLength(cap));

    // Revisit every row, including the first ones a size-bounded cache would have evicted.
    for (var i = 0; i < cap + 10; i++) {
      conversationDisplayTitle(_conversation(id: 'row-$i'), l10n, surface: ConversationUntitledRenderedSurface.list);
    }
    expect(emitted, hasLength(cap));
  });

  test('age buckets', () {
    final now = DateTime.utc(2026, 9, 30, 12);
    ConversationUntitledRenderedAgeBucket bucket(Duration age) =>
        UntitledConversationTelemetry.ageBucketFor(now.subtract(age), now);
    expect(bucket(const Duration(minutes: 5)), ConversationUntitledRenderedAgeBucket.under1h);
    expect(bucket(const Duration(hours: 5)), ConversationUntitledRenderedAgeBucket.under1d);
    expect(bucket(const Duration(days: 2)), ConversationUntitledRenderedAgeBucket.under7d);
    expect(bucket(const Duration(days: 20)), ConversationUntitledRenderedAgeBucket.under30d);
    expect(bucket(const Duration(days: 400)), ConversationUntitledRenderedAgeBucket.over30d);
  });

  group('display title citation repair', () {
    TranscriptSegment segment(String id) => TranscriptSegment(
        id: id, text: 'Hi', speaker: null, isUser: false, personId: null, start: 0, end: 1, translations: []);

    test('repairs debris against the transcript and keeps the stored title', () {
      final conversation = _conversation(title: 'Kickoff [s01234]', segments: [segment('s01234')]);
      expect(conversationDisplayTitle(conversation, l10n, surface: ConversationUntitledRenderedSurface.values.first),
          'Kickoff');
      expect(conversation.structured.title, 'Kickoff [s01234]');
    });

    test('strips speaker labels and ID-like brackets without a transcript', () {
      expect(presentableConversationTitle(_conversation(title: 'Speaker_00 recap [s01234]')), 'recap');
      expect(presentableConversationTitle(_conversation(title: 'Q3 planning (draft)')), 'Q3 planning (draft)');
    });

    test('secondary surfaces fall back when the stored title was only debris', () {
      expect(presentableConversationTitleOrFallback(_conversation(title: 'Project [Q3]'), l10n), 'Project [Q3]');
      final row = _conversation(title: '[s01234]', segments: [_segment('Ship the beta on Friday.')]);
      expect(presentableConversationTitleOrFallback(row, l10n), recordingFallbackTitle(row, l10n));
    });

    test('secondary surfaces name an untitled conversation as its own page does', () {
      final spoken = _conversation(segments: [_segment('Ship the beta on Friday.')]);
      expect(presentableConversationTitleOrFallback(spoken, l10n), recordingFallbackTitle(spoken, l10n));
      final silent = _conversation();
      expect(presentableConversationTitleOrFallback(silent, l10n), recordingFallbackTitle(silent, l10n));
      expect(recordingFallbackTitle(silent, l10n), isNotEmpty);
      expect(recordingDateTitle(silent.startedAt ?? silent.createdAt, l10n), recordingFallbackTitle(silent, l10n));
    });

    test('a previously loaded transcript cannot name a list row, even after a cache round trip', () {
      final loaded = _conversation(title: 'Plans', segments: [_segment('We should bring the blue blanket.')]);
      final refreshed = _conversation().keepingTranscriptOf(loaded);
      final restored = ServerConversation.fromJson(refreshed.toGenerated().toJson());
      expect(refreshed.transcriptCarried, isTrue);
      for (final row in [refreshed, restored]) {
        final date = recordingFallbackTitle(row, l10n);
        expect(presentableConversationTitleOrFallback(row, l10n), date);
        expect(conversationDisplayTitle(row, l10n, surface: ConversationUntitledRenderedSurface.list), date);
        expect(row.structured.title, isEmpty);
      }
    });

    test('a title that is only debris falls back like an untitled one', () {
      final conversation = _conversation(title: '[s01234]', segments: [_segment('Ship the beta on Friday.')]);
      expect(conversationDisplayTitle(conversation, l10n, surface: ConversationUntitledRenderedSurface.values.first),
          recordingFallbackTitle(conversation, l10n));
    });
  });
}
