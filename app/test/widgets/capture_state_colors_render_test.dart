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
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/conversation_capturing/capture_state_header.dart';
import 'package:omi/pages/conversations/capture_state_labels.dart';
import 'package:omi/pages/conversations/home/home_live_rows.dart';
import 'package:omi/pages/conversations/home/home_model.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/conversations/widgets/quiet_status_marks.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/devices/connectors/bee_connection.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/enums.dart';

import '../helpers/sfpro_font_fixtures.dart';

/// Colour of the live capture states (David, 2026-12-01): the live mark is the accent, never red;
/// a state whose audio is safe (not transcribing, offline) stays neutral; only lost pendant audio
/// takes the warning colour. `--dart-define=OMI_CAPTURE_COLORS_EVIDENCE_DIR=<dir>` writes the PR's
/// evidence (light and dark); without it this checks the colours and the layout.
const _evidence = String.fromEnvironment('OMI_CAPTURE_COLORS_EVIDENCE_DIR');

class _Ble implements CaptureBleListeners {
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}
  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

class _PhoneSync {
  int getInFlightSeconds() => 0;
  List<dynamic> getSessionUnsyncedWals(int start) => const [];
  List<dynamic> getSessionWals(int start) => const [];
}

class _Syncs {
  final phone = _PhoneSync();
}

class _Wal implements IWalService {
  final _syncs = _Syncs();
  @override
  dynamic getSyncs() => _syncs;
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// A real CaptureProvider recording from the pendant, with the two failure signals injected.
class _Capture extends CaptureProvider {
  _Capture({
    this.notTranscribing = false,
    this.noAudio = false,
    this.paused = false,
    this.micTaken = false,
    this.pausePending = false,
    this.resumePending = false,
  }) : super(
          walService: _Wal(),
          connectivity: CaptureConnectivityBoundary(
              initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
          bleListeners: _Ble(),
          inProgressConversationLoader: () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        );

  final bool notTranscribing;
  final bool noAudio;
  final bool paused;
  final bool micTaken;
  @override
  final bool pausePending;
  @override
  final bool resumePending;
  late final BtDevice _omi = BtDevice(id: 'omi', name: 'Omi', type: DeviceType.omi, rssi: -40);

  @override
  MessageServiceStatusEvent? get terminalTranscriptionFailure =>
      notTranscribing ? MessageServiceStatusEvent(status: 'transcription_unavailable') : null;
  @override
  bool get isPaused => paused || pausePending;
  @override
  bool get isCallActive => micTaken;
  @override
  bool get pendantCaptureActionRequired => noAudio;
  @override
  DateTime? get liveTranscriptStartedAt => DateTime.utc(2026, 12, 1, 7, 30);
  @override
  String? get liveCaptureSource => 'omi';
  @override
  bool get pendantCaptureVerified => true;
  @override
  bool get transcriptServiceReady => true;
  @override
  RecordingState get recordingState => RecordingState.deviceRecord;
  @override
  bool get havingRecordingDevice => true;
  @override
  BtDevice? get recordingDevice => _omi;
}

/// Recording from a Bee, with the audio health the app itself reads from the bracelet's status.
class _BeeCapture extends CaptureProvider {
  _BeeCapture(BtDevice bee)
      : super(
          walService: _Wal(),
          connectivity: CaptureConnectivityBoundary(
              initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
          bleListeners: _Ble(),
          inProgressConversationLoader: () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        ) {
    updateRecordingDevice(bee);
  }

  @override
  String? get liveCaptureSource => 'bee';
  @override
  RecordingState get recordingState => RecordingState.deviceRecord;
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  Widget row(CaptureProvider capture) => ChangeNotifierProvider<CaptureProvider>.value(
        value: capture,
        child: const HomeLiveRowView(row: HomeLiveRow(HomeLiveKind.capture)),
      );

  Widget header(CaptureDisplayState state) => SizedBox(
        height: kToolbarHeight,
        child: ConversationStateAppBar(state: state),
      );

  testWidgets('Paused, and a Resume the pendant has not confirmed, say it once', (tester) async {
    final listening = _Capture();
    final pausing = _Capture(pausePending: true);
    final resuming = _Capture(pausePending: true, resumePending: true);
    final paused = _Capture(paused: true);
    final micTaken = _Capture(paused: true, micTaken: true);
    for (final c in [listening, pausing, resuming, paused, micTaken]) {
      addTearDown(c.dispose);
    }
    await tester.pumpWidget(MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      theme: buildOmiTheme(brightness: Brightness.dark),
      home: Scaffold(
        body: Column(children: [
          KeyedSubtree(key: const Key('listening'), child: row(listening)),
          KeyedSubtree(key: const Key('pausing'), child: row(pausing)),
          KeyedSubtree(key: const Key('resuming'), child: row(resuming)),
          KeyedSubtree(key: const Key('paused'), child: row(paused)),
          KeyedSubtree(key: const Key('mic_taken'), child: row(micTaken)),
        ]),
      ),
    ));
    await tester.pump();

    List<String?> words(String key) => tester
        .widgetList<Text>(find.descendant(of: find.byKey(Key(key)), matching: find.byType(Text)))
        .map((text) => text.data)
        .toList();
    expect(words('resuming'), ['Waiting for device…']);
    expect(words('paused'), ['Paused']);
    expect(words('pausing'), ['Waiting for device…', 'Still recording']);
    expect(words('mic_taken'), ['Paused', AppLocalizationsEn().captureMicInUseElsewhere],
        reason: 'a pause with a reason keeps it');
    expect(find.descendant(of: find.byKey(const Key('resuming')), matching: find.byType(QuietSpinner)), findsOneWidget);
    for (final key in ['resuming', 'paused']) {
      expect(tester.getSize(find.byKey(Key(key))), tester.getSize(find.byKey(const Key('listening'))),
          reason: '$key keeps the row height');
    }
  });

