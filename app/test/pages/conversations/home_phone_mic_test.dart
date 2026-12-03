import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/home/home_live_rows.dart';
import 'package:omi/pages/conversations/home/home_model.dart';
import 'package:omi/pages/conversations/home/home_phone_mic_row.dart';
import 'package:omi/pages/episodes/finish_capture.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';
import 'package:omi/services/capture/finish_outcome.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/sockets/local_stt_failure.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/enums.dart';

import '../../helpers/sfpro_font_fixtures.dart';

/// SCA-6403: Home's explicit phone-mic Start, the live row that stands for the phone mic, and the
/// shared Finish, the one operation that stops it. With `--dart-define=PHONE_MIC_RENDER_OUTPUT=<dir>` it also writes
/// the PNGs used as PR evidence.

/// Only what the Start row, the live row and Finish read; the real provider needs the capture stack.
class _FakeCapture extends ChangeNotifier implements CaptureProvider {
  @override
  bool canStartPhoneMic = true;
  @override
  String? liveCaptureSource;
  @override
  RecordingState recordingState = RecordingState.stop;
  @override
  bool isPaused = false;
  @override
  bool isCallActive = false;
  @override
  bool pendantCaptureVerified = false;
  @override
  bool pendantCaptureActionRequired = false;
  @override
  bool liveWordsShown = false;
  @override
  LivePreviewController? livePreview;
  @override
  BtDevice? recordingDevice;
  @override
  bool transcriptServiceReady = true;
  @override
  int segmentsPhotosVersion = 0;
  @override
  List<TranscriptSegment> segments = [];
  @override
  List<ConversationPhoto> photos = [];
  @override
  String? topConversationId;
  @override
  Duration? customSttBufferingDuration;
  @override
  LocalSttFailure? localSttFailure;
  @override
  MessageServiceStatusEvent? terminalTranscriptionFailure;
  @override
  String? verifiedLiveServerRecordingId;
  @override
  ({String id, DateTime at, int previewWords, int previewSession})? lastServerClose;
  @override
  ({DateTime at, int previewWords, int previewSession})? lastClientFinish;

  Completer<void>? startGate;
  Object? startError;
  Object? finishError;
  InProgressProcessOutcome? finishAnswer;
  String? finishedLiveId;
  int starts = 0;
  int stops = 0;
  int finishes = 0;

  @override
  Future<void> startPhoneMic() async {
    starts++;
    final gate = startGate;
    if (gate != null) await gate.future;
    if (startError != null) throw startError!;
    canStartPhoneMic = false;
    liveCaptureSource = 'phone';
    recordingState = RecordingState.record;
    notifyListeners();
  }

  /// UI never stops the phone on its own: the Finish does (SCA-6403). Counted so tests can say so.
  @override
  Future<void> stopPhoneMic() async => stops++;

