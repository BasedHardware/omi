import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/speaker_labels.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_speakers.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/backend/schema/recording_speakers.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_meta.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/widgets/transcript_tab.dart';
import 'package:omi/pages/episodes/live_transcript_view.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/transcript.dart';

import '../helpers/recording_speaker_fixtures.dart';

/// Speech the batch diarizer placed with no voice, on the screens that show it. Its speaker id can
/// also be a real voice's, so a name, a count or a correction must never cross between the two.

TranscriptSegment _row(String id, int speakerId, double start, String label,
        {bool isUser = false, String? personId, String? source}) =>
    TranscriptSegment(
      id: id,
      text: 'words $id',
      speaker: label,
      speakerId: speakerId,
      isUser: isUser,
      personId: personId,
      start: start,
      end: start + 5,
      translations: const [],
      speakerIdScope: 'scope',
      speakerLabelSource: source,
    );

TranscriptSegment voice(String id, int speakerId, double start,
        {bool isUser = false, String? personId, String? source}) =>
    _row(id, speakerId, start, 'SPEAKER_$speakerId', isUser: isUser, personId: personId, source: source);

TranscriptSegment gap(String id, int speakerId, double start, {String? personId, String? source}) =>
    _row(id, speakerId, start, 'BATCH_UNASSIGNED_unit_$id', personId: personId, source: source);

ServerConversation _conversation(List<TranscriptSegment> rows, {List<int> speakerIds = const []}) => ServerConversation(
      id: 'c1',
      createdAt: DateTime(2026, 9, 30, 12),
      structured: Structured('Title', 'Summary'),
      status: ConversationStatus.completed,
      transcriptSegments: rows,
      speakerResolution: ConversationSpeakers(status: 'resolved', participantSpeakerIds: speakerIds),
    );

final _maya = Person(id: 'maya', name: 'Maya', createdAt: DateTime(2026), updatedAt: DateTime(2026));