  testWidgets('a Bee that sends no sound stops saying Checking recording', (tester) async {
    tester.view.physicalSize = const Size(390, 260);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final previous = OmiColors.active;
    OmiColors.active = OmiPalette.light;
    addTearDown(() => OmiColors.active = previous);
    if (_evidence.isNotEmpty) await tester.runAsync(_loadFonts);
    addTearDown(() => BeeDeviceConnection.encryptionStatus.value = const {});
    BeeDeviceConnection.encryptionStatus.value = const {
      'waiting': BeeEncryptionStatus.awaitingAudio,
      'silent': BeeEncryptionStatus.awaitingAudio,
    };
    final captures = <CaptureProvider>[];
    CaptureProvider bee(String id) {
      captures.add(_BeeCapture(BtDevice(id: id, name: 'Bee', type: DeviceType.bee, rssi: -40)));
      return captures.last;
    }

    const boundary = ValueKey('bee_no_audio_evidence');
    await tester.pumpWidget(RepaintBoundary(
      key: boundary,
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        theme: buildOmiTheme(brightness: Brightness.light),
        home: Scaffold(
          backgroundColor: OmiColors.surface0,
          body: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
            row(bee('waiting')),
            KeyedSubtree(key: const Key('silent'), child: row(bee('silent'))),
          ]),
        ),
      ),
    ));
    await tester.pump();
    final l10n = AppLocalizationsEn();
    expect(find.text(l10n.checkingRecording), findsNWidgets(2));
    expect(find.byKey(const Key('home_live_reconnect')), findsNothing);

    BeeDeviceConnection.encryptionStatus.value = const {
      'waiting': BeeEncryptionStatus.awaitingAudio,
      'silent': BeeEncryptionStatus.noAudio,
    };
    await tester.pump();
    Finder silent(Finder what) => find.descendant(of: find.byKey(const Key('silent')), matching: what);
    expect(silent(find.text(l10n.captureNoAudioFromPendant)), findsOneWidget);
    expect(silent(find.byKey(const Key('home_live_reconnect'))), findsOneWidget);
    expect(find.text(l10n.checkingRecording), findsOneWidget);

