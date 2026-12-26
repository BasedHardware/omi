import 'dart:async';
import 'dart:collection';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/gen/assets.gen.dart';
import 'package:omi/gen/siri_pigeon.g.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/home/home_navigation.dart';
import 'package:omi/pages/conversations/home/home_live_rows.dart';
import 'package:omi/pages/conversations/home/home_model.dart';
import 'package:omi/pages/conversations/widgets/live_running_length.dart';
import 'package:omi/pages/home/widgets/battery_info_widget.dart';
import 'package:omi/pages/home/widgets/device_glyph.dart';
import 'package:omi/pages/home/widgets/phone_mic_sheet.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart' show removeAccessoryDevice;
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/pages/episodes/finish_capture.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';
import 'package:omi/services/capture/finish_outcome.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/siri_integration.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/sockets/local_stt_failure.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/enums.dart';

import '../../helpers/sfpro_font_fixtures.dart';

/// SCA-6403: the phone mic's one Start (the sheet behind a disconnected or unpaired device pill), the
/// pill that stands for it while it records, and the shared Finish, the one operation that stops it. With `--dart-define=PHONE_MIC_RENDER_OUTPUT=<dir>` it also writes
/// the PNGs used as PR evidence.

/// The header pill's device states: [paired] null for no pendant at all; [connectedDevice] set when
/// a test brings the pendant back.
class _FakeDevice extends ChangeNotifier implements DeviceProvider {
  @override
  bool get havingNewFirmware => false;

  _FakeDevice({this.paired});
  BtDevice? paired;
  @override
  BtDevice? connectedDevice;
  @override
  bool get isConnected => connectedDevice != null;
  @override
  BtDevice? get capabilityNormalizedDevice => connectedDevice;
  @override
  BtDevice? get pairedDevice => paired;

  /// Who [paired] was loaded for; null is whoever is signed in.
  String? pairedFor;
  @override
  BtDevice? get accountPairedDevice => pairedFor == null || pairedFor == SharedPreferencesUtil().uid ? paired : null;
  @override
  bool isConnecting = false;
  @override
  int displayBatteryLevel = -1;

  /// The sheet's Connect: shows as connecting until its attempt ends (two seconds, or [hang] until
  /// a test completes it).
  int userReconnects = 0;
  Completer<void>? hang;
  @override
  Future<void> reconnectSavedDeviceFromUser(String trigger) async {
    userReconnects++;
    isConnecting = true;
    notifyListeners();
    await (hang?.future ?? Future<void>.delayed(const Duration(seconds: 2)));
    isConnecting = false;
    notifyListeners();
  }

  @override
  bool get isCharging => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// The real provider, so what it offers Home is the app's own answer; only Connect is counted, not run.
class _RealDevice extends DeviceProvider {
  _RealDevice() : super(deviceInfoConnectionLoader: (_) async => null);
  int userReconnects = 0;
  @override
  Future<void> reconnectSavedDeviceFromUser(String trigger) async => userReconnects++;
}

/// Counts every look at its elements.
class _CountedList extends ListBase<String> {
  _CountedList(this._items);
  final List<String> _items;
  int reads = 0;
  @override
  int get length => _items.length;
  @override
  set length(int value) => throw UnsupportedError('read only');
  @override
  String operator [](int index) {
    reads++;
    return _items[index];
  }

  @override
  void operator []=(int index, String value) => throw UnsupportedError('read only');
}

class _Offline extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [ConnectivityResult.none];
  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

/// Only what the sheet, the pill, the live row and Finish read; the real provider needs the capture stack.
class _FakeCapture extends ChangeNotifier implements CaptureProvider {
  @override
  bool canStartPhoneMic = true;
  bool _starting = false;
  @override
  bool get showPhoneMicStart => _starting || canStartPhoneMic;
  @override
  DateTime? liveCaptureStartedAt;
  @override
  DateTime? get liveWindowStartedAt => liveCaptureStartedAt;
  @override
  String? liveCaptureSource;
  @override
  RecordingState recordingState = RecordingState.stop;
  @override
  bool isPaused = false;
  @override
  bool get pausePending => false;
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
    _starting = true;
    canStartPhoneMic = false;
    notifyListeners();
    final gate = startGate;
    try {
      if (gate != null) await gate.future;
      if (startError != null) {
        canStartPhoneMic = true;
        throw startError!;
      }
    } finally {
      _starting = false;
    }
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

  int pendantStarts = 0;
  bool pendantStartUserInitiated = false;
  @override
  bool get isPendantBatchRecording => false;
  @override
  bool get isPendantAwaitingReconnect => false;
  @override
  Future<void> streamDeviceRecording({BtDevice? device, bool userInitiated = false}) async {
    pendantStartUserInitiated = userInitiated;
    pendantStarts++;
    liveCaptureSource = 'omi';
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
ThemeData _evidenceTheme([Brightness brightness = Brightness.dark]) {
  final theme = buildOmiTheme(brightness: brightness);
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

  /// A bare test page; the Finish tests mount only a context.
  Future<void> pump(WidgetTester tester, _FakeCapture capture, {required Widget body}) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = const Size(393, 240);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    await tester.pumpWidget(ChangeNotifierProvider<CaptureProvider>.value(
      value: capture,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(body: body),
      ),
    ));
    await tester.pump();
  }