class _Online extends ChangeNotifier implements ConnectivityProvider {
  @override
  bool get isConnected => true;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _NoDevice extends ChangeNotifier implements DeviceProvider {
  @override
  bool get havingNewFirmware => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _PhoneSync {
  int getInFlightSeconds() => 0;
  List<dynamic> getSessionUnsyncedWals(int start) => const [];
  List<dynamic> getSessionWals(int start) => const [];
}

class _Syncs {
  final phone = _PhoneSync();
}

class _WalService implements IWalService {
  @override
  dynamic getSyncs() => _Syncs();
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Ble implements CaptureBleListeners {
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}
  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

class _Saves extends NoopCaptureExternalActions {
  final named = <(List<String>, String, (String, String)?)>[];
  @override
  Future<bool> assignSpeaker(String conversationId, List<String> segmentIds, String personId,
      {int? speakerId, (String, String)? voice}) async {
    named.add((segmentIds, personId, voice));
    return true;
  }
}

/// A capture in progress; nothing reaches the device or the network.
class _Live extends CaptureProvider {
  _Live({super.externalActions, super.excludeSpeaker, super.excludeLine})
      : super(
          walService: _WalService(),
          connectivity: CaptureConnectivityBoundary(
              initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
          bleListeners: _Ble(),
          inProgressConversationLoader: () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        );
  @override
  String? get liveCaptureSource => 'omi';
}

Widget _app(Widget child, List<ChangeNotifierProvider> providers) => MultiProvider(
      providers: [
        ChangeNotifierProvider<ConnectivityProvider>(create: (_) => _Online()),
        ChangeNotifierProvider<PeopleProvider>.value(
            value: PeopleProvider(loadPeople: () async => PeopleListResponse(people: [_maya]))..people = [_maya]),
        ...providers,
      ],
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(body: child),
      ),
    );

/// The speaker names on screen, top to bottom (the live list builds its rows in another order).
Finder get _nameTexts => find.byWidgetPredicate(
    (widget) => widget is Text && RegExp(r'^(You|Maya|Speaker( \d+)?)$').hasMatch(widget.data ?? ''));

List<(String, Offset)> _namesAt(WidgetTester tester) => [
      for (final element in _nameTexts.evaluate())
        ((element.widget as Text).data!, tester.getCenter(find.byWidget(element.widget)))
    ]..sort((a, b) => a.$2.dy.compareTo(b.$2.dy));

List<String> _names(WidgetTester tester) => [for (final name in _namesAt(tester)) name.$1];

void main() {
  setUpAll(() => Env.init(RecordingSpeakerFixtureEnv()));
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('the transcript tab', () {
    Future<ConversationDetailProvider> pump(WidgetTester tester, ServerConversation conversation,
        {List<Map<String, dynamic>>? saves, List<RecordingLine> otherRecordings = const []}) async {
      final detail = ConversationDetailProvider(
        fetchConversation: (_) async => conversation,
        fetchRecording: (_) async => RecordingTranscript([
          for (final row in conversation.transcriptSegments)
            RecordingLine('c1', row, scope: row.speakerIdScope, label: row.speaker),
          ...otherRecordings,
        ]),
        assignRecording: (_, selections, {required personId, required wholeRecording, episodeId}) async {
          saves?.addAll(selections);
          return const ApiSuccess(1);
        },
      )
        ..selectedDate = conversation.createdAt
        ..setCachedConversation(conversation);
      addTearDown(detail.dispose);
      await tester.pumpWidget(
          _app(const TranscriptWidgets(), [ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail)]));
      await tester.pumpAndSettle();
      return detail;
    }

    testWidgets('the speaker count stays the same once the naming sheet loads the whole recording', (tester) async {
      final conversation = _conversation([
        voice('me', 1, 0, isUser: true),
        for (var i = 0; i < 3; i++) gap('g$i', 10 + i, 5.0 + 5 * i),
        voice('b', 2, 20),
        voice('c', 3, 30),
        voice('d', 4, 40),
      ], speakerIds: [
        1,
        2,
        3,
        4
      ]);
      final detail = await pump(tester, conversation,
          // Another recording of the same capture has its own ids, and somebody this one does not.
          otherRecordings: [
            RecordingLine('c2', voice('z', 3, 50, personId: 'maya')..speakerIdScope = 'other', scope: 'other')
          ]);
      expect(find.text('Transcript · 4 speakers'), findsOneWidget);

      await tester.tap(find.text('Speaker 1'));
      await tester.pumpAndSettle();
      expect(find.text('Tag Speaker 1'), findsOneWidget);
      await tester.tap(find.byType(OmiCloseButton));
      await tester.pumpAndSettle();
      expect(detail.recordingDisplaySegments.map((row) => row.speakerId), isNot(contains(10)),
          reason: 'the recording view is loaded and renumbered');
      expect(find.text('Transcript · 4 speakers'), findsOneWidget);
    });

    testWidgets('a voice and the unplaced speech beside it each carry a name, whichever comes first', (tester) async {
      for (final voiceFirst in [true, false]) {
        final conversation = _conversation([
          if (voiceFirst) voice('a', 5, 0),
          gap('g', 5, 10),
          if (!voiceFirst) voice('a', 5, 20),
          if (!voiceFirst) voice('a2', 5, 26),
          voice('b', 6, 40),
        ], speakerIds: [
          5,
          6
        ]);
        final detail = await pump(tester, conversation);
        final expected = voiceFirst ? ['Speaker 1', 'Speaker', 'Speaker 2'] : ['Speaker', 'Speaker 1', 'Speaker 2'];
        expect(_names(tester), expected);
        await detail.loadRecordingTranscript();
        await tester.pumpAndSettle();
        expect(_names(tester), expected, reason: 'and the same after the recording loads');
        await tester.pumpWidget(const SizedBox());
      }
    });

    testWidgets('naming an unplaced line before the recording loads names only that line', (tester) async {
      final saves = <Map<String, dynamic>>[];
      final conversation = _conversation([voice('a', 5, 0), gap('g', 5, 10), gap('h', 5, 20)], speakerIds: [5]);
      final detail = await pump(tester, conversation, saves: saves);
      expect(detail.voiceSegmentsFor('g', 5).map((row) => row.id), ['g']);

      detail.beginSpeakerLabelingSession();
      expect(await detail.startSpeakerAssignment(['g'], 'maya', speakerId: 5), isTrue);
      await tester.pump();
      expect({for (final row in conversation.transcriptSegments) row.id: row.personId},
          {'a': null, 'g': 'maya', 'h': null});
      expect(saves.single['segment_ids'], ['g']);
      expect(saves.single['voice'], {'speaker_id_scope': 'scope', 'stream_speaker': 'BATCH_UNASSIGNED_unit_g'});
      expect(_names(tester), ['Speaker 1', 'Maya', 'Speaker']);
      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(seconds: 5));
    });
  });

  testWidgets('a named voice and named unplaced speech each keep their own label button', (tester) async {
    await tester.pumpWidget(_app(
        TranscriptWidget(segments: [
          voice('a', 5, 0, personId: 'maya', source: 'manual'),
          voice('a2', 5, 6, personId: 'maya', source: 'manual'),
          gap('g', 5, 12, personId: 'maya', source: 'manual'),
        ], editSegment: (_, __) {}),
        []));
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('edit_speaker_label_a')), findsOneWidget);
    expect(find.byKey(const ValueKey('edit_speaker_label_a2')), findsNothing);
    expect(find.byKey(const ValueKey('edit_speaker_label_g')), findsOneWidget);
  });

  test('"You" with only unplaced speech reads one speaker and no others', () {
    final rows = [voice('me', 0, 0, isUser: true), for (var i = 0; i < 20; i++) gap('g$i', 10 + i, 10.0 * i)];
    final people = ConversationDetailMeta.participants(rows,
        you: 'You', speakers: const ConversationSpeakers(status: 'resolved', participantSpeakerIds: [0]));
    expect((people.named.length, people.unnamed, people.uncounted), (1, 0, false));
  });

  group('"Not a Person"', () {
    test('on an unplaced line of a saved conversation sends and clears only that line', () async {
      for (final kind in SpeakerRejection.values) {
        for (final accepted in [true, false]) {
          final lines = <(String, SpeakerRejection)>[];
          final voices = <(int, List<String>?)>[];
          final conversation = _conversation([
            voice('a', 5, 0, personId: 'maya'),
            gap('g', 5, 10, personId: 'maya'),
            gap('h', 5, 20, personId: 'maya'),
          ]);
          final detail = ConversationDetailProvider(
            rejectLine: (_, line, kind) async {
              lines.add((line.id, kind));
              return accepted ? ApiSuccess(conversation) : const ApiFailure(ApiProblem(ApiProblemKind.rejected));
            },
            rejectSpeaker: (_, speakerId, kind, {personId, segmentIds}) async {
              voices.add((speakerId, segmentIds));
              return ApiSuccess(conversation);
            },
          )
            ..selectedDate = conversation.createdAt
            ..setCachedConversation(conversation);
          Map<String, String?> shown() => {for (final row in conversation.transcriptSegments) row.id: row.personId};

          expect(await detail.rejectSpeakerLabel(conversation.transcriptSegments[1], kind), accepted);
          expect(lines, [('g', kind)]);
          expect(voices, isEmpty);
          expect(shown(), {'a': 'maya', 'g': accepted ? null : 'maya', 'h': 'maya'});
          if (accepted) {
            await detail.rejectSpeakerLabel(conversation.transcriptSegments.first, kind);
            expect(voices.single.$1, 5, reason: 'a real voice is still corrected as a whole');
            expect(lines, hasLength(1));
          }
          detail.dispose();
        }
      }
    });

    test('for one line is the range request, which the server keeps on that line', () async {
      final requests = <ApiRequest>[];
      for (final kind in SpeakerRejection.values) {
        await rejectConversationLine('c 1', gap('g', 5, 10), kind, send: (request) async {
          requests.add(request);
          return http.Response('{}', 409);
        });
      }
      for (final request in requests) {
        final url = Uri.parse(request.url);
        expect(url.path, endsWith('v1/conversations/c%201/assign-speaker/5'));
        expect(request.method, 'PATCH');
        expect((url.queryParameters['start'], url.queryParameters['use_for_speech_training']), ('0', 'false'));
        expect(double.parse(url.queryParameters['end']!), greaterThan(24 * 3600 * 365));
        expect(jsonDecode(request.body), {
          'segment_ids': ['g']
        });
      }
      expect([
        for (final request in requests)
          (Uri.parse(request.url).queryParameters['assign_type'], Uri.parse(request.url).queryParameters['value'])
      ], [
        ('is_user', 'false'),
        ('person_id', 'null'),
        ('not_a_person', 'null'),
      ]);
    });
  });

  group('the live page', () {
    late _Saves saves;
    late List<List<String>> excludedVoices;
    late List<String> excludedLines;

    Future<_Live> pump(WidgetTester tester, List<TranscriptSegment> rows) async {
      saves = _Saves();
      excludedVoices = [];
      excludedLines = [];
      final capture = _Live(
        externalActions: saves,
        excludeSpeaker: (_, ids) async {
          excludedVoices.add(ids);
          return true;
        },
        excludeLine: (_, line, kind) async {
          expect(kind, SpeakerRejection.notAPerson);
          excludedLines.add(line.id);
          return ApiSuccess(_conversation([]));
        },
      );
      capture.applyInProgressConversation(_conversation(rows));
      tester.view.physicalSize = const Size(800, 1800);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await tester.pumpWidget(_app(const LiveTranscriptView(), [
        ChangeNotifierProvider<CaptureProvider>.value(value: capture),
        ChangeNotifierProvider<DeviceProvider>(create: (_) => _NoDevice()),
        ChangeNotifierProvider<UsageProvider>(create: (_) => UsageProvider()),
      ]));
      await tester.pumpAndSettle();
      return capture;
    }

    Future<void> close(WidgetTester tester, _Live capture) async {
      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(seconds: 5));
      capture.dispose();
    }

    Map<String, String?> people(_Live capture) => {for (final row in capture.segments) row.id: row.personId};
    List<TranscriptSegment> rows() =>
        [voice('a', 5, 0), gap('g', 5, 10), gap('h', 5, 20), gap('i', 7, 30), voice('b', 6, 40)];

    testWidgets('naming an unplaced line, with the whole voice chosen as it is by default, names only that line',
        (tester) async {
      final capture = await pump(tester, rows());
      expect(_names(tester), ['Speaker 1', 'Speaker', 'Speaker', 'Speaker', 'Speaker 2']);
      await tester.tapAt(_namesAt(tester)[1].$2);
      await tester.pumpAndSettle();
      expect(tester.widget<CheckboxListTile>(find.byType(CheckboxListTile).first).value, isTrue);
      await tester.tap(find.byKey(const Key('tag_speaker_person_maya')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Save'));
      await tester.pumpAndSettle();
      expect(people(capture), {'a': null, 'g': 'maya', 'h': null, 'i': null, 'b': null});
      final (ids, person, named) = saves.named.single;
      expect((ids.single, person, named), ('g', 'maya', ('scope', 'BATCH_UNASSIGNED_unit_g')));
      // The next stretch is somebody else's until told otherwise, the voice's own next line too.
      capture.onSegmentReceived([gap('j', 5, 50), voice('a2', 5, 60)]);
      await tester.pumpAndSettle();
      expect((people(capture)['j'], people(capture)['a2']), (null, null));
      await close(tester, capture);
    });

    testWidgets('"Not a Person" on an unplaced line leaves the voice with the same id alone', (tester) async {
      final seeded = rows();
      for (final row in seeded.take(3)) {
        row.personId = 'maya';
        row.speakerLabelSource = 'manual';
      }
      final capture = await pump(tester, seeded);
      await tester.tap(find.byKey(const ValueKey('edit_speaker_label_g')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('name_speaker_not_a_person')));
      await tester.pumpAndSettle();
      expect(excludedLines, ['g']);
      expect(excludedVoices, isEmpty);
      expect(people(capture), {'a': 'maya', 'g': null, 'h': 'maya', 'i': null, 'b': null});
      // The voice is not silenced for the rest of the capture either.
      capture.onSegmentReceived([voice('a2', 5, 60, personId: 'maya', source: 'auto')]);
      await tester.pumpAndSettle();
      expect(people(capture)['a2'], 'maya');
      await close(tester, capture);
    });

    testWidgets('"Not a Person" on a real voice still covers every line of it', (tester) async {
      final capture = await pump(tester, [voice('a', 5, 0), voice('b', 6, 10), voice('a2', 5, 20)]);
      await tester.tap(find.text('Speaker 1').first);
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('name_speaker_not_a_person')));
      await tester.pumpAndSettle();
      expect(excludedVoices.single, ['a', 'a2']);
      expect(excludedLines, isEmpty);
      await close(tester, capture);
    });
  });
}
