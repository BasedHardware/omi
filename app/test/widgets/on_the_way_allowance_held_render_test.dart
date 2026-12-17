import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/on_the_way_page.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/sfpro_font_fixtures.dart';

/// On the Way with uploads parked behind the monthly allowance (SCA-5264), dark palette, iPhone
/// size. `--dart-define=OMI_ALLOWANCE_HELD_EVIDENCE_DIR=<dir>` writes a 393x852 @3x PNG.
const _evidence = String.fromEnvironment('OMI_ALLOWANCE_HELD_EVIDENCE_DIR');
final _boundary = GlobalKey();
final _now = DateTime(2026, 11, 28, 9);

class _FakeSync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _FakeSync(this.wals);

  final List<Wal> wals;

  @override
  SyncState get syncState => const SyncState();
  @override
  bool get isSyncing => false;
  @override
  bool get isRateLimited => false;
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get displaySortedWals => [...wals]..sort((a, b) => b.timerStart.compareTo(a.timerStart));
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Connectivity extends ChangeNotifier implements ConnectivityProvider {
  @override
  bool get isConnected => true;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Wal _held(DateTime start, int seconds, {DateTime? uploadedAt, DateTime? heldUntil}) => Wal(
      timerStart: start.millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      seconds: seconds,
      status: WalStatus.uploaded,
      uploadedAt: (uploadedAt ?? _now).millisecondsSinceEpoch ~/ 1000,
      storage: WalStorage.disk,
      device: 'omi',
      allowanceHeldUntil: (heldUntil ?? DateTime(2026, 12, 1)).millisecondsSinceEpoch ~/ 1000,
    );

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
  ]) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
}

void main() {
  setUpAll(_loadFonts);

  testWidgets('allowance-held uploads: waiting for processing, with the way out', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);

    final sync = _FakeSync([
      _held(DateTime(2026, 11, 19, 15, 10), 3 * 3600),
      _held(DateTime(2026, 11, 18, 9, 30), 5 * 3600),
    ]);
    await tester.pumpWidget(RepaintBoundary(
      key: _boundary,
      child: MultiProvider(
        providers: [
          ChangeNotifierProvider<SyncProvider>.value(value: sync),
          ChangeNotifierProvider<ConnectivityProvider>.value(value: _Connectivity()),
        ],
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          locale: const Locale('en'),
          theme: buildOmiTheme(brightness: Brightness.dark),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: OnTheWayPage(multiFileSync: true, clock: () => _now),
        ),
      ),
    ));
    await tester.pump();

    expect(tester.takeException(), isNull);
    final notice = find.byKey(const Key('on_the_way_allowance_held'));
    expect(find.descendant(of: notice, matching: find.text('Waiting to process')), findsOneWidget);
    expect(find.descendant(of: notice, matching: find.text('Saved on your phone. Our servers keep it 60\u00a0days.')),
        findsOneWidget);
    // Title plus two waiting day rows; no date is promised.
    expect(find.text('Waiting to process'), findsNWidgets(3));
    expect(find.textContaining('Processes free'), findsNothing);
    expect(find.textContaining('Dec 1'), findsNothing);
    if (_evidence.isNotEmpty) {
      await tester.runAsync(() async {
        final render = _boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
        final image = await render.toImage(pixelRatio: 3);
        final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
        await Directory(_evidence).create(recursive: true);
        await File('$_evidence/001-mobile-ios-on-the-way-allowance-held.png')
            .writeAsBytes(Uint8List.sublistView(bytes!));
      });
    }
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('after its capture month closes a held upload the server still holds reads Waiting to process',
      (tester) async {
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    // Captured in the last minute of a month and read in the first minute of the next one, while
    // the server's latest answer still holds it.
    final next = DateTime.utc(2027, 1, 1, 0, 1);
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<SyncProvider>.value(
            value: _FakeSync([
          _held(DateTime.utc(2026, 12, 31, 23, 59), 600,
              uploadedAt: DateTime.utc(2026, 12, 31, 23, 59, 30), heldUntil: next.add(const Duration(hours: 1))),
        ])),
        ChangeNotifierProvider<ConnectivityProvider>.value(value: _Connectivity()),
      ],
      child: MaterialApp(
        locale: const Locale('en'),
        theme: buildOmiTheme(brightness: Brightness.dark),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: OnTheWayPage(multiFileSync: true, clock: () => next),
      ),
    ));
    await tester.pump();
    expect(tester.takeException(), isNull);
    final notice = find.byKey(const Key('on_the_way_allowance_held'));
    expect(notice, findsOneWidget);
    // The notice title plus the recording's row; nothing claims processing.
    expect(find.text('Waiting to process'), findsNWidgets(2));
    expect(find.text('Processing'), findsNothing);
    // The notice still opens the plans, as before the month closed.
    expect(tester.widget<OmiSettingsRow>(notice).onTap, isNotNull);
  });

  testWidgets('a hold that has ended reads Processing, not Transcribing (contract §5)', (tester) async {
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    final after = DateTime(2026, 12, 2, 9);
    await tester.pumpWidget(MultiProvider(
      providers: [
        // Uploaded a minute ago; its hold ended on Dec 1.
        ChangeNotifierProvider<SyncProvider>.value(
            value: _FakeSync([
          _held(DateTime(2026, 11, 19, 15, 10), 3 * 3600)
            ..uploadedAt = after.subtract(const Duration(minutes: 1)).millisecondsSinceEpoch ~/ 1000,
        ])),
        ChangeNotifierProvider<ConnectivityProvider>.value(value: _Connectivity()),
      ],
      child: MaterialApp(
        locale: const Locale('en'),
        theme: buildOmiTheme(brightness: Brightness.dark),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: OnTheWayPage(multiFileSync: true, clock: () => after),
      ),
    ));
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.text('Processing'), findsOneWidget);
    expect(find.text('Transcribing'), findsNothing);
  });
}
