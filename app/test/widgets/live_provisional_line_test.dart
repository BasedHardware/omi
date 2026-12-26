// The live screen draws custom STT provider lines Omi has not echoed yet faded and inert beside the
// server's lines, and shows the words once Omi's echo retires them.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/episodes/live_transcript_view.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/capture/provider_line_store.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/widgets/transcript.dart';

import '../helpers/recording_speaker_fixtures.dart';
import '../helpers/render_shells.dart';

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

/// A capture in progress whose provisional lines come from a real [ProviderLineStore], the way the
/// controller merges them; capture-level wiring is covered in capture_provider_lines_test.dart.
class _Live extends CaptureProvider {
  _Live()
      : super(
          walService: _WalService(),
          connectivity: CaptureConnectivityBoundary(
              initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
          bleListeners: _Ble(),
          inProgressConversationLoader: () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        );

  final store = ProviderLineStore();

  @override
  String? get liveCaptureSource => 'omi';

  @override
  List<TranscriptSegment> get liveDisplaySegments =>
      store.isEmpty ? segments : store.merge(segments, segmentsPhotosVersion);

  void changed() {
    speakerLabelsChanged();
    notifyListeners();
  }
}

TranscriptSegment _line(String id, String text, double start) => TranscriptSegment(
      id: id,
      text: text,
      speaker: 'SPEAKER_0',
      speakerId: 0,
      isUser: false,
      personId: null,
      start: start,
      end: start + 3,
      translations: const [],
    );

ServerConversation _conversation(List<TranscriptSegment> rows) => ServerConversation(
      id: 'c1',
      createdAt: DateTime(2026, 12, 18, 9),
      structured: Structured('', ''),
      status: ConversationStatus.in_progress,
      transcriptSegments: rows,
    );

const _heard = 'Can you dim the living room lights to thirty percent?';
const _pending = 'And start the movie on the TV.';

void main() {
  setUpAll(() async {
    Env.init(RecordingSpeakerFixtureEnv());
    await loadFonts();
  });
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  Future<_Live> pump(WidgetTester tester) async {
    final capture = _Live()..applyInProgressConversation(_conversation([_line('omi-1', _heard, 0)]));
    capture.store.add([
      {'text': _pending, 'speaker': 'SPEAKER_0', 'speaker_id': 0, 'start': 0.0, 'end': 2.0}
    ], now: 100, after: 3);
    capture.changed();
    await pumpRenderApp(
      tester,
      const Scaffold(body: LiveTranscriptView()),
      providers: [
        ChangeNotifierProvider<CaptureProvider>.value(value: capture),
        ChangeNotifierProvider<DeviceProvider>(create: (_) => _NoDevice()),
        ChangeNotifierProvider<UsageProvider>(create: (_) => UsageProvider()),
      ],
    );
    return capture;
  }

  Future<void> close(WidgetTester tester, _Live capture) async {
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 5));
    capture.dispose();
  }

  Finder fadedAround(String text) => find.ancestor(
      of: find.textContaining(text, findRichText: true),
      matching: find
          .byWidgetPredicate((widget) => widget is Opacity && widget.opacity == TranscriptWidget.provisionalOpacity));

  Finder inertAround(String text) => find.ancestor(
      of: find.textContaining(text, findRichText: true),
      matching: find.byWidgetPredicate((widget) => widget is IgnorePointer && widget.ignoring));

  testWidgets('a provisional line shows faded and inert under the server lines', (tester) async {
    final capture = await pump(tester);

    expect(find.textContaining(_heard, findRichText: true), findsOneWidget);
    expect(find.textContaining(_pending, findRichText: true), findsOneWidget);
    expect(fadedAround(_pending), findsOneWidget);
    expect(inertAround(_pending), findsOneWidget);
    expect(fadedAround(_heard), findsNothing, reason: 'server lines keep full strength');
    expect(tester.getTopLeft(find.textContaining(_heard, findRichText: true)).dy,
        lessThan(tester.getTopLeft(find.textContaining(_pending, findRichText: true)).dy));
    expect(capture.segments.map((line) => line.id), ['omi-1']);
    await captureRenderFrame(tester, '001-mobile-ios-live-provisional-line');

    await close(tester, capture);
  });

  testWidgets("Omi's echo replaces the provisional line with a normal one", (tester) async {
    final capture = await pump(tester);
    final echo = _line('omi-2', _pending, 4);
    capture.applyInProgressConversation(_conversation([_line('omi-1', _heard, 0), echo]));
    capture.store.retireEchoed([echo], (_) => 100);
    capture.changed();
    await settleRenderFrames(tester);

    expect(find.textContaining(_pending, findRichText: true), findsOneWidget, reason: 'the words show once');
    expect(fadedAround(_pending), findsNothing);
    expect(inertAround(_pending), findsNothing);
    await captureRenderFrame(tester, '002-mobile-ios-live-provisional-retired');

    await close(tester, capture);
  });
}
