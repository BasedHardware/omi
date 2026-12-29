import 'dart:io';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/local_storage_page.dart';
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/upload_health.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// The server pacing an account's uploads (HTTP 503 `backfill_capacity` with Retry-After), end to
/// end: a real WAL file on disk goes through `uploadLocalFilesV2` and the upload gate to a local
/// server, the refusal arms the shared limiter, and both Offline Sync cards render from that state.

class _Env implements EnvFields {
  @override
  String get apiBaseUrl => 'https://api.omi.me/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

SyncRateLimiter get _limiter => SyncRateLimiter.instance;

/// iOS accessibility-extra-extra-extra-large: body text 53 pt over the default 17 pt.
const _largestText = 53 / 17;

/// Offline Sync's provider surface; the cooldown is the real shared limiter.
class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync(this.wals);
  final List<Wal> wals;
  @override
  SyncState get syncState => const SyncState();
  @override
  bool get isRateLimited => _limiter.isLimited;
  @override
  RateLimitReason? get rateLimitReason => _limiter.reason;
  @override
  bool get isRingDownloading => false;
  @override
  int get readyRingSeconds => 0;
  @override
  ({int seconds, int bytes})? get freshRingBacklog => null;
  @override
  ({int doneSeconds, int totalSeconds, bool tracked}) get offlineServerProcessingSeconds =>
      (doneSeconds: 0, totalSeconds: 0, tracked: true);
  @override
  bool get isSyncing => false;
  @override
  String? get syncError => null;
  @override
  Wal? get failedWal => null;
  @override
  bool get isLoadingWals => false;
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get uploadedWals => wals.where((w) => w.status == WalStatus.uploaded).toList();
  @override
  List<Wal> get missingWals => wals.where((w) => w.status == WalStatus.miss).toList();
  @override
  int get missingWalsInSeconds => missingWals.fold(0, (sum, wal) => sum + wal.seconds);
  @override
  List<Wal> get displaySortedWals => wals;
  @override
  int get needsAttentionWalsCount => 0;
  @override
  List<Wal> get syncedWals => wals.where((wal) => wal.status == WalStatus.synced).toList();
  @override
  List<Wal> get pendingDeletableWals => missingWals;
  @override
  List<Wal> get retryableAttentionWals => derivedWals.retryable;
  @override
  bool get syncCompleted => false;
  @override
  WalStatusFilter get statusFilter => WalStatusFilter.pending;
  @override
  StorageAmounts get storageAmounts => StorageAmounts.of(wals);
  @override
  int get pendingStatusCount => missingWals.length + uploadedWals.length;
  @override
  int get syncedStatusCount => syncedWals.length;
  @override
  int get corruptedStatusCount => 0;
  @override
  List<Wal> get filteredByStatusWals => [...missingWals, ...uploadedWals];
  @override
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) =>
      filter == WalDisplayFilter.pending ? wals.where((w) => w.status != WalStatus.synced).toList() : wals;
  @override
  Future<void> refreshWals() async {}
  @override
  Future<void> discoverDeviceWals({String? firmwareVersion}) async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Device extends ChangeNotifier implements DeviceProvider {
  @override
  bool get havingNewFirmware => false;

  @override
  String currentFirmwareVersion = 'Unknown';
  @override
  bool isConnected = false;
  @override
  RingStatus? get ringStatus => null;
  @override
  Future<void> refreshRingStorageStatus() async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _User extends ChangeNotifier implements UserProvider {
  @override
  bool get privateCloudSyncEnabled => false;
  @override
  bool get privateCloudSyncKnown => true;
  @override
  bool get privateCloudSyncSaving => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

double _contrast(Color foreground, Color background) {
  final opaque = Color.alphaBlend(foreground, background);
  final a = opaque.computeLuminance(), b = background.computeLuminance();
  return (math.max(a, b) + .05) / (math.min(a, b) + .05);
}

Wal _phoneWal(String name, {bool holdForUser = false}) => Wal(
      timerStart: 1790730000,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: name,
      holdForUser: holdForUser,
    );

void main() {
  final l = AppLocalizationsEn();
  late Directory docs;
  late HttpServer server;
  late DateTime now;
  late int status;
  final requests = <String>[];
  HttpOverrides? previousOverrides;

  setUpAll(() => Env.init(_Env()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    now = DateTime.now();
    _limiter.clear();
    _limiter.clockForTesting = () => now;
    docs = await Directory.systemTemp.createTemp('paced_card_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => call.method == 'getApplicationDocumentsDirectory' ? docs.path : null,
    );
    previousOverrides = HttpOverrides.current;
    HttpOverrides.global = null;
    status = 503;
    requests.clear();
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      await request.drain<void>();
      requests.add('${request.method} ${request.uri.path}');
      final r = request.response..headers.contentType = ContentType.json;
      if (request.uri.path.endsWith('/sync-capture-manifest')) {
        r.write('{"manifest":"m"}');
      } else if (status == 503) {
        r.statusCode = 503;
        r.headers.set('x-omi-rate-limit-reason', 'backfill_capacity');
        r.headers.set('retry-after', '1800');
        r.write('{"code":"backfill_capacity"}');
      } else {
        r.statusCode = 200;
        r.write('{"new_memories":[],"updated_memories":[]}');
      }
      await r.close();
    });
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
  });

  tearDown(() async {
    Env.clearApiBaseUrlOverrideForTesting();
    HttpOverrides.global = previousOverrides;
    await server.close(force: true);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    _limiter.clear();
    _limiter.clockForTesting = null;
    if (docs.existsSync()) docs.deleteSync(recursive: true);
  });

  /// Writes real audio bytes for [wal] and uploads it once through the production request path.
  Future<(LocalWalSyncImpl, File)> uploadThroughServer(WidgetTester tester, Wal wal) async {
    late LocalWalSyncImpl sync;
    late File file;
    await tester.runAsync(() async {
      file = File((await Wal.getFilePath(wal.filePath))!);
      await file.writeAsBytes(List<int>.filled(64 * 1024, 7));
      sync = LocalWalSyncImpl(
        _Listener(),
        uploadGate: SyncUploadGate(
          limiter: _limiter,
          uploader: uploadLocalFilesV2,
          fairUseStatusLoader: () async => null,
          clock: () => now,
        ),
        persistWals: (_) async {},
      );
      sync.testWals = [wal];
      try {
        await sync.syncWal(wal: wal);
      } on SyncRateLimitedException {
        // Held audio is a deliberate upload: the refusal reaches the caller.
        expect(wal.holdForUser, isTrue);
      }
    });
    return (sync, file);
  }

  Future<void> pumpCard(WidgetTester tester, Widget page, _Sync sync,
      {Brightness brightness = Brightness.dark, double textScale = 1, Locale locale = const Locale('en')}) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final previous = OmiColors.active;
    OmiColors.active = OmiColors.forBrightness(brightness);
    addTearDown(() => OmiColors.active = previous);
    final device = _Device(), user = _User();
    addTearDown(device.dispose);
    addTearDown(user.dispose);
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<SyncProvider>.value(value: sync),
        ChangeNotifierProvider<DeviceProvider>.value(value: device),
        ChangeNotifierProvider<UserProvider>.value(value: user),
      ],
      child: MaterialApp(
        locale: locale,
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        theme: buildOmiTheme(brightness: brightness),
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: page,
      ),
    ));
    await tester.pumpAndSettle();
  }

  /// The card's title and subtitle are on screen in full: not clipped to an ellipsis, and at
  /// least 4.5:1 against the card.
  void expectReadable(WidgetTester tester, String text) {
    final finder = find.text(text);
    expect(finder, findsOneWidget,
        reason: '$text; on screen: ${tester.widgetList<Text>(find.byType(Text)).map((t) => t.data).join(' | ')}');
    final paragraph = tester.renderObject<RenderParagraph>(finder);
    expect(paragraph.didExceedMaxLines, isFalse, reason: '$text is cut off');
    final card = tester
        .widgetList<Container>(find.ancestor(of: finder, matching: find.byType(Container)))
        .map((c) => c.decoration)
        .whereType<BoxDecoration>()
        .firstWhere((d) => d.color != null);
    final color = tester.widget<Text>(finder).style!.color!;
    expect(_contrast(color, card.color!), greaterThanOrEqualTo(4.5), reason: '$text contrast');
  }

  const pages = {'multi-file card': AutoSyncPage(), 'classic card': SyncPage()};

  testWidgets('classic storage value wraps below the label at the largest size', (tester) async {
    final sync = _Sync([_phoneWal('audio_1790730000.bin')]);
    addTearDown(sync.dispose);
    await pumpCard(tester, const SyncPage(), sync, textScale: _largestText);
    final title = tester.getRect(find.text(l.storeAudioOnPhone));
    final value = tester.getRect(find.text(keepAudioOnPhoneValue(l)));
    expect(value.left, title.left);
    expect(value.top, greaterThanOrEqualTo(title.bottom));
  });

  for (final scale in [1.0, 2.0, _largestText]) {
    testWidgets('classic card: the title keeps its words beside or above Sync at ${scale.toStringAsFixed(1)}×',
        (tester) async {
      final sync = _Sync([_phoneWal('audio_1790730000.bin')]);
      addTearDown(sync.dispose);
      await pumpCard(tester, const SyncPage(), sync, textScale: scale);
      final title = find.textContaining(l.syncCardReadyAmount('').trim());
      final titleRect = tester.getRect(title), pill = tester.getRect(find.text(l.sync));
      if (scale == 1) {
        expect(pill.center.dy, closeTo(titleRect.center.dy, 1));
      } else {
        expect(pill.top, greaterThanOrEqualTo(titleRect.bottom));
      }
      final paragraph = tester.renderObject<RenderParagraph>(title);
      expect(paragraph.getMinIntrinsicWidth(double.infinity), lessThanOrEqualTo(paragraph.size.width));
    });
  }

  for (final reason in RateLimitReason.values) {
    for (final autoSync in [false, true]) {
      testWidgets('Offline Sync pause: $reason, Auto-Sync=$autoSync', (tester) async {
        SharedPreferencesUtil().autoSyncOfflineRecordings = autoSync;
        await tester.runAsync(() async => _limiter.markLimited(retryAfterSeconds: 60, reason: reason));
        final sync = _Sync([_phoneWal('audio_1790730000.bin')]);
        addTearDown(sync.dispose);
        for (final page in pages.values) {
          await pumpCard(tester, page, sync);
          final title = switch (reason) {
            RateLimitReason.dispatchHold => autoSync ? l.syncCardUploadsPaused : l.syncCardBackendBusy,
            RateLimitReason.fairUse => autoSync ? l.syncCardRateLimited : l.fairUseBannerStatus(l.syncCardBackendBusy),
            RateLimitReason.backendBusy => l.syncCardBackendBusy,
            RateLimitReason.planRefused => l.syncCardBackendBusy,
            RateLimitReason.edgeThrottle => null, // Both views intentionally hide short edge throttles.
          };
          if (title != null) expectReadable(tester, title);
          if (reason == RateLimitReason.planRefused) expectReadable(tester, l.phoneKeptAudioUnsupported);
          expect(find.text(l.syncCardThrottlePaused), findsNothing);
          expect(find.text(l.autoUploadOffAutoSync), autoSync ? findsNothing : findsOneWidget);
        }
      });
    }
  }

  testWidgets('repeated server pacing names the wait and retry policy until a success', (tester) async {
    final wal = _phoneWal('audio_repeat_1790730000.bin');
    final sync = _Sync([wal]);
    addTearDown(sync.dispose);
    await uploadThroughServer(tester, wal);
    now = now.add(const Duration(seconds: 1801));
    final (local, file) = await uploadThroughServer(tester, wal);
    expect(file.existsSync(), isTrue);
    for (final page in pages.values) {
      await pumpCard(tester, page, sync, textScale: _largestText);
      expectReadable(tester, l.deviceUploadsWaitingOnServer);
      expectReadable(tester, l.syncWaitingAutoRetry);
      expect(find.text(l.syncCardBackendBusy), findsNothing);
    }
    SharedPreferencesUtil().autoSyncOfflineRecordings = false;
    await pumpCard(tester, const SyncPage(), sync);
    expect(find.text(l.syncWaitingAutoRetry), findsNothing);
    expectReadable(tester, l.syncCardPausedOnPhone);
    now = now.add(const Duration(seconds: 1801));
    status = 200;
    await tester.runAsync(() => local.syncWal(wal: wal));
    _limiter.markLimited(retryAfterSeconds: 30, reason: RateLimitReason.backendBusy);
    expect(_limiter.repeatedlyPaused, isFalse);
    _limiter.clear();
  });

  testWidgets('unpaced 5xx streak clears on acceptance and never asserts mixed audio is on the phone', (tester) async {
    final previous = UploadHealth.instance;
    final health = UploadHealth.instance = UploadHealth(clock: () => now);
    addTearDown(() => UploadHealth.instance = previous);
    final wal = _phoneWal('audio_server_1790730000.bin');
    final sync = _Sync([wal]);
    addTearDown(sync.dispose);
    for (var i = 0; i < 3; i++) {
      health.recordFailure(UploadFailureKind.server);
      now = now.add(const Duration(minutes: 5));
    }
    await pumpCard(tester, const SyncPage(), sync);
    expectReadable(tester, l.deviceUploadsWaitingOnServer);
    expectReadable(tester, l.syncWaitingAutoRetry);
    sync.wals.add(_phoneWal('other.bin')
      ..timerStart -= 3600
      ..storage = WalStorage.sdcard);
    sync.notifyListeners();
    await tester.pump();
    expect(find.text(l.syncWaitingAutoRetry), findsNothing);
    expect(find.text(l.syncCardPausedOnPhone), findsNothing);
    health.recordAccepted();
    sync.notifyListeners();
    await tester.pump();
    expect(find.text(l.deviceUploadsWaitingOnServer), findsNothing);
  });

  for (final entry in pages.entries) {
    testWidgets('${entry.key}: a paced 503 reads as a pause with the phone copy named, and Sync returns after it',
        (tester) async {
      final wal = _phoneWal('audio_paced_1790730000.bin');
      final (local, file) = await uploadThroughServer(tester, wal);

      // The refusal armed the account cooldown and left the recording pending with its bytes.
      expect(requests.where((p) => p.endsWith('/v2/sync-local-files')), hasLength(1));
      expect(_limiter.reason, RateLimitReason.backendBusy);
      expect(wal.status, WalStatus.miss);
      expect(wal.retryCount, 0);
      expect(file.existsSync(), isTrue);

      final sync = _Sync([wal]);
      addTearDown(sync.dispose);
      for (final brightness in Brightness.values) {
        for (final scale in [1.0, _largestText]) {
          await pumpCard(tester, entry.value, sync, brightness: brightness, textScale: scale);
          expectReadable(tester, l.syncCardBackendBusy);
          expectReadable(tester, l.syncCardPausedOnPhone);
          expect(find.textContaining('busy'), findsNothing);
          expect(tester.takeException(), isNull);
        }
      }

      // Manual retry during the cooldown never reaches the server.
      await tester.runAsync(() => local.syncWal(wal: wal));
      expect(requests.where((p) => p.endsWith('/v2/sync-local-files')), hasLength(1));
      expect(wal.status, WalStatus.miss);

      // After Retry-After the card stops showing the pause and the same bytes upload.
      now = now.add(const Duration(seconds: 1801));
      sync.notifyListeners();
      await tester.pumpAndSettle();
      expect(find.text(l.syncCardBackendBusy), findsNothing);
      expect(find.text(l.sync), findsOneWidget, reason: 'Sync is back for a deliberate retry');
      status = 200;
      await tester.runAsync(() => local.syncWal(wal: wal));
      expect(requests.where((p) => p.endsWith('/v2/sync-local-files')), List.filled(2, 'POST /v2/sync-local-files'));
      expect(wal.status, isNot(WalStatus.miss));
    });
  }

  testWidgets('the phone line needs every waiting recording on this phone, grouped or not, and never held audio',
      (tester) async {
    final pendant = Wal(
      timerStart: 1790729000,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.sdcard,
      device: 'omi',
    );
    // Each case arms the cooldown with a real 503 on its first recording, then shows the cards.
    Wal phone(String name, {int start = 1790730000, bool held = false}) => Wal(
          timerStart: start,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'omi',
          filePath: '${name}_$start.bin',
          holdForUser: held,
        );
    final first = phone('audio_frag'), second = phone('audio_frag', start: 1790730060);
    final held = phone('audio_held', held: true), mixed = phone('audio_mixed');
    // label: (recording the 503 refuses, what the cards list afterwards, whether the line shows)
    final cases = <String, (Wal, List<Wal>, bool)>{
      // The multi-file card groups these two into one recording row.
      'two fragments of one recording': (first, [second, first], true),
      'held for a manual upload': (held, [held], false),
      'one phone copy, one still on the pendant': (mixed, [mixed, pendant], false),
      // The refused phone copy was deleted; only pendant audio is left waiting.
      'pendant only': (phone('audio_gone'), [pendant], false),
    };
    for (final MapEntry(key: label, value: (armed, wals, shows)) in cases.entries) {
      _limiter.clear();
      final (_, file) = await uploadThroughServer(tester, armed);
      expect(_limiter.reason, RateLimitReason.backendBusy, reason: label);
      expect(file.existsSync(), isTrue, reason: label);
      if (identical(armed, first)) {
        await tester.runAsync(
            () async => File((await Wal.getFilePath(second.filePath))!).writeAsBytes(List<int>.filled(1024, 7)));
      }
      final sync = _Sync(wals);
      addTearDown(sync.dispose);
      for (final page in pages.values) {
        await pumpCard(tester, page, sync, brightness: Brightness.light);
        expectReadable(tester, l.syncCardBackendBusy);
        if (shows) {
          expectReadable(tester, l.syncCardPausedOnPhone);
        } else {
          expect(find.text(l.syncCardPausedOnPhone), findsNothing, reason: '$label on ${page.runtimeType}');
        }
      }
    }
  });

  testWidgets('no phone copy (empty, or audio still on the pendant): the title alone, no location claim',
      (tester) async {
    await tester
        .runAsync(() async => _limiter.markLimited(retryAfterSeconds: 1800, reason: RateLimitReason.backendBusy));
    final pendant = Wal(
      timerStart: 1790730000,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.sdcard,
      device: 'omi',
    );
    for (final wals in [
      <Wal>[],
      [pendant]
    ]) {
      final sync = _Sync(wals);
      addTearDown(sync.dispose);
      for (final page in pages.values) {
        await pumpCard(tester, page, sync, brightness: Brightness.light, textScale: _largestText);
        expectReadable(tester, l.syncCardBackendBusy);
        expect(find.text(l.syncCardPausedOnPhone), findsNothing);
      }
    }
  });

  testWidgets('relaunch: the in-memory cooldown is gone and the pending copy offers Sync', (tester) async {
    final wal = _phoneWal('audio_relaunch_1790730000.bin');
    final (_, file) = await uploadThroughServer(tester, wal);
    expect(_limiter.reason, RateLimitReason.backendBusy);
    // A new process starts with an empty limiter; the WAL and its bytes are still on disk.
    _limiter.clear();
    final sync = _Sync([wal]);
    addTearDown(sync.dispose);
    for (final page in pages.values) {
      await pumpCard(tester, page, sync);
      expect(find.text(l.syncCardBackendBusy), findsNothing);
      expect(find.text(l.sync), findsOneWidget);
    }
    expect(file.existsSync(), isTrue);
  });

  testWidgets('German and Arabic (RTL) render the paused card in full at the largest text size', (tester) async {
    final wal = _phoneWal('audio_locale_1790730000.bin');
    await uploadThroughServer(tester, wal);
    final sync = _Sync([wal]);
    addTearDown(sync.dispose);
    for (final locale in const [Locale('de'), Locale('ar')]) {
      final loc = lookupAppLocalizations(locale);
      for (final page in pages.values) {
        await pumpCard(tester, page, sync, brightness: Brightness.light, textScale: _largestText, locale: locale);
        expectReadable(tester, loc.syncCardBackendBusy);
        expectReadable(tester, loc.syncCardPausedOnPhone);
        expect(tester.takeException(), isNull);
      }
    }
  });
}
