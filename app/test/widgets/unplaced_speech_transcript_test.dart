import 'dart:async';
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
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/message_event.dart';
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
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/services/sockets/transcription_service.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/widgets/transcript.dart';

import '../helpers/recording_speaker_fixtures.dart';
import '../support/capture/capture_replay_world.dart';
import '../support/pro_moment_fixture.dart';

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
  bool get isFirmwareUpdateInProgress => false;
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
  final tapped = <String?>[];
  Completer<void>? held;
  bool answer = true;
  @override
  Future<bool> assignSpeaker(String conversationId, List<String> segmentIds, String personId,
      {int? speakerId, (String, String)? voice, String? tappedSegmentId}) async {
    named.add((segmentIds, personId, voice));
    tapped.add(tappedSegmentId);
    await held?.future;
    return answer;
  }
}

/// A capture in progress; nothing reaches the device or the network.
class _Live extends CaptureProvider {
  _Live(
      {super.externalActions,
      super.excludeSpeaker,
      super.excludeLine,
      super.openSocket,
      Future<void> Function()? refresh})
      : super(
          walService: _WalService(),
          connectivity: CaptureConnectivityBoundary(
              initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
          bleListeners: _Ble(),
          inProgressConversationLoader: refresh ?? () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        );
  bool ended = false;
  @override
  String? get liveCaptureSource => ended ? null : 'omi';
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
  // Exercise the earlier layout selected by the remote off switch.
  setUp(() => ExperimentalDesign.debugOverride = false);
  tearDown(() => ExperimentalDesign.debugOverride = null);

  setUpAll(() => Env.init(RecordingSpeakerFixtureEnv()));
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('the transcript tab', () {
    Future<ConversationDetailProvider> pump(WidgetTester tester, ServerConversation conversation,
        {List<Map<String, dynamic>>? saves,
        List<Map<String, String>?>? tapped,
        List<RecordingLine> otherRecordings = const []}) async {
      final detail = ConversationDetailProvider(
        fetchConversation: (_) async => conversation,
        fetchRecording: (_) async => RecordingTranscript([
          for (final row in conversation.transcriptSegments)
            RecordingLine('c1', row, scope: row.speakerIdScope, label: row.speaker),
          ...otherRecordings,
        ]),
        assignRecording: (_, selections, {required personId, required wholeRecording, episodeId, tappedLine}) async {
          saves?.addAll(selections);
          tapped?.add(tappedLine);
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

    testWidgets('a whole-voice save from the naming sheet tells the server which line was tapped', (tester) async {
      final tapped = <Map<String, String>?>[];
      final conversation = _conversation([voice('a', 5, 0), voice('b', 6, 10), voice('a2', 5, 20)], speakerIds: [5, 6]);
      await pump(tester, conversation, tapped: tapped);
      await tester.tapAt(_namesAt(tester)[2].$2);
      await tester.pumpAndSettle();
      // This recording's coverage is unproven, so whole voice starts off; choose it.
      expect(tester.widget<CheckboxListTile>(find.byType(CheckboxListTile).first).value, isFalse);
      await tester.tap(find.byType(CheckboxListTile).first);
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('tag_speaker_person_maya')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Save'));
      await tester.pumpAndSettle();
      expect(tapped, [
        {'conversation_id': 'c1', 'segment_id': 'a2'}
      ]);
      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(seconds: 5));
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

    testWidgets('"Not a Person" asks for nothing when the unplaced line is placed while its sheet is open',
        (tester) async {
      ServerConversation named(TranscriptSegment line) => _conversation([
            voice('a', 5, 0, personId: 'maya', source: 'manual'),
            line,
            voice('a2', 5, 20, personId: 'maya', source: 'manual'),
          ], speakerIds: [
            5
          ]);
      for (final placed in [true, false]) {
        final sent = <String>[];
        final opened = named(gap('g', 5, 10, personId: 'maya', source: 'manual'));
        final refreshed = placed ? named(voice('g', 5, 10, personId: 'maya', source: 'manual')) : opened;
        final detail = ConversationDetailProvider(
          fetchConversation: (_) async => refreshed,
          rejectLine: (_, line, kind) async {
            sent.add('line ${line.id}');
            return ApiSuccess(refreshed);
          },
          rejectSpeaker: (_, speakerId, kind, {personId, segmentIds}) async {
            sent.add('voice $speakerId');
            return ApiSuccess(refreshed);
          },
        )
          ..selectedDate = opened.createdAt
          ..setCachedConversation(opened);
        await tester.pumpWidget(
            _app(const TranscriptWidgets(), [ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail)]));
        await tester.pumpAndSettle();
        await tester.tapAt(_namesAt(tester)[1].$2);
        await tester.pumpAndSettle();
        expect(await detail.refreshConversation(), isTrue);
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('name_speaker_not_a_person')));
        await tester.pumpAndSettle();
        expect(sent, placed ? isEmpty : ['line g']);
        expect({for (final row in detail.conversation.transcriptSegments) row.id: row.personId},
            {'a': 'maya', 'g': placed ? 'maya' : null, 'a2': 'maya'});
        await tester.pumpWidget(const SizedBox());
        await tester.pump(const Duration(seconds: 5));
        detail.dispose();
      }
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
        final body = jsonDecode(request.body) as Map<String, dynamic>;
        expect(body['segment_ids'], ['g']);
        // The server's body model (`BulkAssignSegmentsRequest`) requires the answer here too.
        expect(body['assign_type'], url.queryParameters['assign_type']);
        expect(body['value'] ?? 'null', url.queryParameters['value']);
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
    late ApiResult<ServerConversation> lineAnswer;
    Completer<void>? lineHeld;
    late ScriptedPureSocket socket;
    late int refreshes;

    setUp(() {
      lineAnswer = ApiSuccess(_conversation([]));
      lineHeld = null;
      refreshes = 0;
    });

    _Live capturing(List<TranscriptSegment> rows) {
      saves = _Saves();
      excludedVoices = [];
      excludedLines = [];
      final capture = _Live(
        externalActions: saves,
        refresh: () async => refreshes++,
        excludeSpeaker: (_, ids) async {
          excludedVoices.add(ids);
          return true;
        },
        excludeLine: (_, line, kind) async {
          expect(kind, SpeakerRejection.notAPerson);
          excludedLines.add(line.id);
          await lineHeld?.future;
          return lineAnswer;
        },
        openSocket: (
            {required codec,
            required sampleRate,
            required language,
            required force,
            source,
            clientConversationId,
            customSttConfig,
            geolocation}) async {
          final service = TranscriptSegmentSocketService.withSocket(sampleRate, codec, language, socket);
          await service.start();
          return service;
        },
      );
      capture.applyInProgressConversation(_conversation(rows));
      return capture;
    }

    Future<_Live> pump(WidgetTester tester, List<TranscriptSegment> rows, {UsageProvider? usage}) async {
      final capture = capturing(rows);
      tester.view.physicalSize = const Size(800, 1800);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await tester.pumpWidget(_app(const LiveTranscriptView(), [
        ChangeNotifierProvider<CaptureProvider>.value(value: capture),
        ChangeNotifierProvider<DeviceProvider>(create: (_) => _NoDevice()),
        ChangeNotifierProvider<UsageProvider>(create: (_) => usage ?? UsageProvider()),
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
      expect(saves.tapped.single, 'g');
      // The next stretch is somebody else's until told otherwise, the voice's own next line too.
      capture.onSegmentReceived([gap('j', 5, 50), voice('a2', 5, 60)]);
      await tester.pumpAndSettle();
      expect((people(capture)['j'], people(capture)['a2']), (null, null));
      await close(tester, capture);
    });

    for (final (what, saved, ended, offered) in [
      ('saved after the recording ended', true, true, true),
      ('not saved', false, true, false),
      ('saved while it still records', true, false, false),
    ]) {
      testWidgets('a name $what ${offered ? 'brings' : 'never brings'} the Omi Pro offer', (tester) async {
        SharedPreferencesUtil()
          ..uid = 'reader'
          ..onboardingCompleted = true;
        PaywallPacing.resetSession();
        PaywallRouter.resetProMoments();
        await tester.runAsync(() => assignProMoments('test', payload: '{"allow_background_wear":["ios","android"]}'));
        final capture = await pump(tester, rows(),
            usage: UsageProvider(availablePlansRequest: () async => proMomentPrices)
              ..debugSetSubscription(proMomentReader()));
        capture
          ..ended = ended
          ..recordingState = ended ? RecordingState.stop : RecordingState.deviceRecord;
        saves.answer = saved;
        await tester.tapAt(_namesAt(tester)[1].$2);
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('tag_speaker_person_maya')));
        await tester.pumpAndSettle();
        await tester.tap(find.text('Save'));
        await tester.pumpAndSettle();
        await tester.pump(const Duration(seconds: 1));
        await tester.pumpAndSettle();
        expect(saves.named, hasLength(1));
        expect(find.byType(TrialPaywallPage), offered ? findsOneWidget : findsNothing);
        await close(tester, capture);
      });
    }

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

    List<TranscriptSegment> named({String? gapPerson = 'maya'}) => [
          voice('a', 5, 0, personId: 'maya', source: 'manual'),
          gap('g', 5, 10, personId: gapPerson, source: gapPerson == null ? null : 'manual'),
          gap('h', 5, 20),
          voice('a2', 5, 30, personId: 'maya', source: 'manual'),
        ];

    Future<void> answerNotAPerson(WidgetTester tester) async {
      await tester.tap(find.byKey(const ValueKey('edit_speaker_label_g')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('name_speaker_not_a_person')));
      await tester.pumpAndSettle();
    }

    testWidgets('a refused "Not a Person" on an unplaced line is not shown as saved', (tester) async {
      lineAnswer = const ApiFailure(ApiProblem(ApiProblemKind.rejected));
      final capture = await pump(tester, named());
      final before = people(capture);
      await answerNotAPerson(tester);
      expect(excludedLines, ['g']);
      expect(people(capture), before);
      expect(capture.taggingSegmentIds, isEmpty);
      expect(find.byKey(const Key('name_speaker_not_a_person')), findsOneWidget, reason: 'the sheet stays to retry');
      // Nothing is held back later either.
      capture.applyInProgressConversation(_conversation(named()));
      expect(people(capture)['g'], 'maya');
      await close(tester, capture);
    });

    for (final (how, lose) in <(String, void Function(_Live))>[
      ('is deleted', (capture) => capture.onMessageEventReceived(SegmentsDeletedEvent(segmentIds: ['g']))),
      (
        'is missing from a refresh',
        (capture) => capture.applyInProgressConversation(_conversation([named().first, named().last])),
      ),
      (
        'is placed with the voice',
        (capture) => capture.applyInProgressConversation(
            _conversation([named().first, voice('g', 5, 10, personId: 'maya', source: 'manual'), named().last])),
      ),
    ]) {
      testWidgets('"Not a Person" asks for nothing when the unplaced line $how while its sheet is open',
          (tester) async {
        final capture = await pump(tester, named());
        await tester.tap(find.byKey(const ValueKey('edit_speaker_label_g')));
        await tester.pumpAndSettle();
        lose(capture);
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('name_speaker_not_a_person')));
        await tester.pumpAndSettle();
        expect([...excludedLines, ...excludedVoices], isEmpty);
        expect((people(capture)['a'], people(capture)['a2']), ('maya', 'maya'));
        await close(tester, capture);
      });
    }

    testWidgets('a name Omi applies to the voice by itself skips unplaced lines with its id', (tester) async {
      final capture = await pump(tester, [voice('a', 5, 0), ...named().skip(1).take(2)]);
      await answerNotAPerson(tester);
      capture.onMessageEventReceived(
          SpeakerLabelSuggestionEvent(speakerId: 5, personId: 'maya', personName: 'Maya', segmentId: 'a'));
      await tester.pumpAndSettle();
      expect(people(capture), {'a': 'maya', 'g': null, 'h': null});
      await close(tester, capture);
    });

    testWidgets('an answer on an unplaced line outlasts older payloads and yields to a newer name', (tester) async {
      final capture = await pump(tester, named());
      final beforeAnswer = capture.debugSnapshotEpoch;
      await answerNotAPerson(tester);
      expect(people(capture)['g'], isNull);
      final afterAnswer = capture.debugSnapshotEpoch + 1;

      capture.applyInProgressConversation(_conversation(named(gapPerson: null)), requestEpoch: afterAnswer);
      capture.applyInProgressConversation(_conversation(named()), requestEpoch: beforeAnswer);
      expect(people(capture)['g'], isNull, reason: 'a refresh asked for before the answer, landing last');
      capture.onSegmentReceived([named()[1]]);
      await tester.pumpAndSettle(const Duration(seconds: 1));
      expect(people(capture)['g'], isNull, reason: 'and an older line from the socket');
      expect(refreshes, 1, reason: 'which asks the server who is right');
      expect(people(capture)['a'], 'maya');

      capture.applyInProgressConversation(_conversation(named()));
      expect(people(capture)['g'], 'maya', reason: 'named again since, on another device');
      await close(tester, capture);
    });

    testWidgets('naming an unplaced line again after "Not a Person" keeps the new name', (tester) async {
      final capture = await pump(tester, named());
      await answerNotAPerson(tester);
      saves.held = Completer<void>();
      final renamed = capture.assignSpeakerToConversation(5, 'maya', 'Maya', ['g'], applyToSpeaker: true);
      capture.onSegmentReceived([voice('b', 6, 40)]);
      await tester.pump();
      expect(people(capture)['g'], 'maya', reason: 'while it is being saved');
      saves.held!.complete();
      expect(await renamed, isTrue);
      capture.onSegmentReceived([voice('b2', 6, 50)]);
      await tester.pumpAndSettle();
      expect(people(capture)['g'], 'maya');
      await close(tester, capture);
    });

    testWidgets('"Is this Maya?" is asked on the voice, not on unplaced speech, and survives its answer',
        (tester) async {
      final capture = await pump(tester, [voice('a', 5, 0), ...named().skip(1).take(2)]);
      // The live page asks beside a line once the recording has photos.
      capture.photos = [ConversationPhoto(id: 'photo', base64: '', createdAt: DateTime(2026))];
      // One question is kept per speaker id: the line's first, then the voice's.
      for (final (id, asked) in [('h', false), ('a', true)]) {
        capture.onMessageEventReceived(SpeakerLabelSuggestionEvent(
            speakerId: 5, personId: '', personName: 'Maya', segmentId: id, suggestedPersonId: 'maya'));
        await tester.pumpAndSettle();
        expect(capture.suggestionsBySegmentId.keys, [id]);
        expect(find.byKey(ValueKey('suggestion_$id')), asked ? findsOneWidget : findsNothing);
      }
      await answerNotAPerson(tester);
      expect(find.byKey(const ValueKey('suggestion_a')), findsOneWidget);
      await close(tester, capture);
    });

    testWidgets('"Not a Person" on an unplaced line forgets the name chosen for it, not the one for the voice',
        (tester) async {
      final capture = await pump(tester, [voice('a', 5, 0), gap('g', 5, 10)]);
      for (final id in ['a', 'g']) {
        expect(await capture.assignSpeakerToConversation(5, 'maya', 'Maya', [id], applyToSpeaker: true), isTrue);
      }
      await tester.pumpAndSettle();
      await answerNotAPerson(tester);
      capture.onSegmentReceived([
        gap('g2', 5, 20)..speaker = 'BATCH_UNASSIGNED_unit_g',
        voice('a2', 5, 30),
      ]);
      await tester.pumpAndSettle();
      expect(people(capture), {'a': 'maya', 'g': null, 'g2': null, 'a2': 'maya'});
      await close(tester, capture);
    });

    test('"Not a Person" on an unplaced line marks and reports only that line', () async {
      socket = ScriptedPureSocket();
      final capture = capturing(const []);
      addTearDown(capture.dispose);
      await capture.changeAudioRecordProfile(audioCodec: BleAudioCodec.opus, sampleRate: 16000);
      capture.applyInProgressConversation(_conversation(named()));
      lineHeld = Completer<void>();
      final answer = capture.assignSpeakerToConversation(5, '', '', ['g'], notAPerson: true, lineOnly: true);
      expect(capture.taggingSegmentIds, ['g']);
      lineHeld!.complete();
      expect(await answer, isTrue);
      expect(capture.taggingSegmentIds, isEmpty);
      final sent = [for (final text in socket.sentText) jsonDecode(text) as Map<String, dynamic>]
          .singleWhere((message) => message['type'] == 'speaker_assigned');
      expect(sent['assign_type'], 'not_a_person');
      expect(sent['segment_ids'], ['g']);
    });
  });
}