  @override
  void Function(bool)? beginHomeRowEndTap({String? conversationId}) => null;
  @override
  void noteClientFinish() {}
  @override
  bool hasClosedServerRecording(String id) => false;
  @override
  Future<InProgressProcessOutcome> finishCaptureWithOutcome({String? liveConversationId}) async {
    finishes++;
    finishedLiveId = liveConversationId;
    // The real Finish stops the phone and seals its tail whatever the server answers.
    if (liveCaptureSource == 'phone') liveCaptureSource = null;
    if (finishError != null) throw finishError!;
    return finishAnswer ?? (throw FinishMadeNoRequest());
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Future<void> _loadFonts() async {
  final manifest = jsonDecode(await rootBundle.loadString('FontManifest.json')) as List;
  for (final family in manifest) {
    final loader = FontLoader(family['family'] as String);
    for (final font in family['fonts'] as List) {
      loader.addFont(rootBundle.load(font['asset'] as String));
    }
    await loader.load();
  }
  for (final family in [
    '.SF UI Text',
    '.SF UI Display',
    '.SF Pro Text',
    '.SF Pro Display',
    'SF Pro Display',
    'CupertinoSystemText',
    'CupertinoSystemDisplay',
    'FlutterTest',
    'Roboto'
  ]) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
}

/// The test engine has no system font: text with no family (the toast) names SF Pro here.
ThemeData _evidenceTheme() {
  final theme = buildOmiTheme(brightness: Brightness.dark);
  final toast = theme.snackBarTheme.contentTextStyle ?? theme.textTheme.bodyMedium ?? const TextStyle();
  return theme.copyWith(
    snackBarTheme: theme.snackBarTheme.copyWith(
      contentTextStyle: toast.copyWith(fontFamily: 'SF Pro Display', color: toast.color ?? Colors.white),
    ),
  );
}

TranscriptSegment _segment() => TranscriptSegment(
      id: 's1',
      text: 'Synthetic words for the test.',
      speaker: 'SPEAKER_00',
      isUser: true,
      personId: null,
      start: 0,
      end: 2,
      translations: [],
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(_loadFonts);
  const output = String.fromEnvironment('PHONE_MIC_RENDER_OUTPUT');
  final boundary = GlobalKey();

  Future<void> shoot(WidgetTester tester, String name) async {
    expect(tester.takeException(), isNull, reason: '$name rendered with an exception');
    if (output.isNotEmpty) {
      await tester.runAsync(() async {
        final render = boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
        final image = await render.toImage(pixelRatio: 3);
        final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
        await Directory(output).create(recursive: true);
        await File('$output/$name.png').writeAsBytes(bytes!.buffer.asUint8List());
      });
    }
  }

  /// Home's top rows, as Home stacks them: the Start row, else the one live row.
  Future<void> pump(WidgetTester tester, _FakeCapture capture, {Widget? body}) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = const Size(393, 240);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    await tester.pumpWidget(RepaintBoundary(
      key: boundary,
      child: ChangeNotifierProvider<CaptureProvider>.value(
        value: capture,
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: _evidenceTheme(),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            backgroundColor: OmiColors.surface0,
            body: SafeArea(
              child: body ??
                  ListenableBuilder(
                    listenable: capture,
                    builder: (context, _) => Column(children: [
                      if (capture.liveCaptureSource == null)
                        const HomePhoneMicStartRow()
                      else
                        const HomeLiveRowView(row: HomeLiveRow(HomeLiveKind.capture)),
                    ]),
                  ),
            ),
          ),
        ),
      ),
    ));
    await tester.pump();
  }

  group('Home Start', () {
    testWidgets('shows Record with Phone Mic and Start while the phone mic is free', (tester) async {
      final capture = _FakeCapture();
      await pump(tester, capture);
      expect(find.byKey(const Key('home_phone_mic_start_row')), findsOneWidget);
      expect(find.text('Record with Phone Mic'), findsOneWidget);
      expect(find.text('Start'), findsOneWidget);
      await shoot(tester, '001-mobile-ios-home-phone-mic-start');
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('the Start row offers a single screen-reader action that starts the mic', (tester) async {
      final capture = _FakeCapture();
      await pump(tester, capture);
      final button = find.semantics.byLabel('Start, Record with Phone Mic');
      expect(button, findsOneWidget);
      tester.semantics.tap(button);
      await tester.pump();
      expect(capture.starts, 1);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('draws nothing while another owner holds capture', (tester) async {
      final capture = _FakeCapture()..canStartPhoneMic = false;
      await pump(tester, capture, body: const Column(children: [HomePhoneMicStartRow()]));
      expect(find.byKey(const Key('home_phone_mic_start_row')), findsNothing);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('Start starts the phone mic once, shows its wait, then the live row replaces it', (tester) async {
      final capture = _FakeCapture()..startGate = Completer<void>();
      await pump(tester, capture);
      await tester.tap(find.byKey(const Key('home_phone_mic_start')));
      await tester.pump();
      // A second tap while starting does nothing.
      await tester.tap(find.byKey(const Key('home_phone_mic_start_row')), warnIfMissed: false);
      await tester.pump();
      expect(capture.starts, 1);
      expect(find.byType(OmiSpinner), findsOneWidget);
      await tester.pump(const Duration(milliseconds: 300));
      await shoot(tester, '002-mobile-ios-home-phone-mic-starting');

      capture.startGate!.complete();
      await tester.pump();
      await tester.pump();
      expect(find.byKey(const Key('home_phone_mic_start_row')), findsNothing);
      expect(find.byKey(const Key('home_live_row')), findsOneWidget);
      // The phone mic has no pendant link to verify: it reads Listening, not Connecting.
      expect(find.text('Listening'), findsWidgets);
      await shoot(tester, '003-mobile-ios-home-phone-mic-live-row');
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('a Start that fails says so with Retry and keeps the row', (tester) async {
      final capture = _FakeCapture()..startError = StateError('mic denied');
      await pump(tester, capture);
      await tester.tap(find.byKey(const Key('home_phone_mic_start')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.textContaining('Something went wrong'), findsOneWidget);
      expect(find.text('Try Again'), findsOneWidget);
      expect(find.byKey(const Key('home_phone_mic_start_row')), findsOneWidget);
      await shoot(tester, '004-mobile-ios-home-phone-mic-start-failed');

      capture.startError = null;
      await tester.tap(find.text('Try Again'));
      await tester.pump();
      await tester.pump();
      expect(capture.starts, 2);
      expect(find.byKey(const Key('home_live_row')), findsOneWidget);
      await tester.pump(const Duration(seconds: 10));
      debugDefaultTargetPlatformOverride = null;
    });
  });

  group('Finish is the phone mic\'s one stop', () {
    Future<FinishOutcome> finish(WidgetTester tester, _FakeCapture capture) async {
      late BuildContext ctx;
      await pump(tester, capture, body: Builder(builder: (context) {
        ctx = context;
        return const SizedBox.shrink();
      }));
      FinishOutcome? outcome;
      unawaited(finishLiveCapture(ctx, capture).then((o) => outcome = o));
      await tester.pump();
      await tester.pump();
      debugDefaultTargetPlatformOverride = null;
      return outcome!;
    }

    testWidgets('a phone-mic Finish with zero words still sends the Finish, once', (tester) async {
      final capture = _FakeCapture()
        ..liveCaptureSource = 'phone'
        ..canStartPhoneMic = false;
      final outcome = await finish(tester, capture);
      // No request made: saved for later, as the existing contract says.
      expect(outcome, isA<FinishSavedForLater>());
      expect(capture.finishes, 1);
      expect(capture.stops, 0);
      expect(capture.liveCaptureSource, isNull);
    });

    testWidgets('a failed phone-mic Finish reports failed and never stops the phone a second way', (tester) async {
      final capture = _FakeCapture()
        ..liveCaptureSource = 'phone'
        ..segments = [_segment()]
        ..finishError = const MicrophoneCustodyUnconfirmed('failed to persist audio');
      final outcome = await finish(tester, capture);
      expect((outcome as FinishFailed).reason, FinishFailure.custodyUnconfirmed);
      expect(capture.finishes, 1);
      expect(capture.stops, 0);
      expect(capture.starts, 0);
    });

    testWidgets('a pendant Finish with nothing heard is unchanged: no request, nothing new', (tester) async {
      final capture = _FakeCapture()..liveCaptureSource = 'omi';
      final outcome = await finish(tester, capture);
      expect(outcome, isA<FinishNothingNew>());
      expect(capture.finishes, 0);
      expect(capture.stops, 0);
    });

    test('detail End on a phone capture is one Finish that names the conversation', () async {
      final capture = _FakeCapture()
        ..liveCaptureSource = 'phone'
        ..finishAnswer = const InProgressProcessOutcome(absence: ProcessAbsence.notFound);
      final outcome = await finishPhoneCapture(capture, liveConversationId: 'live-1');
      expect(outcome, isA<FinishNothingNew>());
      expect(capture.finishes, 1);
      expect(capture.finishedLiveId, 'live-1');
      expect(capture.stops, 0);
    });

    test('detail End: no request is saved for later, a failure is failed', () async {
      final saved = _FakeCapture()..liveCaptureSource = 'phone';
      expect(await finishPhoneCapture(saved, liveConversationId: 'live-1'), isA<FinishSavedForLater>());
      final failed = _FakeCapture()
        ..liveCaptureSource = 'phone'
        ..finishError = const MicrophoneCustodyUnconfirmed('failed to persist audio');
      final outcome = await finishPhoneCapture(failed, liveConversationId: 'live-1');
      expect((outcome as FinishFailed).reason, FinishFailure.custodyUnconfirmed);
      expect(failed.finishes, 1);
      expect(failed.starts, 0);
    });
  });

  testWidgets('a denied microphone says so with Open Settings, not Try Again', (tester) async {
    final capture = _FakeCapture()..startError = const MicrophonePermissionDenied();
    await pump(tester, capture);
    await tester.tap(find.byKey(const Key('home_phone_mic_start')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('Allow the microphone to record.'), findsOneWidget);
    expect(find.text('Open Settings'), findsOneWidget);
    expect(find.text('Try Again'), findsNothing);
    expect(find.byKey(const Key('home_phone_mic_start_row')), findsOneWidget);
    await shoot(tester, '005-mobile-ios-home-phone-mic-permission-denied');
    await tester.pump(const Duration(seconds: 10));
    debugDefaultTargetPlatformOverride = null;
  });
}