  /// Home's header as the app draws it (the device pill on the left), above the live row Home
  /// shows while the phone records. [paired] null is a user with no pendant.
  Future<void> pumpHeader(WidgetTester tester, _FakeCapture capture,
      {BtDevice? paired,
      DeviceProvider Function()? provider,
      Map<String, Object> prefs = const {},
      double height = 520,
      Brightness brightness = Brightness.dark}) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    SharedPreferences.setMockInitialValues(prefs);
    await SharedPreferencesUtil.init();
    tester.view.physicalSize = Size(393, height);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(brightness);
    addTearDown(() => OmiColors.active = OmiColors.forBrightness(Brightness.dark));
    await tester.pumpWidget(RepaintBoundary(
      key: boundary,
      child: MultiProvider(
        providers: [
          ChangeNotifierProvider<CaptureProvider>.value(value: capture),
          ChangeNotifierProvider<DeviceProvider>.value(value: provider?.call() ?? _FakeDevice(paired: paired)),
          ChangeNotifierProvider(create: (_) => HomeProvider()),
        ],
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: _evidenceTheme(brightness),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            backgroundColor: OmiColors.surface0,
            appBar: AppBar(
              backgroundColor: OmiColors.surface0,
              automaticallyImplyLeading: false,
              // The test engine has no system font; the pill's unnamed family resolves to SF Pro here.
              title: const DefaultTextStyle(
                style: TextStyle(fontFamily: 'SF Pro Display'),
                child: Align(alignment: Alignment.centerLeft, child: BatteryInfoWidget()),
              ),
            ),
            body: ListenableBuilder(
              listenable: capture,
              builder: (context, _) => Column(children: [
                if (capture.liveCaptureSource != null) const HomeLiveRowView(row: HomeLiveRow(HomeLiveKind.capture)),
              ]),
            ),
          ),
        ),
      ),
    ));
    await tester.pump();
    // Asset images decode off the fake clock: load the pendant glyph before any screenshot.
    {
      final glyph = AssetImage(paired != null
          ? DeviceUtils.getDeviceImagePath(
              deviceType: paired.type, modelNumber: paired.modelNumber, deviceName: paired.name)
          : Assets.images.logoTransparent.path);
      await tester.runAsync(() => precacheImage(glyph, tester.element(find.byType(BatteryInfoWidget))));
      await tester.pump();
    }
  }

  final omi = BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
  final pill = find.byType(BatteryInfoWidget);
  final sheet = find.byKey(const Key('phone_mic_sheet'));
  final record = find.byKey(const Key('phone_mic_sheet_start'));

  Future<void> openSheet(WidgetTester tester) async {
    await tester.tap(pill);
    await tester.pumpAndSettle();
  }

  _FakeDevice device(WidgetTester tester) => tester.element(pill).read<DeviceProvider>() as _FakeDevice;
  final connect = find.byKey(const Key('phone_mic_sheet_reconnect'));
  final title = find.byKey(const Key('phone_mic_sheet_title'));
  final status = find.byKey(const Key('phone_mic_sheet_status'));
  String textOf(WidgetTester tester, Finder f) => tester.widget<Text>(f).data!;
  bool glyphAway(WidgetTester tester, Finder within) =>
      tester.widget<DeviceGlyph>(find.descendant(of: within, matching: find.byType(DeviceGlyph))).away;

  /// The sheet's spinners never settle: tap, then wait out the sheet's arrival.
  Future<void> openBusySheet(WidgetTester tester) async {
    await tester.tap(pill);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 600));
  }

  group('The header pill', () {
    testWidgets('away: the greyed pendant and "Not connected", no slash and no ring', (tester) async {
      await pumpHeader(tester, _FakeCapture(), paired: omi);
      expect(find.descendant(of: pill, matching: find.text('Not connected')), findsOneWidget);
      expect(find.text('Disconnected'), findsNothing);
      expect(glyphAway(tester, pill), isTrue);
      expect(find.descendant(of: pill, matching: find.byType(OmiActivityRing)), findsNothing);
      expect(find.descendant(of: pill, matching: find.byType(CustomPaint)), findsNothing);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('connected: full colour and the battery, no ring around the pendant', (tester) async {
      await pumpHeader(tester, _FakeCapture(), paired: omi);
      device(tester)
        ..connectedDevice = omi
        ..displayBatteryLevel = 82
        ..notifyListeners();
      await tester.pump();
      expect(find.descendant(of: pill, matching: find.text('82%')), findsOneWidget);
      expect(glyphAway(tester, pill), isFalse);
      expect(find.descendant(of: pill, matching: find.byType(OmiActivityRing)), findsNothing);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('every pill state stays one line at the largest text size', (tester) async {
      final capture = _FakeCapture();
      await pumpHeader(tester, capture, paired: omi);
      tester.platformDispatcher.textScaleFactorTestValue = 3.0;
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      void oneLine(String state) {
        expect(tester.takeException(), isNull, reason: state);
        final texts = tester.widgetList<Text>(find.descendant(of: pill, matching: find.byType(Text)));
        expect(texts, isNotEmpty, reason: state);
        for (final text in texts) {
          expect(text.maxLines, 1, reason: '$state: "${text.data}"');
          expect(text.softWrap, isFalse, reason: '$state: "${text.data}"');
        }
        // 36pt pill inside a 44pt target: never taller, so never two rows.
        expect(tester.getSize(pill).height, lessThanOrEqualTo(44), reason: state);
      }

      await tester.pump();
      oneLine('away');
      device(tester)
        ..isConnecting = true
        ..notifyListeners();
      await tester.pump();
      oneLine('connecting');
      device(tester)
        ..isConnecting = false
        ..connectedDevice = omi
        ..displayBatteryLevel = 82
        ..notifyListeners();
      await tester.pump();
      oneLine('connected');
      device(tester)
        ..connectedDevice = null
        ..notifyListeners();
      capture
        ..liveCaptureSource = 'phone'
        ..recordingState = RecordingState.record
        ..liveCaptureStartedAt = DateTime.now().subtract(const Duration(minutes: 12))
        ..notifyListeners();
      await tester.pump();
      oneLine('phone recording');
      debugDefaultTargetPlatformOverride = null;
    });
  });

  // A cold start: the pairing is on disk and nothing has hydrated the provider yet.
  group('Saved pendant before hydration', () {
    BtDevice pendant(String id) =>
        BtDevice(id: id, name: 'Omi', type: DeviceType.omi, rssi: -40, locator: DeviceLocator.bluetooth(deviceId: id));
    final savedOmi = pendant('omi-1');
    Map<String, Object> saved({String owner = 'u1', BtDevice? device}) => {
          'uid': 'u1',
          'btDevice': jsonEncode((device ?? savedOmi).toJson()),
          'btDevices': [jsonEncode((device ?? savedOmi).toJson())],
          'pairedDeviceIds:$owner': ['OMI-1'],
        };
    final connectDevice = find.byKey(const Key('phone_mic_sheet_connect'));

    // [inMemory] is what the provider holds: null before hydration, empty after one that found nothing.
    for (final (name, inMemory) in [('no hydration yet', null), ('a stale empty state', BtDevice.empty())]) {
      testWidgets('$name: the first tap offers Connect for the saved pendant, then the phone', (tester) async {
        await pumpHeader(tester, _FakeCapture(), paired: inMemory, prefs: saved(), height: 620);
        expect(find.descendant(of: pill, matching: find.text('Not connected')), findsOneWidget);
        expect(glyphAway(tester, pill), isTrue);
        await openSheet(tester);
        expect(textOf(tester, title), 'Omi');
        expect(connectDevice, findsNothing);
        expect(tester.getTopLeft(connect).dy, lessThan(tester.getTopLeft(record).dy));
        // The same reconnect the hydrated pill uses, once.
        await tester.tap(connect);
        await tester.pump();
        expect(device(tester).userReconnects, 1);
        await tester.pump(PhoneMicSheet.minimumWait);
        await tester.pumpAndSettle();
        expect(find.descendant(of: connect, matching: find.text('Try Again')), findsOneWidget);
        debugDefaultTargetPlatformOverride = null;
      });
    }

    testWidgets('the phone still starts from that sheet', (tester) async {
      final capture = _FakeCapture();
      await pumpHeader(tester, capture, prefs: saved(), height: 620);
      await openSheet(tester);
      await tester.tap(record);
      await tester.pump();
      expect(capture.starts, 1);
      expect(device(tester).userReconnects, 0);
      await tester.pump(const Duration(seconds: 1));
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('hydrating, connecting and connected read as they did', (tester) async {
      await pumpHeader(tester, _FakeCapture(), prefs: saved());
      device(tester)
        ..isConnecting = true
        ..notifyListeners();
      await tester.pump();
      expect(find.descendant(of: pill, matching: find.text('Connecting…')), findsOneWidget);
      device(tester)
        ..isConnecting = false
        ..paired = omi
        ..notifyListeners();
      await tester.pump();
      expect(find.descendant(of: pill, matching: find.text('Not connected')), findsOneWidget);
      device(tester)
        ..connectedDevice = omi
        ..displayBatteryLevel = 82
        ..notifyListeners();
      await tester.pump();
      expect(find.descendant(of: pill, matching: find.text('82%')), findsOneWidget);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('a pendant another account paired stays Connect, with the phone first', (tester) async {
      await pumpHeader(tester, _FakeCapture(), prefs: saved(owner: 'someone-else'), height: 620);
      expect(find.descendant(of: pill, matching: find.text('Connect')), findsOneWidget);
      await openSheet(tester);
      expect(connect, findsNothing);
      expect(tester.getTopLeft(record).dy, lessThan(tester.getTopLeft(connectDevice).dy));
      debugDefaultTargetPlatformOverride = null;
    });

    final pillSaysSaved = find.descendant(of: pill, matching: find.text('Not connected'));
    final pillSaysConnect = find.descendant(of: pill, matching: find.text('Connect'));

    for (final (name, device) in [
      ('no locator', omi),
      (
        'another pendant\'s locator',
        BtDevice(
            id: 'omi-1',
            name: 'Omi',
            type: DeviceType.omi,
            rssi: 0,
            locator: DeviceLocator.bluetooth(deviceId: 'omi-2'))
      ),
      ('an unsupported type', savedOmi.copyWith(type: DeviceType.limitless)),
    ]) {
      testWidgets('$name: Connect would not reach it, so the phone stays first', (tester) async {
        await pumpHeader(tester, _FakeCapture(), prefs: saved(device: device), height: 620);
        expect(pillSaysConnect, findsOneWidget);
        await openSheet(tester);
        expect(connect, findsNothing);
        expect(tester.getTopLeft(record).dy, lessThan(tester.getTopLeft(connectDevice).dy));
        debugDefaultTargetPlatformOverride = null;
      });
    }

    final prefs = SharedPreferencesUtil();
    // The provider holds no device in any of these and says nothing: only storage changes.
    final losses = <String, Future<void> Function()>{
      'Forget': () => prefs.btDeviceForget('omi-1'),
      'Remove From Omi': () async {
        final original = AccessorySetup.instance;
        AccessorySetup.instance = AccessorySetup(
            isIOS: true,
            invoke: (method, [args]) async => method == 'isSupported' ? true : {'removed': true},
            debugLog: (_) {});
        try {
          expect(await removeAccessoryDevice(savedOmi), isTrue);
        } finally {
          AccessorySetup.instance = original;
        }
      },
      'another account': () => prefs.saveString('uid', 'u2'),
      'another account that also connected it': () async {
        await prefs.saveStringList('pairedDeviceIds:u2', ['omi-1']);
        await prefs.saveString('uid', 'u2');
      },
      'an expired session': () async => prefs.clearUserDisplayCache(),
      'a cleared pairing history': () => prefs.remove('pairedDeviceIds:u1'),
      'a replacement pendant': () async {
        await prefs.saveStringList('pairedDeviceIds:u1', ['omi-1', 'omi-2']);
        await prefs.btDeviceSet(pendant('omi-2'));
      },
    };
    // Still a saved pendant of the signed-in account, so the pill keeps showing one.
    const stillSaved = {'another account that also connected it', 'a replacement pendant'};
    for (final MapEntry(key: name, value: lose) in losses.entries) {
      testWidgets('$name: the pill follows with nothing from the provider', (tester) async {
        await pumpHeader(tester, _FakeCapture(), prefs: saved());
        expect(pillSaysSaved, findsOneWidget);
        await tester.runAsync(lose);
        await tester.pump();
        expect(device(tester).paired, isNull);
        expect(stillSaved.contains(name) ? pillSaysSaved : pillSaysConnect, findsOneWidget);
        debugDefaultTargetPlatformOverride = null;
      });

      testWidgets('$name with the sheet open: the phone comes first and nothing reconnects', (tester) async {
        await pumpHeader(tester, _FakeCapture(), prefs: saved(), height: 620);
        await openSheet(tester);
        // A tap that lands before the sheet has redrawn is refused too.
        final stale = tester.widget<OmiButton>(connect).onPressed!;
        final settings = tester.widget<GestureDetector>(find.byKey(const Key('phone_mic_sheet_settings'))).onTap!;
        await tester.runAsync(lose);
        settings();
        stale();
        await tester.pump();
        expect(device(tester).userReconnects, 0);
        expect(connect, findsNothing);
        expect(tester.getTopLeft(record).dy, lessThan(tester.getTopLeft(connectDevice).dy));
        debugDefaultTargetPlatformOverride = null;
      });
    }

    void returnDevice(WidgetTester tester, String id) {
      device(tester)
        ..connectedDevice = pendant(id)
        ..displayBatteryLevel = 82
        ..notifyListeners();
    }

    for (final (change, id) in [
      ('a replacement pendant', 'omi-2'),
      ('an expired session', 'omi-1'),
      ('another account that also connected it', 'omi-1'),
      ('a different connection without a pairing change', 'omi-2'),
    ]) {
      testWidgets('automatic return after $change cannot restore the old card', (tester) async {
        await pumpHeader(tester, _FakeCapture(), prefs: saved(), height: 620);
        await openSheet(tester);
        expect(title, findsOneWidget);
        final lose = losses[change];
        if (lose != null) {
          await tester.runAsync(lose);
          await tester.pump();
          expect(title, findsNothing);
        }
        returnDevice(tester, id);
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        if (change == 'a replacement pendant') await shoot(tester, 'replacement');
        expect(title, findsNothing);
        expect(status, findsNothing);
        expect(find.byKey(const Key('phone_mic_sheet_settings')), findsNothing);
        expect(connectDevice, findsOneWidget);
        await tester.pump(PhoneMicSheet.backHold);
        await tester.pumpAndSettle();
        expect(sheet, findsOneWidget);
        debugDefaultTargetPlatformOverride = null;
      });
    }

    testWidgets('automatic return of the saved Omi shows its battery and closes the sheet', (tester) async {
      await pumpHeader(tester, _FakeCapture(), prefs: saved(), height: 620);
      await openSheet(tester);
      returnDevice(tester, 'omi-1');
      await tester.pump();
      expect(textOf(tester, status), 'Connected · 82%');
      expect(device(tester).userReconnects, 0);
      await tester.pump(const Duration(milliseconds: 300));
      await shoot(tester, 'matching');
      await tester.pump(PhoneMicSheet.backHold);
      await tester.pumpAndSettle();
      expect(sheet, findsNothing);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('a direct switch between connected devices cancels the saved card dismissal', (tester) async {
      await pumpHeader(tester, _FakeCapture(), prefs: saved(), height: 620);
      await openSheet(tester);
      returnDevice(tester, 'omi-1');
      await tester.pump();
      expect(textOf(tester, status), 'Connected · 82%');
      returnDevice(tester, 'omi-2');
      await tester.pump();
      expect(title, findsNothing);
      await tester.pump(PhoneMicSheet.backHold);
      await tester.pumpAndSettle();
      expect(connectDevice, findsOneWidget);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('owner loss during the automatic return cancels the pending dismissal', (tester) async {
      await pumpHeader(tester, _FakeCapture(), prefs: saved(), height: 620);
      await openSheet(tester);
      returnDevice(tester, 'omi-1');
      await tester.pump();
      expect(textOf(tester, status), 'Connected · 82%');
      await tester.runAsync(losses['an expired session']!);
      await tester.pump();
      await tester.pump(PhoneMicSheet.backHold);
      await tester.pumpAndSettle();
      expect(connectDevice, findsOneWidget);
      expect(title, findsNothing);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('a pairing lost while Connect runs drops the device, and Try Again never shows', (tester) async {
      await pumpHeader(tester, _FakeCapture(), prefs: saved(), height: 620);
      await openSheet(tester);
      await tester.tap(connect);
      await tester.pump();
      expect(device(tester).userReconnects, 1);
      await tester.runAsync(losses['Forget']!);
      await tester.pump();
      expect(connect, findsNothing);
      await tester.pump(PhoneMicSheet.minimumWait);
      await tester.pumpAndSettle();
      expect(find.text('Try Again'), findsNothing);
      expect(record, findsOneWidget);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('Home gone under the sheet: Connect is refused and the phone line only closes it', (tester) async {
      final capture = _FakeCapture();
      await pumpHeader(tester, capture, prefs: saved(), height: 620);
      final provider = device(tester);
      await openSheet(tester);
      final stale = tester.widget<OmiButton>(connect).onPressed!;
      final navigator = Navigator.of(tester.element(sheet));
      // Home leaves under the open sheet, as the auth page replaces it on an expired session.
      navigator.replaceRouteBelow(
          anchorRoute: ModalRoute.of(tester.element(sheet))!,
          newRoute: MaterialPageRoute(builder: (_) => const SizedBox()));
      await tester.pumpAndSettle();
      expect(pill, findsNothing);
      stale();
      await tester.pump();
      expect(provider.userReconnects, 0);
      expect(connect, findsNothing);
      await tester.tap(record);
      await tester.pumpAndSettle();
      expect(capture.starts, 0);
      expect(sheet, findsNothing);
      debugDefaultTargetPlatformOverride = null;
    });

    for (final (name, key, value) in <(String, String, Object)>[
      ('a mistyped uid', 'uid', 7),
      ('a mistyped history', 'pairedDeviceIds:u1', 'omi-1'),
      ('a history of other things', 'pairedDeviceIds:u1', <Object>[7]),
      ('a saved device that is not JSON', 'btDevice', 'not-json'),
      ('a saved device that is not an object', 'btDevice', '[1]'),
      ('a mistyped saved device', 'btDevice', true),
      ('a malformed locator', 'btDevice', '{"id":"omi-1","type":"omi","locator":{"kind":0,"extras":7}}'),
    ]) {
      testWidgets('$name: Home shows Connect and writes nothing', (tester) async {
        // Start-up has its own repair of `uid`; the bad value lands after it.
        await pumpHeader(tester, _FakeCapture(), prefs: saved());
        SharedPreferences.setMockInitialValues({...saved(), key: value});
        final stored = SharedPreferencesUtil.rawPreferences!;
        await stored.reload();
        Map<String, Object?> contents() => {for (final key in stored.getKeys()) key: stored.get(key)};
        final before = contents();
        expect(before[key], value);
        device(tester)
          ..paired = BtDevice.empty()
          ..notifyListeners();
        await tester.pump();
        expect(pillSaysConnect, findsOneWidget);
        await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 20)));
        await tester.pump();
        await stored.reload();
        expect(contents(), before);
        debugDefaultTargetPlatformOverride = null;
      });
    }
  });

  // The running app already holds the pendant when the account changes; nothing relaunches.
  group('Loaded pendant after an account change', () {
    final prefs = SharedPreferencesUtil();
    final pillSaysAway = find.descendant(of: pill, matching: find.text('Not connected'));
    final pillSaysConnect = find.descendant(of: pill, matching: find.text('Connect'));
    final connectDevice = find.byKey(const Key('phone_mic_sheet_connect'));
    final onDisk = {'uid': 'a', 'btDevice': jsonEncode(omi.toJson())};

    void phoneFirst(WidgetTester tester) {
      expect(title, findsNothing);
      expect(connect, findsNothing);
      expect(tester.getTopLeft(record).dy, lessThan(tester.getTopLeft(connectDevice).dy));
    }

    for (final (name, uid) in [('another account', 'b'), ('signed out', '')]) {
      testWidgets('$name: the pill and the first tap offer Connect and the phone', (tester) async {
        await pumpHeader(tester, _FakeCapture(), paired: omi, prefs: onDisk, height: 620);
        device(tester).pairedFor = 'a';
        expect(pillSaysAway, findsOneWidget);
        await tester.runAsync(() => prefs.saveString('uid', uid));
        await tester.pump();
        expect(pillSaysConnect, findsOneWidget);
        await openSheet(tester);
        phoneFirst(tester);
        expect(prefs.btDevice.id, omi.id);
        debugDefaultTargetPlatformOverride = null;
      });

      testWidgets('$name: a tap that lands before the redraw is checked too', (tester) async {
        await pumpHeader(tester, _FakeCapture(), paired: omi, prefs: onDisk, height: 620);
        device(tester).pairedFor = 'a';
        final stale = tester
            .widget<GestureDetector>(find.descendant(of: pill, matching: find.byType(GestureDetector)).first)
            .onTap!;
        await tester.runAsync(() => prefs.saveString('uid', uid));
        stale();
        await tester.pumpAndSettle();
        phoneFirst(tester);
        debugDefaultTargetPlatformOverride = null;
      });

      testWidgets('$name with the sheet open: the pendant goes and nothing reconnects', (tester) async {
        await pumpHeader(tester, _FakeCapture(), paired: omi, prefs: onDisk, height: 620);
        device(tester).pairedFor = 'a';
        await openSheet(tester);
        expect(textOf(tester, title), 'Omi');
        final stale = tester.widget<OmiButton>(connect).onPressed!;
        await tester.runAsync(() => prefs.saveString('uid', uid));
        stale();
        await tester.pump();
        expect(device(tester).userReconnects, 0);
        phoneFirst(tester);
        debugDefaultTargetPlatformOverride = null;
      });
    }

    testWidgets('the same account reconnects as before', (tester) async {
      await pumpHeader(tester, _FakeCapture(), paired: omi, prefs: onDisk, height: 620);
      device(tester).pairedFor = 'a';
      await tester.runAsync(() => prefs.saveString('uid', 'a'));
      await tester.pump();
      expect(pillSaysAway, findsOneWidget);
      await openSheet(tester);
      await tester.tap(connect);
      await tester.pump();
      expect(device(tester).userReconnects, 1);
      device(tester)
        ..connectedDevice = omi
        ..displayBatteryLevel = 82
        ..notifyListeners();
      await tester.pump();
      expect(textOf(tester, status), 'Connected · 82%');
      await tester.pump(PhoneMicSheet.backHold);
      await tester.pump(PhoneMicSheet.minimumWait);
      await tester.pumpAndSettle();
      expect(sheet, findsNothing);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('a connected pendant keeps its battery pill through the change', (tester) async {
      await pumpHeader(tester, _FakeCapture(), paired: omi, prefs: onDisk);
      device(tester)
        ..pairedFor = 'a'
        ..connectedDevice = omi
        ..displayBatteryLevel = 82
        ..notifyListeners();
      await tester.runAsync(() => prefs.saveString('uid', 'b'));
      await tester.pump();
      expect(find.descendant(of: pill, matching: find.text('82%')), findsOneWidget);
      debugDefaultTargetPlatformOverride = null;
    });
  });

  // The running app holds X, loaded from storage, while storage moves on and says nothing to the provider. X and Y
  // were both connected by this account, so only the current selection can tell them apart.
  group('Loaded pendant after the saved device changes', () {
    tearDown(() => debugDefaultTargetPlatformOverride = null);
    setUpAll(() async {
      ConnectivityPlatform.instance = _Offline();
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      try {
        await ServiceManager.init();
      } catch (_) {} // already initialized
    });

    BtDevice pendant(String id, String name) =>
        BtDevice(id: id, name: name, type: DeviceType.omi, rssi: -40, locator: DeviceLocator.bluetooth(deviceId: id));
    final x = pendant('omi-x', 'Omi X');
    final y = pendant('omi-y', 'Omi Y');
    final prefs = SharedPreferencesUtil();
    final pillSaysAway = find.descendant(of: pill, matching: find.text('Not connected'));
    final pillSaysConnect = find.descendant(of: pill, matching: find.text('Connect'));
    final settings = find.byKey(const Key('phone_mic_sheet_settings'));
    final connectDevice = find.byKey(const Key('phone_mic_sheet_connect'));
    _RealDevice real(WidgetTester tester) => tester.element(pill).read<DeviceProvider>() as _RealDevice;

    Future<void> pumpLoaded(WidgetTester tester) async {
      late _RealDevice provider;
      await pumpHeader(tester, _FakeCapture(), provider: () {
        addTearDown(() => provider.dispose());
        return provider = _RealDevice();
      }, prefs: {
        'uid': 'u1',
        'btDevice': jsonEncode(x.toJson()),
        'btDevices': [jsonEncode(x.toJson()), jsonEncode(y.toJson())],
        'pairedDeviceIds:u1': ['omi-x', 'omi-y'],
      }, height: 620);
      await tester.runAsync(provider.getDeviceInfo);
      await tester.pump();
      expect(provider.pairedDevice?.id, x.id);
      expect(pillSaysAway, findsOneWidget);
    }

    /// The link alone, as the pill and the sheet read it.
    void link(WidgetTester tester, BtDevice? device) {
      real(tester)
        ..connectedDevice = device
        ..notifyListeners();
    }

    void phoneFirst(WidgetTester tester) {
      expect(title, findsNothing);
      expect(connect, findsNothing);
      expect(tester.getTopLeft(record).dy, lessThan(tester.getTopLeft(connectDevice).dy));
    }

    Future<void> removeFromOmi() async {
      final original = AccessorySetup.instance;
      AccessorySetup.instance = AccessorySetup(
          isIOS: true,
          invoke: (method, [args]) async => method == 'isSupported' ? true : {'removed': true},
          debugLog: (_) {});
      try {
        expect(await removeAccessoryDevice(x, forgetDevice: (_) async {}), isTrue);
      } finally {
        AccessorySetup.instance = original;
      }
    }

    for (final (name, change, next) in <(String, Future<void> Function(), BtDevice?)>[
      ('Forget', () => prefs.btDeviceForget(x.id), null),
      ('Remove From Omi', removeFromOmi, null),
      ('a replacement', () => prefs.btDeviceSet(y), y),
    ]) {
      testWidgets('$name: a fresh tap offers ${next?.name ?? 'the phone'}', (tester) async {
        await pumpLoaded(tester);
        await tester.runAsync(change);
        await tester.pump();
        expect(real(tester).pairedDevice?.id, x.id, reason: 'the provider was not told');
        expect(next == null ? pillSaysConnect : pillSaysAway, findsOneWidget);
        await openSheet(tester);
        if (next == null) {
          phoneFirst(tester);
        } else {
          expect(textOf(tester, title), next.name);
          await tester.tap(connect);
          await tester.pump();
          expect(real(tester).userReconnects, 1);
          await tester.pump(PhoneMicSheet.minimumWait);
          await tester.pumpAndSettle();
        }
        debugDefaultTargetPlatformOverride = null;
      });

      testWidgets('$name: a pill tap that lands before the redraw opens the phone first', (tester) async {
        await pumpLoaded(tester);
        final stale = tester
            .widget<GestureDetector>(find.descendant(of: pill, matching: find.byType(GestureDetector)).first)
            .onTap!;
        await tester.runAsync(change);
        stale();
        await tester.pumpAndSettle();
        phoneFirst(tester);
        debugDefaultTargetPlatformOverride = null;
      });

      testWidgets('$name with the sheet open: the card goes and its old taps do nothing', (tester) async {
        await pumpLoaded(tester);
        await openSheet(tester);
        expect(textOf(tester, title), x.name);
        final staleConnect = tester.widget<OmiButton>(connect).onPressed!;
        final staleSettings = tester.widget<GestureDetector>(settings).onTap!;
        await tester.runAsync(change);
        staleSettings();
        staleConnect();
        await tester.pump();
        expect(real(tester).userReconnects, 0);
        expect(sheet, findsOneWidget);
        phoneFirst(tester);
        debugDefaultTargetPlatformOverride = null;
      });

      testWidgets('$name while the returned card is closing: the sheet stays', (tester) async {
        await pumpLoaded(tester);
        await openSheet(tester);
        link(tester, x);
        await tester.pump();
        expect(textOf(tester, status), startsWith('Connected'));
        await tester.runAsync(change);
        await tester.pump();
        await tester.pump(PhoneMicSheet.backHold);
        await tester.pumpAndSettle();
        expect(title, findsNothing);
        expect(sheet, findsOneWidget);
        debugDefaultTargetPlatformOverride = null;
      });
    }

    testWidgets('unrelated provider updates read no pairing record, connected or not', (tester) async {
      await pumpLoaded(tester);
      final others = _CountedList(['omi-z']);
      SharedPreferences.setMockInitialValues({
        'uid': 'u1',
        'btDevice': jsonEncode(x.toJson()),
        'pairedDeviceIds:u2': others,
      });
      await SharedPreferencesUtil.rawPreferences!.reload();
      real(tester).notifyListeners();
      await tester.pump();
      expect(pillSaysAway, findsOneWidget, reason: 'nobody is known to have connected it');
      expect(others.reads, isPositive);
      others.reads = 0;
      for (var i = 0; i < 20; i++) {
        real(tester).notifyListeners();
        await tester.pump();
      }
      expect(others.reads, 0);
      // A live pill needs no owner at all, even when a record has just changed.
      link(tester, x);
      await tester.pump();
      await tester.runAsync(() => prefs.saveStringList('pairedDeviceIds:u3', ['omi-z']));
      for (var i = 0; i < 20; i++) {
        real(tester).notifyListeners();
        await tester.pump();
      }
      expect(others.reads, 0);
      debugDefaultTargetPlatformOverride = null;
    });

    for (final (name, loaded, bad) in <(String, bool, Map<String, Object>)>[
      ('a mistyped uid', true, {'uid': 7}),
      ('a mistyped uid with nothing loaded', false, {'uid': 7}),
      (
        'a mistyped history',
        true,
        {
          'pairedDeviceIds:u1': 'omi-x',
          'pairedDeviceIds:u2': [x.id]
        }
      ),
      ('a saved device that is not JSON', true, {'btDevice': 'not-json'}),
      ('a mistyped saved device', true, {'btDevice': true}),
      ('a saved device with no usable id', true, {'btDevice': '{"id":7,"type":"omi"}'}),
    ]) {
      testWidgets('$name: the real provider offers nothing and writes nothing', (tester) async {
        await pumpLoaded(tester);
        if (!loaded) real(tester).pairedDevice = null;
        SharedPreferences.setMockInitialValues({'uid': 'u1', 'btDevice': jsonEncode(x.toJson()), ...bad});
        final stored = SharedPreferencesUtil.rawPreferences!;
        await stored.reload();
        Map<String, Object?> contents() => {for (final key in stored.getKeys()) key: stored.get(key)};
        final before = contents();
        real(tester).notifyListeners();
        await tester.pump();
        expect(pillSaysConnect, findsOneWidget);
        await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 20)));
        await tester.pump();
        await stored.reload();
        expect(contents(), before);
        debugDefaultTargetPlatformOverride = null;
      });
    }

    testWidgets('another live device is not this card\'s success', (tester) async {
      await pumpLoaded(tester);
      await openSheet(tester);
      link(tester, y);
      await tester.pump();
      expect(title, findsNothing);
      await tester.pump(PhoneMicSheet.backHold);
      await tester.pumpAndSettle();
      expect(sheet, findsOneWidget);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('the saved device\'s own return still closes the sheet', (tester) async {
      await pumpLoaded(tester);
      await openSheet(tester);
      await tester.tap(connect);
      await tester.pump();
      expect(real(tester).userReconnects, 1);
      link(tester, x);
      await tester.pump();
      expect(textOf(tester, status), startsWith('Connected'));
      await tester.pump(PhoneMicSheet.backHold);
      await tester.pump(PhoneMicSheet.minimumWait);
      await tester.pumpAndSettle();
      expect(sheet, findsNothing);
      debugDefaultTargetPlatformOverride = null;
    });
  });

  group('Start: the device pill\'s sheet', () {
    tearDown(() => LiveRunningLength.now = () => DateTime.now());

    testWidgets('a disconnected pendant opens the device card: image, name, one status, Connect, then the phone',
        (tester) async {
      final capture = _FakeCapture();
      await pumpHeader(tester, capture, paired: omi, height: 620);
      // Home itself offers nothing: the pill is the one way in.
      expect(find.text('Record with Phone Mic'), findsNothing);
      await openSheet(tester);
      expect(sheet, findsOneWidget);
      expect(find.text('Device Not Connected'), findsNothing);
      expect(textOf(tester, title), 'Omi');
      expect(textOf(tester, status), 'Not connected');
      expect(glyphAway(tester, sheet), isTrue);
      expect(find.descendant(of: connect, matching: find.text('Connect')), findsOneWidget);
      expect(find.descendant(of: record, matching: find.text('Record with Phone Mic')), findsOneWidget);
      // The phone is the quiet line under Connect, and nothing spins around the pendant.
      expect(tester.getTopLeft(connect).dy, lessThan(tester.getTopLeft(record).dy));
      expect(find.descendant(of: sheet, matching: find.byType(OmiActivityRing)), findsNothing);
      await shoot(tester, '001-mobile-ios-disconnected-pill-phone-mic-sheet');
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('the status says since when, from the moment the app saw the link drop', (tester) async {
      await pumpHeader(tester, _FakeCapture(), paired: omi, height: 620);
      await SharedPreferencesUtil().saveString('uid', 'u1');
      PendantAbsence.instance.observeAbsence('u1');
      await openSheet(tester);
      expect(textOf(tester, status), startsWith('Not connected since '));
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('Connect waits on itself, then the image fills and the sheet closes when the pendant is back',
        (tester) async {
      await pumpHeader(tester, _FakeCapture(), paired: omi, height: 620);
      await openSheet(tester);
      await tester.tap(connect);
      await tester.pump();
      expect(textOf(tester, status), 'Connecting…');
      expect(find.descendant(of: connect, matching: find.byType(OmiSpinner)), findsOneWidget);
      expect(sheet, findsOneWidget);
      // The pill under the sheet says the same thing.
      expect(device(tester).userReconnects, 1);
      expect(find.descendant(of: pill, matching: find.text('Connecting…')), findsOneWidget);
      // Let the spinner draw its arc before the evidence frame.
      await tester.pump(const Duration(milliseconds: 350));
      await shoot(tester, '006-mobile-ios-reconnecting-phone-mic-sheet');

      device(tester)
        ..connectedDevice = omi
        ..displayBatteryLevel = 82
        ..notifyListeners();
      await tester.pump();
      expect(textOf(tester, status), 'Connected · 82%');
      expect(glyphAway(tester, sheet), isFalse);
      await tester.pump(const Duration(milliseconds: 300));
      await shoot(tester, '008-mobile-ios-back-phone-mic-sheet');
      await tester.pump(PhoneMicSheet.backHold);
      await tester.pumpAndSettle();
      expect(sheet, findsNothing);
      await tester.pump(PhoneMicSheet.minimumWait);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('an attempt that ends without the pendant says it is not nearby, with Try Again', (tester) async {
      await pumpHeader(tester, _FakeCapture(), paired: omi, height: 620);
      await openSheet(tester);
      await tester.tap(connect);
      await tester.pump();
      await tester.pump(PhoneMicSheet.minimumWait);
      await tester.pumpAndSettle();
      expect(textOf(tester, title), "Omi isn't nearby");
      expect(textOf(tester, status), "Bring it close, or check that it's charged");
      expect(find.descendant(of: connect, matching: find.text('Try Again')), findsOneWidget);
      expect(record, findsOneWidget);
      await shoot(tester, '009-mobile-ios-not-nearby-phone-mic-sheet');
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('an attempt still running past the deadline ends the card in Try Again, which joins it',
        (tester) async {
      await pumpHeader(tester, _FakeCapture(), paired: omi, height: 620);
      device(tester).hang = Completer<void>();
      await openSheet(tester);
      await tester.tap(connect);
      await tester.pump();
      await tester.pump(PhoneMicSheet.attemptTimeout);
      await tester.pumpAndSettle();
      // The transport is still trying (the pill says so), but the card has given its verdict.
      expect(device(tester).isConnecting, isTrue);
      expect(textOf(tester, title), "Omi isn't nearby");
      expect(find.descendant(of: connect, matching: find.text('Try Again')), findsOneWidget);
      await tester.tap(connect);
      await tester.pump();
      expect(textOf(tester, status), 'Connecting…');
      expect(device(tester).userReconnects, 2);
      device(tester).hang!.complete();
      await tester.pump(PhoneMicSheet.minimumWait);
      await tester.pumpAndSettle();
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('the pendant reads its status to a screen reader, and opens Device Settings', (tester) async {
      await pumpHeader(tester, _FakeCapture(), paired: omi, height: 620);
      await openSheet(tester);
      expect(find.semantics.byLabel('Omi, Not connected, Device Settings'), findsOneWidget);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('a reconnect the app runs on its own shows as Connecting, and Connect returns when it ends',
        (tester) async {
      await pumpHeader(tester, _FakeCapture(), paired: omi, height: 620);
      device(tester)
        ..isConnecting = true
        ..notifyListeners();
      await tester.pump();
      expect(find.descendant(of: pill, matching: find.text('Connecting…')), findsOneWidget);
      await openBusySheet(tester);
      expect(textOf(tester, status), 'Connecting…');
      expect(find.descendant(of: connect, matching: find.byType(OmiSpinner)), findsOneWidget);
      device(tester)
        ..isConnecting = false
        ..notifyListeners();
      await tester.pumpAndSettle();
      expect(textOf(tester, status), 'Not connected');
      expect(find.descendant(of: connect, matching: find.text('Connect')), findsOneWidget);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('the sheet reads the same in light mode', (tester) async {
      await pumpHeader(tester, _FakeCapture(), paired: omi, height: 620, brightness: Brightness.light);
      await openSheet(tester);
      expect(sheet, findsOneWidget);
      await shoot(tester, '007-mobile-ios-light-disconnected-phone-mic-sheet');
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('with no pendant at all, Connect opens Record with Phone Mic, then Connect Device', (tester) async {
      final capture = _FakeCapture();
      await pumpHeader(tester, capture);
      expect(find.text('Connect'), findsOneWidget);
      await openSheet(tester);
      expect(record, findsOneWidget);
      expect(find.byKey(const Key('phone_mic_sheet_connect')), findsOneWidget);
      expect(connect, findsNothing);
      expect(find.byKey(const Key('phone_mic_sheet_settings')), findsNothing);
      expect(tester.getTopLeft(record).dy,
          lessThan(tester.getTopLeft(find.byKey(const Key('phone_mic_sheet_connect'))).dy));
      await shoot(tester, '002-mobile-ios-no-device-pill-phone-mic-sheet');
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('the sheet is offered only while the capture layer says the phone may start', (tester) async {
      final capture = _FakeCapture()..canStartPhoneMic = false;
      late BuildContext ctx;
      await pump(tester, capture, body: Builder(builder: (context) {
        ctx = context;
        return const SizedBox.shrink();
      }));
      // Kill switch, call or another owner: the pill goes to the device page as it always did.
      expect(phoneMicSheetAvailable(ctx), isFalse);
      capture
        ..canStartPhoneMic = true
        ..notifyListeners();
      expect(phoneMicSheetAvailable(ctx), isTrue);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('Record starts once, closes the sheet, and the pill becomes Phone with its running length',
        (tester) async {
      final start = DateTime(2026, 12, 3, 9, 41);
      LiveRunningLength.now = () => start.add(const Duration(seconds: 42));
      final capture = _FakeCapture()
        ..startGate = Completer<void>()
        ..liveCaptureStartedAt = start;
      await pumpHeader(tester, capture, paired: omi, height: 620);
      await openSheet(tester);
      await tester.tap(record);
      await tester.pump();
      // A second tap while starting does nothing; the button shows its wait.
      expect(find.descendant(of: record, matching: find.byType(OmiSpinner)), findsOneWidget);
      await tester.tap(record, warnIfMissed: false);
      await tester.pump();
      expect(capture.starts, 1);
      expect(sheet, findsOneWidget);

      capture.startGate!.complete();
      // The live row breathes, so nothing settles: wait out the sheet's close instead.
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 600));
      expect(sheet, findsNothing);
      expect(find.byKey(const Key('phone_mic_recording_pill')), findsOneWidget);
      expect(find.text('Not connected'), findsNothing);
      expect(find.text('Phone'), findsWidgets);
      expect(find.text('0:42'), findsOneWidget);
      expect(find.semantics.byLabel('Listening, Phone'), findsOneWidget);
      expect(find.byKey(const Key('home_live_row')), findsOneWidget);
      // Evidence: just the header and the live row under it.
      tester.view.physicalSize = const Size(393, 200);
      await tester.pump();
      await shoot(tester, '003-mobile-ios-phone-mic-recording-pill');

      // Paused: the same pill, its dot grey.
      capture
        ..isPaused = true
        ..notifyListeners();
      await tester.pump();
      final dot = tester.widget<Icon>(
          find.descendant(of: find.byKey(const Key('phone_mic_recording_pill')), matching: find.byType(Icon)));
      expect(dot.color, OmiColors.textTertiary);
      expect(find.semantics.byLabel('Paused, Phone'), findsOneWidget);
      expect(find.semantics.byLabel('Listening, Phone'), findsNothing);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('the sheet withdraws Record when the capture layer withdraws the phone', (tester) async {
      final capture = _FakeCapture();
      await pumpHeader(tester, capture, paired: omi, height: 620);
      await openSheet(tester);
      expect(record, findsOneWidget);
      capture
        ..canStartPhoneMic = false
        ..notifyListeners();
      await tester.pump();
      expect(record, findsNothing);
      expect(connect, findsOneWidget);
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('a Start that fails closes the sheet and says so with Try Again, which starts again', (tester) async {
      final capture = _FakeCapture()..startError = StateError('mic failed');
      await pumpHeader(tester, capture, paired: omi, height: 620);
      await openSheet(tester);
      await tester.tap(record);
      await tester.pumpAndSettle();
      expect(sheet, findsNothing);
      expect(find.textContaining('Something went wrong'), findsOneWidget);
      expect(find.text('Try Again'), findsOneWidget);
      await shoot(tester, '004-mobile-ios-phone-mic-start-failed');

      capture.startError = null;
      await tester.tap(find.text('Try Again'));
      await tester.pump();
      await tester.pump();
      expect(capture.starts, 2);
      expect(find.byKey(const Key('phone_mic_recording_pill')), findsOneWidget);
      await tester.pump(const Duration(seconds: 10));
      debugDefaultTargetPlatformOverride = null;
    });

    testWidgets('a denied microphone says so with Open Settings, not Try Again', (tester) async {
      final capture = _FakeCapture()..startError = const MicrophonePermissionDenied();
      await pumpHeader(tester, capture, paired: omi, height: 620);
      await openSheet(tester);
      await tester.tap(record);
      await tester.pumpAndSettle();
      expect(sheet, findsNothing);
      expect(find.text('Allow the microphone to record.'), findsOneWidget);
      expect(find.text('Open Settings'), findsOneWidget);
      expect(find.text('Try Again'), findsNothing);
      await shoot(tester, '005-mobile-ios-phone-mic-permission-denied');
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

  group('"Start listening with Omi" shortcut (#29418)', () {
    final siri = SiriIntegration.forTest(SiriIndexApi(), 'owner');

    Future<void> pumpApp(WidgetTester tester, _FakeCapture capture, {BtDevice? connected}) async {
      Future<bool> opener(String route, {bool Function()? canOpen}) async => true;
      HomeNavigation.register(opener);
      addTearDown(() => HomeNavigation.unregister(opener));
      await tester.pumpWidget(MultiProvider(
        providers: [
          ChangeNotifierProvider<CaptureProvider>.value(value: capture),
          ChangeNotifierProvider<DeviceProvider>.value(value: _FakeDevice()..connectedDevice = connected),
        ],
        child: MaterialApp(
          navigatorKey: globalNavigatorKey,
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: const Scaffold(),
        ),
      ));
    }

    Matcher throwsCode(String code) => throwsA(isA<PlatformException>().having((e) => e.code, 'code', code));

    testWidgets('no pendant: starts the phone mic once', (tester) async {
      final capture = _FakeCapture();
      await pumpApp(tester, capture);
      await siri.setListening(true);
      await siri.setListening(true);
      expect(capture.starts, 1);
      expect(capture.pendantStarts, 0);
    });

    testWidgets('cold start: waits for Home, then starts', (tester) async {
      final capture = _FakeCapture();
      final listening = siri.setListening(true);
      await tester.pump(const Duration(milliseconds: 200));
      expect(capture.starts, 0);
      await pumpApp(tester, capture);
      await tester.pump(const Duration(milliseconds: 100));
      await listening;
      expect(capture.starts, 1);
    });

    testWidgets('denied microphone: says so, with the button\'s Open Settings', (tester) async {
      final capture = _FakeCapture()..startError = const MicrophonePermissionDenied();
      await pumpApp(tester, capture);
      await expectLater(siri.setListening(true), throwsCode('mic_permission_denied'));
      await tester.pump();
      expect(find.text('Open Settings'), findsOneWidget);
    });

    testWidgets('phone may not start: unchanged device message', (tester) async {
      final capture = _FakeCapture()..canStartPhoneMic = false;
      await pumpApp(tester, capture);
      await expectLater(siri.setListening(true), throwsCode('device_required'));
      expect(capture.starts, 0);
    });

    testWidgets('connected pendant: records from the pendant', (tester) async {
      final capture = _FakeCapture();
      await pumpApp(tester, capture, connected: BtDevice(id: 'd', name: 'Omi', type: DeviceType.omi, rssi: 0));
      await siri.setListening(true);
      expect(capture.pendantStarts, 1);
      expect(capture.pendantStartUserInitiated, isTrue);
      expect(capture.starts, 0);
    });
  });
}
