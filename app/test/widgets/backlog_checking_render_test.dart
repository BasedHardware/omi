import 'dart:convert';
import 'dart:ui' as ui;
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/on_the_way_page.dart';
import 'package:omi/pages/settings/device/device_live_sections.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/utils/sync/audio_pipeline_status.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/sfpro_font_fixtures.dart';

/// Renders the calm backlog split on an iPhone-sized screen with the app's real fonts: backup copies
/// of saved conversations never count on the device stat line or On the Way (ruling David
/// 2026-11-29); only the Offline Sync inventory lists them. With `--dart-define=BACKLOG_CHECKING_RENDER_OUTPUT=<dir>` it also
/// writes the PNGs used as PR evidence; otherwise it is a layout and overflow check.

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

class _FakeSync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _FakeSync({this.wals = const []});

  final List<Wal> wals;
  bool rateLimited = false;
  RateLimitReason? reason;

  @override
  SyncState get syncState => const SyncState();
  @override
  bool get isSyncing => false;
  @override
  List<Wal> get allWals => wals;

  /// The real provider returns a memoized newest-first sort; mirror that
  /// contract, because grouping correctness depends on the order.
  @override
  List<Wal> get displaySortedWals {
    final list = List<Wal>.from(wals);
    list.sort((a, b) => b.timerStart.compareTo(a.timerStart));
    return list;
  }

  @override
  List<Wal> get missingWals => wals.where((w) => w.status == WalStatus.miss).toList();
  @override
  List<Wal> get filteredByStatusWals => missingWals;
  @override
  WalStatusFilter get statusFilter => WalStatusFilter.pending;
  @override
  int get pendingStatusCount => missingWals.length;
  @override
  int get syncedStatusCount => wals.where((w) => w.status == WalStatus.synced).length;
  @override
  int get corruptedStatusCount => wals.where((w) => w.status == WalStatus.corrupted).length;
  @override
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) => wals;
  @override
  Future<void> discoverDeviceWals({String? firmwareVersion}) async {}
  @override
  Future<void> refreshWals() async {}
  @override
  bool get isLoadingWals => false;
  @override
  StorageAmounts get storageAmounts => StorageAmounts.of(const []);
  @override
  int get missingWalsInSeconds => missingWals.fold(0, (sum, w) => walIsConversationCopy(w) ? sum : sum + w.seconds);
  @override
  List<Wal> get uploadedWals => wals.where((w) => w.status == WalStatus.uploaded).toList();
  @override
  bool get isRateLimited => rateLimited;
  @override
  RateLimitReason? get rateLimitReason => reason;
  @override
  String? get syncError => null;
  @override
  Wal? get failedWal => null;
  @override
  double? get syncSpeedKBps => null;
  // AutoSyncPage's status card reads this when the tap lands there; false keeps
  // its "N conversations created" link out of the pushed page.
  @override
  bool get syncCompleted => false;
  @override
  ({int processed, int total}) get offlineServerProcessingCounts {
    final total = uploadedWals.length;
    final done = uploadedWals.where((w) => w.status == WalStatus.synced).length;
    return (processed: done, total: total);
  }

  @override
  ({int doneSeconds, int totalSeconds, bool tracked}) get offlineServerProcessingSeconds {
    // Models a tracked upload batch: everything uploaded stays in the total
    // until its job resolves (status moves to synced).
    final batch = wals.where((w) => w.status == WalStatus.uploaded || w.status == WalStatus.synced).toList();
    if (batch.isEmpty) return (doneSeconds: 0, totalSeconds: 0, tracked: false);
    final total = batch.fold(0, (sum, w) => sum + w.seconds);
    final done = batch.fold(0, (sum, w) => sum + (w.status == WalStatus.synced ? w.seconds : 0));
    return (doneSeconds: done, totalSeconds: total, tracked: true);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// The app bar title has no font family; the test engine's default is a placeholder face, so the
/// evidence theme names SF Pro for it, as on a phone.
ThemeData _evidenceTheme() {
  final theme = buildOmiTheme(brightness: Brightness.dark);
  return theme.copyWith(
    appBarTheme: theme.appBarTheme.copyWith(
      titleTextStyle: theme.appBarTheme.titleTextStyle?.copyWith(fontFamily: 'SF Pro Display'),
    ),
  );
}

final int _baseSeconds = DateTime(2026, 9, 17, 9).millisecondsSinceEpoch ~/ 1000;

Wal _at(int offset, int minutes, {String? conversationId}) => Wal(
      timerStart: _baseSeconds + offset,
      codec: BleAudioCodec.opus,
      seconds: minutes * 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'pendant',
    )..conversationId = conversationId;

void main() {
  const output = String.fromEnvironment('BACKLOG_CHECKING_RENDER_OUTPUT');
  final boundary = GlobalKey();

  setUpAll(_loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  Future<void> shoot(WidgetTester tester, String name) async {
    expect(tester.takeException(), isNull);
    if (output.isNotEmpty) {
      await tester.runAsync(() async {
        final render = boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
        final image = await render.toImage(pixelRatio: 3);
        final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
        await Directory(output).create(recursive: true);
        await File('$output/$name.png').writeAsBytes(bytes!.buffer.asUint8List());
      });
    }
    debugDefaultTargetPlatformOverride = null;
  }

  Future<void> pump(WidgetTester tester, Widget home, {SyncProvider? sync}) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    final app = MaterialApp(
      debugShowCheckedModeBanner: false,
      theme: _evidenceTheme(),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: home,
    );
    await tester.pumpWidget(RepaintBoundary(
      key: boundary,
      child: sync == null ? app : ChangeNotifierProvider<SyncProvider>.value(value: sync, child: app),
    ));
    await tester.pump();
  }

  Widget statLine(AudioPipelineStatus pipeline) => Scaffold(
        body: SafeArea(
          child: Padding(
            padding: const EdgeInsets.all(OmiSpacing.md),
            child: DeviceStatsRow(
              batteryLevel: 82,
              isCharging: false,
              heardTodaySeconds: 4 * 3600,
              onDeviceSeconds: 0,
              pipeline: pipeline,
              onOpenCatchUp: () {},
            ),
          ),
        ),
      );

  AudioPipelineStatus statusOf(List<Wal> wals) => AudioPipelineStatus.of(wals,
      transferActive: false, uploadsFailing: false, online: true, nowSeconds: _baseSeconds + 7 * 3600);

  testWidgets('device line with only backup copies says nothing about them', (tester) async {
    final status = statusOf([_at(0, 900, conversationId: 'conv-1')]);
    expect(status, AudioPipelineStatus.calm);
    await pump(tester, statLine(status));
    expect(find.byKey(const Key('device_stat_on_device')), findsOneWidget);
    expect(find.textContaining('15h'), findsNothing);
    expect(find.textContaining('checked'), findsNothing);
    await shoot(tester, '001-mobile-ios-device-copies-ignored');
  });

  testWidgets('device line with uploading audio and copies counts only the audio', (tester) async {
    await pump(tester, statLine(statusOf([_at(0, 45), _at(3600, 900, conversationId: 'conv-1')])));
    expect(find.byKey(const Key('device_stat_uploading')), findsOneWidget);
    expect(find.text('45m'), findsOneWidget);
    expect(find.textContaining('checked'), findsNothing);
    await shoot(tester, '002-mobile-ios-device-uploading-not-copies');
  });

  testWidgets('On the Way lists no backup copies', (tester) async {
    final sync = _FakeSync(wals: [
      _at(0, 12),
      _at(3 * 3600, 95, conversationId: 'conv-1'),
      _at(6 * 3600, 240, conversationId: 'conv-2'),
      _at(-26 * 3600, 400, conversationId: 'conv-3'),
    ]);
    await pump(
      tester,
      OnTheWayPage(
          multiFileSync: true, clock: () => DateTime.fromMillisecondsSinceEpoch((_baseSeconds + 7 * 3600) * 1000)),
      sync: sync,
    );
    expect(find.byKey(const Key('on_the_way_checking_summary')), findsNothing);
    expect(find.text('Being checked'), findsNothing);
    expect(find.byKey(const Key('on_the_way_days')), findsOneWidget, reason: 'the real 12 minutes are still listed');
    await shoot(tester, '003-mobile-ios-on-the-way-without-copies');
  });
}