    if (_evidence.isNotEmpty) {
      _paintProductFont(tester.renderObject<RenderRepaintBoundary>(find.byKey(boundary)));
      await tester.pump();
      await tester.runAsync(() async {
        final image = await tester.renderObject<RenderRepaintBoundary>(find.byKey(boundary)).toImage(pixelRatio: 3);
        final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
        final dir = await Directory(_evidence).create(recursive: true);
        await File('${dir.path}/001-mobile-ios-bee-no-audio.png').writeAsBytes(bytes!.buffer.asUint8List());
        image.dispose();
      });
    }
    // The recording's own timers stop with it, before the test checks that none is left.
    await tester.pumpWidget(const SizedBox());
    for (final capture in captures) {
      capture.dispose();
    }
  });

  for (final light in [true, false]) {
    final theme = light ? 'light' : 'dark';
    testWidgets('live capture states use the accent, neutral and warning only ($theme)',
        variant: TargetPlatformVariant.only(TargetPlatform.iOS), (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final previous = OmiColors.active;
      OmiColors.active = light ? OmiPalette.light : OmiPalette.dark;
      addTearDown(() => OmiColors.active = previous);
      if (_evidence.isNotEmpty) await tester.runAsync(_loadFonts);

      final listening = _Capture();
      final notTranscribing = _Capture(notTranscribing: true);
      final noAudio = _Capture(noAudio: true);
      for (final c in [listening, notTranscribing, noAudio]) {
        addTearDown(c.dispose);
      }

      const boundary = ValueKey('capture_colors_evidence');
      await tester.pumpWidget(RepaintBoundary(
        key: boundary,
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          locale: const Locale('en'),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          theme: buildOmiTheme(brightness: light ? Brightness.light : Brightness.dark),
          builder: (context, child) =>
              DefaultTextStyle.merge(style: const TextStyle(fontFamily: 'SF Pro Display'), child: child!),
          home: Scaffold(
            backgroundColor: OmiColors.surface0,
            body: SafeArea(
              child: ListView(
                padding: const EdgeInsets.symmetric(vertical: OmiSpacing.md),
                children: [
                  KeyedSubtree(key: const Key('row_listening'), child: row(listening)),
                  KeyedSubtree(key: const Key('row_not_transcribing'), child: row(notTranscribing)),
                  KeyedSubtree(key: const Key('row_no_audio'), child: row(noAudio)),
                  const SizedBox(height: OmiSpacing.xl),
                  header(CaptureDisplayState.listening),
                  header(CaptureDisplayState.transcriptionUnavailable),
                  header(CaptureDisplayState.noAudio),
                  header(CaptureDisplayState.paused),
                ],
              ),
            ),
          ),
        ),
      ));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(tester.takeException(), isNull);

      // Not transcribing: audio is safe, so the row has no warning outline, dot or subtitle colour.
      final safe = find.byKey(const Key('row_not_transcribing'));
      final safeSubtitle =
          tester.widget<Text>(find.descendant(of: safe, matching: find.byKey(const Key('home_live_row_subtitle'))));
      expect(safeSubtitle.style?.color, isNot(OmiColors.warning));
      expect(tester.widget<HomeRowTile>(find.descendant(of: safe, matching: find.byType(HomeRowTile))).outline, isNull);
      // Lost pendant audio is the one warning state.
      final lost = find.byKey(const Key('row_no_audio'));
      expect(tester.widget<HomeRowTile>(find.descendant(of: lost, matching: find.byType(HomeRowTile))).outline,
          OmiColors.warning);
      // Listening and not transcribing both still record: the same quiet live mark, not a coloured dot.
      for (final key in const ['row_listening', 'row_not_transcribing']) {
        final rowFinder = find.byKey(Key(key));
        expect(find.descendant(of: rowFinder, matching: find.byType(QuietLiveMark)), findsOneWidget, reason: key);
        expect(
            tester
                .widgetList<Icon>(find.descendant(of: rowFinder, matching: find.byType(Icon)))
                .where((i) => i.color == OmiColors.warning),
            isEmpty,
            reason: key);
      }
      // Lost audio: the dot itself turns amber.
      expect(
          tester
              .widgetList<Icon>(find.descendant(of: lost, matching: find.byType(Icon)))
              .where((i) => i.icon == Icons.circle && i.color == OmiColors.warning),
          hasLength(1));
      // No live mark is red.
      final reds = tester
          .widgetList<Container>(find.byType(Container))
          .where((c) => c.decoration is BoxDecoration && (c.decoration! as BoxDecoration).color == OmiColors.danger);
      expect(reds, isEmpty);

      if (_evidence.isNotEmpty) {
        _paintProductFont(tester.renderObject<RenderRepaintBoundary>(find.byKey(boundary)));
        await tester.pump();
        await tester.runAsync(() async {
          final render = tester.renderObject<RenderRepaintBoundary>(find.byKey(boundary));
          final image = await render.toImage(pixelRatio: 3);
          final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
          final dir = await Directory(_evidence).create(recursive: true);
          final n = light ? '001' : '002';
          await File('${dir.path}/$n-mobile-ios-capture-states-$theme.png').writeAsBytes(bytes!.buffer.asUint8List());
          image.dispose();
        });
      }
    });
  }
}

Future<void> _loadFonts() async {
  final fonts = jsonDecode(await rootBundle.loadString('FontManifest.json')) as List<dynamic>;
  for (final entry in fonts) {
    final loader = FontLoader(entry['family'] as String);
    for (final font in entry['fonts'] as List<dynamic>) {
      loader.addFont(rootBundle.load(font['asset'] as String));
    }
    await loader.load();
  }
  for (final family in const [
    'Roboto',
    'CupertinoSystemText',
    'CupertinoSystemDisplay',
    '.SF UI Text',
    '.SF UI Display',
    '.SF Pro Text',
    '.SF Pro Display',
    'FlutterTest',
    'SF Pro Display',
  ]) {
    final loader = FontLoader(family);
    for (final weight in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$weight.OTF'));
    }
    await loader.load();
  }
  final icons = _materialIcons();
  if (icons != null) {
    final bytes = await icons.readAsBytes();
    await (FontLoader('MaterialIcons')..addFont(Future.value(ByteData.sublistView(bytes)))).load();
  }
}

File? _materialIcons() {
  var dir = File(Platform.resolvedExecutable).absolute.parent;
  for (var i = 0; i < 10; i++) {
    for (final path in ['artifacts/material_fonts', 'material_fonts']) {
      final candidate = File('${dir.path}/$path/MaterialIcons-Regular.otf');
      if (candidate.existsSync()) return candidate;
    }
    if (dir.path == dir.parent.path) break;
    dir = dir.parent;
  }
  return null;
}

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
