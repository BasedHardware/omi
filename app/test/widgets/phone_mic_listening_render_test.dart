import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/episodes/finished_capture_page.dart';
import 'package:omi/pages/episodes/live_episode_page.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/other/temp.dart';

import '../helpers/sfpro_font_fixtures.dart';

/// SCA-6403: the Listening page of a phone-mic recording, whose Finish is the phone's one Stop.
/// Renders it on an iPhone-sized screen with the app's real fonts, then taps Finish and checks it
/// is one Finish request that ends the phone capture. With
/// `--dart-define=PHONE_MIC_RENDER_OUTPUT=<dir>` it also writes the PNG used as PR evidence.

class _StubDeviceProvider extends ChangeNotifier implements DeviceProvider {
  @override
  bool get havingNewFirmware => false;

  @override
  BtDevice? get connectedDevice => null;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _StubConnectivityProvider extends ChangeNotifier implements ConnectivityProvider {
  @override
  bool get isConnected => true;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _NoopBle implements CaptureBleListeners {
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}

  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

class _PhoneSync {
  int getInFlightSeconds() => 0;
  List<dynamic> getSessionUnsyncedWals(int start) => const [];
  List<dynamic> getSessionWals(int start) => const [];
  Future<void> finalizeCurrentSession() async {}
}

class _Syncs {
  final phone = _PhoneSync();
}

class _Wal implements IWalService {
  @override
  dynamic getSyncs() => _Syncs();

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// The real CaptureProvider as a phone-mic capture, with Process Now faked: like the controller, the
/// Finish stops the phone and moves its lines aside before the server answers.
class _PhoneCapture extends CaptureProvider {
  _PhoneCapture()
      : super(
          walService: _Wal(),
          connectivity: CaptureConnectivityBoundary(
            initiallyConnected: true,
            changes: const Stream.empty(),
            isConnected: () => true,
          ),
          bleListeners: _NoopBle(),
          inProgressConversationLoader: () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        ) {
    segments = [
      _segment('s1', 'Let us move the design review to Thursday morning.', 0),
      _segment('s2', 'Thursday works. I will send the agenda tonight.', 4),
    ];
  }

  var finishes = 0;
  var stops = 0;
  bool _phoneLive = true;

  @override
  String? get liveCaptureSource => _phoneLive ? 'phone' : null;

  @override
  bool get localPreviewAdmitted => false;

  @override
  Future<void> stopPhoneMic() async => stops++;

  @override
  void noteClientFinish() => lastClientFinish = (at: DateTime.now(), previewWords: 0, previewSession: 1);

  @override
  Future<InProgressProcessOutcome> finishCaptureWithOutcome({String? liveConversationId}) async {
    finishes++;
    segments = [];
    _phoneLive = false;
    notifyListeners();
    await Future<void>.delayed(const Duration(milliseconds: 10));
    return InProgressProcessOutcome(
        response: CreateConversationResponse(messages: const [], conversation: _recordingDoc('rec-1')));
  }
}

TranscriptSegment _segment(String id, String text, double start) => TranscriptSegment(
      id: id,
      text: text,
      speaker: 'SPEAKER_00',
      isUser: id == 's1',
      personId: null,
      start: start,
      end: start + 3,
      translations: const [],
    );

ServerConversation _recordingDoc(String id) => ServerConversation.fromJson({
      'id': id,
      'created_at': '2026-12-02T10:00:00Z',
      'started_at': '2026-12-02T10:00:00Z',
      'finished_at': '2026-12-02T10:10:00Z',
      'source': 'phone',
      'status': 'processing',
      'recording': true,
      'structured': {'title': ''},
      'transcript_segments': const [],
    });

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

ThemeData _evidenceTheme() {
  final theme = buildOmiTheme(brightness: Brightness.dark);
  return theme.copyWith(
    appBarTheme: theme.appBarTheme.copyWith(
      titleTextStyle: theme.appBarTheme.titleTextStyle?.copyWith(fontFamily: 'SF Pro Display'),
    ),
  );
}

void main() {
  // Exercise the earlier layout selected by the remote off switch.
  setUp(() => ExperimentalDesign.debugOverride = false);
  tearDown(() => ExperimentalDesign.debugOverride = null);

  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(_loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });
  const output = String.fromEnvironment('PHONE_MIC_RENDER_OUTPUT');
  final boundary = GlobalKey();

  testWidgets('the phone recording\'s Listening page: Finish is its Stop, one Finish request', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    final capture = _PhoneCapture();
    final home = HomeProvider()..setIndex(HomeProvider.homeTab);
    final device = _StubDeviceProvider();
    final connectivity = _StubConnectivityProvider();
    final usage = UsageProvider();
    addTearDown(home.dispose);
    addTearDown(capture.dispose);
    addTearDown(device.dispose);
    addTearDown(connectivity.dispose);
    addTearDown(usage.dispose);

    await tester.pumpWidget(RepaintBoundary(
      key: boundary,
      child: MultiProvider(
        providers: [
          ChangeNotifierProvider<HomeProvider>.value(value: home),
          ChangeNotifierProvider<CaptureProvider>.value(value: capture),
          ChangeNotifierProvider<DeviceProvider>.value(value: device),
          ChangeNotifierProvider<ConnectivityProvider>.value(value: connectivity),
          ChangeNotifierProvider<UsageProvider>.value(value: usage),
        ],
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: _evidenceTheme(),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Builder(
            builder: (context) => Scaffold(
              body: Center(
                child: TextButton(
                  onPressed: () => routeToPage(context, const LiveEpisodePage()),
                  child: const Text('home'),
                ),
              ),
            ),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('home'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 600));

    expect(find.byType(LiveEpisodePage), findsOneWidget);
    final finish = find.byKey(const Key('process_now_button'));
    expect(finish, findsOneWidget);
    expect(find.descendant(of: finish, matching: find.text('Finish')), findsOneWidget);
    expect(find.textContaining('design review', findRichText: true), findsWidgets);
    expect(tester.takeException(), isNull);
    if (output.isNotEmpty) {
      // The transcript names a family the test engine lacks: paint it in the SF Pro fixture.
      _paintProductFont(boundary.currentContext!.findRenderObject()!);
      await tester.pump();
      await tester.runAsync(() async {
        final render = boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
        final image = await render.toImage(pixelRatio: 3);
        final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
        await Directory(output).create(recursive: true);
        await File('$output/006-mobile-ios-phone-mic-listening-finish.png').writeAsBytes(bytes!.buffer.asUint8List());
      });
    }

    await tester.tap(finish);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 20));
    await tester.pump(const Duration(milliseconds: 400));
    expect(capture.finishes, 1, reason: 'Finish is one request, which stops the phone');
    expect(capture.stops, 0, reason: 'the UI never stops the phone a second way');
    expect(capture.liveCaptureSource, isNull);
    expect(find.byType(FinishedCapturePage), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    debugDefaultTargetPlatformOverride = null;
  });
}

/// Repaints every paragraph in the SF Pro fixture, so text styled with a family the test engine
/// lacks does not render as boxes in the evidence (as `live_preview_render_test.dart` does).
void _paintProductFont(RenderObject object) {
  if (object is RenderParagraph) object.text = _productFont(object.text);
  object.visitChildren(_paintProductFont);
  object.markNeedsPaint();
}

InlineSpan _productFont(InlineSpan span) {
  if (span is! TextSpan) return span;
  final style = span.style ?? const TextStyle();
  final family = style.fontFamily;
  if (family != null && (family.startsWith('packages/') || family.contains('Icons'))) return span;
  return TextSpan(
    text: span.text,
    style: style.copyWith(fontFamily: 'SF Pro Display'),
    children: span.children?.map(_productFont).toList(),
    recognizer: span.recognizer,
    semanticsLabel: span.semanticsLabel,
    locale: span.locale,
  );
}
