// SCA-9455: what a locked phone does in ten minutes, counted.
//
// Every regression found on 2026-12-16 was an excess of countable work: worker
// messages carrying closures, a hash plus jsonEncode per lookup, Documents
// scans on the UI isolate, hidden polls while locked. This harness runs the
// production capture stack (CaptureReplayWorld) with a real phone's state,
// locks it on a virtual clock and counts that work. It never measures time.

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';
import 'package:shared_preferences_platform_interface/types.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/conversation_detail/live_conversation_refresher.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/capture/locked_uplink_park.dart';
import 'package:omi/services/devices/connectors/device_connection.dart' show RingInfo;
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/mobile_batch_vad.dart';
import 'package:omi/services/wals/mobile_standard_batch.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';
import 'package:omi/services/wals/wal_sqlite_index.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../../../integration_test/perf/heavy_fixture.dart';
import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';
import '../../support/capture/virtual_capture_time.dart';

const lockedMinuteOwner = 'locked-minute-owner';
final lockedMinutePendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

/// One run's counts. [counters] are totals over the locked window;
/// [timerSites] splits `timer_fires` by the app code that created each timer.
class LockedMinuteRun {
  LockedMinuteRun(this.historyRows, this.counters, this.timerSites, this.scenario, this.lockedSeconds);

  final int historyRows;
  final Map<String, int> counters;
  final Map<String, int> timerSites;

  /// Facts that prove the scenario ran as described (rows in the index, frames written), not budgets.
  final Map<String, int> scenario;
  final int lockedSeconds;
}

/// Runs the locked scenario: [syncedHistory] uploaded recordings and
/// [pendingBacklog] waiting ones on disk, a stale Standard-batch buffer, the
/// pendant streaming at [packetsPerSecond], the live conversation route open;
/// a foreground warm-up of [foreground], then the app paused for [locked].
Future<LockedMinuteRun> runLockedMinutes({
  required int syncedHistory,
  int pendingBacklog = 250,
  int packetsPerSecond = 50,
  Duration foreground = const Duration(seconds: 20),
  Duration locked = const Duration(minutes: 10),
}) async {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  final temp = await Directory.systemTemp.createTemp('omi-locked-minute-');
  final counts = _Counts();
  final router = _TimerRouter();
  final sqliteBefore = walSqliteStoreOverride;
  try {
    return await runZoned(
      () => IOOverrides.runWithIOOverrides(
        () => HttpOverrides.runWithHttpOverrides(
          () =>
              _run(binding, temp, counts, router, syncedHistory, pendingBacklog, packetsPerSecond, foreground, locked),
          _CountingHttpOverrides(counts),
        ),
        _CountingIOOverrides(counts),
      ),
      zoneSpecification: ZoneSpecification(
        createTimer: (self, parent, zone, duration, callback) =>
            router.timer(duration, callback) ?? parent.createTimer(zone, duration, callback),
        createPeriodicTimer: (self, parent, zone, period, callback) =>
            router.periodic(period, callback) ?? parent.createPeriodicTimer(zone, period, callback),
      ),
    );
  } finally {
    _stepLifecycle(binding, AppLifecycleState.resumed);
    ManualScheduler.recordSites = false;
    walSqliteStoreOverride = sqliteBefore;
    ReliabilityExperiments.overrideForTesting(null);
    await temp.delete(recursive: true);
  }
}

const _lifecycleOrder = [
  AppLifecycleState.resumed,
  AppLifecycleState.inactive,
  AppLifecycleState.hidden,
  AppLifecycleState.paused,
];

/// Moves the app one state at a time, as the platform does: listeners assert on a skipped state.
void _stepLifecycle(TestWidgetsFlutterBinding binding, AppLifecycleState target) {
  var index = _lifecycleOrder.indexOf(binding.lifecycleState ?? AppLifecycleState.resumed);
  final goal = _lifecycleOrder.indexOf(target);
  if (binding.lifecycleState == null) binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
  while (index != goal) {
    index += index < goal ? 1 : -1;
    binding.handleAppLifecycleStateChanged(_lifecycleOrder[index]);
  }
}

Future<LockedMinuteRun> _run(
  TestWidgetsFlutterBinding binding,
  Directory temp,
  _Counts counts,
  _TimerRouter router,
  int syncedHistory,
  int pendingBacklog,
  int packetsPerSecond,
  Duration foreground,
  Duration locked,
) async {
  final start = CaptureReplayWorld.defaultStart;
  final prefs = {'uid': lockedMinuteOwner};
  // Both runs start in front, so the lock is the same transition every time.
  _stepLifecycle(binding, AppLifecycleState.resumed);
  // Seed the phone before the app starts, as an existing install would be.
  TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
    const MethodChannel('plugins.flutter.io/path_provider'),
    (call) async => call.method == 'getApplicationDocumentsDirectory' ? temp.path : null,
  );
  SharedPreferences.setMockInitialValues(prefs);
  // The phone's ledger is wal_index.sqlite; test suites default to the JSON files.
  walSqliteStoreOverride = true;
  WalFileManager.resetIndexStoreForTesting();
  await seedPowerGymWalHistory(
    syncedCount: syncedHistory,
    pendingBacklogCount: pendingBacklog,
    ownerUid: lockedMinuteOwner,
    deviceId: lockedMinutePendant.id,
    deviceModel: 'Omi CV1',
    referenceTime: start,
  );
  _seedStaleBatchBuffer(temp);
  WalFileManager.resetIndexStoreForTesting();

  ReliabilityExperiments.overrideForTesting({LockedUplinkPark.experiment});
  ManualScheduler.recordSites = true;
  final world = await CaptureReplayWorld.boot(tempDir: temp, pendantCodec: BleAudioCodec.opus, initialPrefs: prefs);
  // Preferences writes, counted from here (boot replaced the mock store).
  SharedPreferencesStorePlatform.instance = _CountingPreferences(SharedPreferencesStorePlatform.instance, counts);
  router.scheduler = world.scheduler;
  world.scheduler.onFire = (timer) => counts.fire(timer.site ?? timer.label);
  _observeWorkers(counts);
  AnalyticsManager.resetForTesting();
  AnalyticsManager.configure(_CountingAnalytics());

  final link = ScriptedDeviceConnection();
  world.deviceConnection = link;
  final lifecycle = AppLifecycleListener(onStateChange: world.controller.onAppLifecycleChanged);
  final visibility = ValueNotifier(const ListenClientStateSnapshot(foreground: true, transcriptVisible: false));
  final batch = MobileStandardBatch(
    buffer: MobileBatchBuffer(directory: temp, now: world.clock.now, publish: (_) async {}),
    loadVad: () async => _SilentVad(),
    freeDiskBytes: () async => 1 << 40,
    visibility: visibility,
    ownerUid: () => lockedMinuteOwner,
    now: world.clock.now,
  );
  world.controller.installMobileStandardBatch(batch);
  final sync = SyncProvider(walService: world.wal, startBackgroundSync: false);
  // The live conversation route stays on top while the phone is locked.
  final detail = LiveConversationRefresher(
    read: () => null,
    inFront: () => true,
    refresh: () async {
      counts.add('http_requests');
      return true;
    },
  )..start();
  try {
    await PendantRingCustody.shared.beginConnection(
      lockedMinutePendant.id,
      1,
      RingInfo(readSeq: 0, writeSeq: 10, capacityPackets: 1000, droppedPackets: 0, packetSize: 444, ringId: 42),
      effectiveCaps: RingProtocol.capRingId,
    );
    PendantRingCustody.shared.setLivePersistEnabled(lockedMinutePendant.id, 1, true);
    await world.controller.streamDeviceRecording(device: lockedMinutePendant);
    await world.settle();
    final park = world.controller.lockedUplinkParkForTesting;
    park.wake = () => world.coordinator.wake(WakeTrigger.mobileBatchReady);
    park.burstWake = () {
      counts.add('park_bursts');
      return world.coordinator.wake(WakeTrigger.parkedUplinkBurst);
    };

    var seq = 0;
    Future<void> stream(Duration span, void Function(int second) afterSecond) async {
      for (var second = 0; second < span.inSeconds; second++) {
        for (var i = 0; i < packetsPerSecond; i++) {
          final n = seq++;
          link.emitRawAudio([n & 0xFF, (n >> 8) & 0xFF, 0, ...List<int>.filled(80, 7)]);
        }
        await world.elapse(const Duration(seconds: 1));
        afterSecond(second + 1);
      }
    }

    await stream(foreground, (_) {});
    // Lock: what the platform sends when the screen turns off.
    counts.reset(world);
    _stepLifecycle(binding, AppLifecycleState.paused);
    world.coordinator.setForeground(false);
    visibility.value = const ListenClientStateSnapshot(foreground: false, transcriptVisible: false);
    final framesBefore = await _walFrames(world);
    int? parkedAt;
    await stream(locked, (second) {
      if (parkedAt == null && park.parked) parkedAt = second;
      if (const bool.fromEnvironment('OMI_LOCKED_MINUTE_DEBUG') && second % 30 == 0) {
        debugPrint('locked ${second}s parked=${park.parked} blocker=${park.blocker} '
            'sends=${_Counts._socketSends(world)} sockets=${world.sockets.length}');
      }
    });
    await world.settle();
    counts.finish(world);
    counts.counters['park_entry_seconds'] = parkedAt ?? -1;
    final reader = WalSqliteStore.openReader(WalFileManager.sqliteIndexPathForTesting!);
    try {
      counts.scenario['index_rows'] = reader.rowCount;
    } finally {
      reader.dispose();
    }
    counts.scenario['wal_frames_written'] = await _walFrames(world) - framesBefore;
    return LockedMinuteRun(
        syncedHistory, Map.of(counts.counters), Map.of(counts.timerSites), Map.of(counts.scenario), locked.inSeconds);
  } finally {
    detail.dispose();
    sync.dispose();
    lifecycle.dispose();
    PendantRingCustody.shared.endConnection(lockedMinutePendant.id, 1);
    _clearWorkerObservers();
    router.scheduler = null;
    await world.dispose();
    AnalyticsManager.resetForTesting();
  }
}

Future<int> _walFrames(CaptureReplayWorld world) async {
  var frames = 0;
  for (final wal in await world.wal.syncs.phone.getAllWals()) {
    if (wal.device == lockedMinutePendant.id &&
        wal.timerStart >= CaptureReplayWorld.defaultStart.millisecondsSinceEpoch ~/ 1000) {
      frames += wal.totalFrames;
    }
  }
  return frames;
}

/// Leftover Standard-batch files from an earlier session, as on the M7 phone.
void _seedStaleBatchBuffer(Directory documents) {
  for (var i = 0; i < 40; i++) {
    File('${documents.path}/audio_omimobilebatch_stale_${1765000000 + i * 60}.bin')
        .writeAsBytesSync(Uint8List(16 * 1024), flush: false);
  }
}

class _SilentVad implements MobileBatchVad {
  @override
  Future<double> probability(List<int> opus) async => 0;
  @override
  Future<void> close() async {}
}

// ---- counters -----------------------------------------------------------------------------------

class _Counts {
  final counters = <String, int>{};
  final scenario = <String, int>{};
  final timerSites = <String, int>{};
  late int _offUiStart;
  late int _offUiFallbackStart;
  late int _spawnStart;
  late int _coverageHashStart;
  late int _rowKeyStart;
  late int _queuedAnalyticsStart;
  late int _worldHttpStart;
  late int _socketSendStart;
  late int _socketConnectStart;
  bool _counting = false;

  void add(String name, [int by = 1]) {
    if (_counting) counters[name] = (counters[name] ?? 0) + by;
  }

  void fire(String site) {
    if (!_counting) return;
    add('timer_fires');
    timerSites[site] = (timerSites[site] ?? 0) + 1;
  }

  int get _spawns =>
      WalFileManager.sqliteWorkerForTesting.spawnCountForTesting +
      WalFileManager.sqliteReaderForTesting.spawnCountForTesting;

  int get _analytics => AnalyticsManager.queuedEventCountForTesting + AnalyticsManager.droppedEventCountForTesting;

  static int _worldHttp(CaptureReplayWorld world) =>
      world.uploads.attempts.length + world.jobPolls.length + world.processCalls;
  static int _socketSends(CaptureReplayWorld world) => world.sockets
      .fold(0, (sum, socket) => sum + socket.transport.sentBinary.length + socket.transport.sentText.length);
  static int _socketConnects(CaptureReplayWorld world) =>
      world.sockets.fold(0, (sum, socket) => sum + socket.transport.connectAttempts);

  void reset(CaptureReplayWorld world) {
    _worldHttpStart = _worldHttp(world);
    _socketSendStart = _socketSends(world);
    _socketConnectStart = _socketConnects(world);
    counters.clear();
    timerSites.clear();
    for (final name in lockedMinuteCounters) {
      counters[name] = 0;
    }
    _offUiStart = offUiIsolateWorkerCompletions;
    _offUiFallbackStart = offUiIsolateFallbacks;
    _spawnStart = _spawns;
    _coverageHashStart = WalCoverageWaits.keyHashesForTesting;
    _rowKeyStart = WalSqliteStore.rowKeysForTesting;
    _queuedAnalyticsStart = _analytics;
    _counting = true;
  }

  void finish(CaptureReplayWorld world) {
    add('isolate_spawns', _spawns - _spawnStart + offUiIsolateWorkerCompletions - _offUiStart);
    add('isolate_closure_fallbacks', offUiIsolateFallbacks - _offUiFallbackStart);
    add('coverage_key_hashes', WalCoverageWaits.keyHashesForTesting - _coverageHashStart);
    add('row_key_json_encodes', WalSqliteStore.rowKeysForTesting - _rowKeyStart);
    add('analytics_events', _analytics - _queuedAnalyticsStart);
    add('http_requests', _worldHttp(world) - _worldHttpStart);
    add('socket_sends', _socketSends(world) - _socketSendStart);
    add('socket_connects', _socketConnects(world) - _socketConnectStart);
    _counting = false;
  }
}

/// Every counter the budget file must name, in report order.
const lockedMinuteCounters = [
  'isolate_messages',
  'isolate_message_bytes',
  'isolate_function_values',
  'isolate_spawns',
  'isolate_closure_fallbacks',
  'sqlite_commits',
  'sqlite_reads',
  'sqlite_other',
  'directory_listings',
  'sync_fs_calls',
  'coverage_key_hashes',
  'row_key_json_encodes',
  'preference_writes',
  'preference_write_bytes',
  'timer_fires',
  'http_requests',
  'socket_connects',
  'socket_sends',
  'analytics_events',
  'park_bursts',
];

_Counts? _workerCounts;

void _observeWorkers(_Counts counts) {
  _workerCounts = counts;
  WalFileManager.sqliteWorkerForTesting.onRequestForTesting = _onWorkerRequest;
  WalFileManager.sqliteReaderForTesting.onRequestForTesting = _onWorkerRequest;
}

void _clearWorkerObservers() {
  _workerCounts = null;
  WalFileManager.sqliteWorkerForTesting.onRequestForTesting = null;
  WalFileManager.sqliteReaderForTesting.onRequestForTesting = null;
}

void _onWorkerRequest(Object? message) {
  final counts = _workerCounts;
  if (counts == null) return;
  counts.add('isolate_messages');
  final size = _MessageSize()..visit(message);
  counts.add('isolate_message_bytes', size.bytes);
  counts.add('isolate_function_values', size.functions);
  if (message is List && message.isNotEmpty && message.first is int) {
    final op = WalSqliteOp.values[message.first as int];
    counts.add(op == WalSqliteOp.commit ? 'sqlite_commits' : (op.readOnly ? 'sqlite_reads' : 'sqlite_other'));
  }
}

/// Approximate bytes a message copies between isolates: plain data only. A
/// function value copies its whole captured context, which cannot be sized
/// here, so it is counted separately and budgeted at zero.
class _MessageSize {
  int bytes = 0;
  int functions = 0;

  void visit(Object? value) {
    switch (value) {
      case null || bool():
        bytes += 1;
      case num():
        bytes += 8;
      case String():
        bytes += value.length;
      case TypedData():
        bytes += value.lengthInBytes;
      case Function():
        functions++;
      case Iterable():
        bytes += 8;
        value.forEach(visit);
      case Map():
        bytes += 8;
        value.forEach((k, v) {
          visit(k);
          visit(v);
        });
      case Record():
        // Requests are lists; a record would be the reply envelope.
        bytes += 8;
      default:
        // A non-plain object (a Wal, a delta): its whole graph crosses.
        functions++;
    }
  }
}

class _TimerRouter {
  ManualScheduler? scheduler;

  Timer? timer(Duration duration, void Function() callback) {
    final target = scheduler;
    if (target == null || duration == Duration.zero) return null;
    return target.once(duration, callback);
  }

  Timer? periodic(Duration period, void Function(Timer) callback) => scheduler?.periodic(period, callback);
}

final class _CountingIOOverrides extends IOOverrides {
  _CountingIOOverrides(this.counts);
  final _Counts counts;

  @override
  Directory createDirectory(String path) => _CountingDirectory(super.createDirectory(path), counts);

  @override
  File createFile(String path) => _CountingFile(super.createFile(path), counts);

  @override
  FileStat statSync(String path) {
    counts.add('sync_fs_calls');
    return super.statSync(path);
  }

  @override
  FileSystemEntityType fseGetTypeSync(String path, bool followLinks) {
    counts.add('sync_fs_calls');
    return super.fseGetTypeSync(path, followLinks);
  }
}

class _CountingHttpOverrides extends HttpOverrides {
  _CountingHttpOverrides(this.counts);
  final _Counts counts;

  @override
  HttpClient createHttpClient(SecurityContext? context) => _RefusingHttpClient(counts);
}

/// Counts and refuses every request: the harness is hermetic.
class _RefusingHttpClient implements HttpClient {
  _RefusingHttpClient(this.counts);
  final _Counts counts;

  @override
  Future<HttpClientRequest> openUrl(String method, Uri url) async {
    counts.add('http_requests');
    throw const SocketException('locked-minute harness is offline');
  }

  @override
  Future<HttpClientRequest> getUrl(Uri url) => openUrl('GET', url);
  @override
  Future<HttpClientRequest> postUrl(Uri url) => openUrl('POST', url);
  @override
  void close({bool force = false}) {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _CountingPreferences extends SharedPreferencesStorePlatform {
  _CountingPreferences(this.inner, this.counts);
  final SharedPreferencesStorePlatform inner;
  final _Counts counts;

  void _write(Object? value) {
    counts.add('preference_writes');
    counts.add('preference_write_bytes', value.toString().length);
  }

  @override
  Future<bool> setValue(String valueType, String key, Object value) {
    _write(value);
    return inner.setValue(valueType, key, value);
  }

  @override
  Future<bool> remove(String key) {
    _write(key);
    return inner.remove(key);
  }

  @override
  Future<bool> clear() => inner.clear();
  @override
  Future<Map<String, Object>> getAll() => inner.getAll();
  @override
  Future<bool> clearWithParameters(ClearParameters parameters) => inner.clearWithParameters(parameters);
  @override
  Future<Map<String, Object>> getAllWithParameters(GetAllParameters parameters) =>
      inner.getAllWithParameters(parameters);
}

class _CountingAnalytics implements AnalyticsAdapter {
  @override
  bool get isInitialized => true;
  @override
  Future<void> init() async {}
  @override
  void identify({required String userId, Map<String, Object>? userProperties}) {}
  @override
  void alias({required String newUserId}) {}
  @override
  void track({required String eventName, Map<String, Object>? properties}) {}
  @override
  void setInteractionContext({String? screenName, required String target}) {}
  @override
  void registerSuperProperties(Map<String, Object> properties) {}
  @override
  void enable() {}
  @override
  void disable() {}
  @override
  void reset() {}
}

class _CountingDirectory implements Directory {
  _CountingDirectory(this._d, this._c);
  final Directory _d;
  final _Counts _c;

  @override
  Stream<FileSystemEntity> list({bool recursive = false, bool followLinks = true}) {
    _c.add('directory_listings');
    return _d.list(recursive: recursive, followLinks: followLinks);
  }

  @override
  List<FileSystemEntity> listSync({bool recursive = false, bool followLinks = true}) {
    _c.add('directory_listings');
    _c.add('sync_fs_calls');
    return _d.listSync(recursive: recursive, followLinks: followLinks);
  }

  T _sync<T>(T Function() call) {
    _c.add('sync_fs_calls');
    return call();
  }

  @override
  String get path => _d.path;
  @override
  Uri get uri => _d.uri;
  @override
  Directory get absolute => _d.absolute;
  @override
  Directory get parent => _d.parent;
  @override
  bool get isAbsolute => _d.isAbsolute;
  @override
  Future<Directory> create({bool recursive = false}) => _d.create(recursive: recursive);
  @override
  void createSync({bool recursive = false}) => _sync(() => _d.createSync(recursive: recursive));
  @override
  Future<Directory> createTemp([String? prefix]) => _d.createTemp(prefix);
  @override
  Directory createTempSync([String? prefix]) => _sync(() => _d.createTempSync(prefix));
  @override
  Future<String> resolveSymbolicLinks() => _d.resolveSymbolicLinks();
  @override
  String resolveSymbolicLinksSync() => _sync(_d.resolveSymbolicLinksSync);
  @override
  Future<Directory> rename(String newPath) => _d.rename(newPath);
  @override
  Directory renameSync(String newPath) => _sync(() => _d.renameSync(newPath));
  @override
  Future<FileSystemEntity> delete({bool recursive = false}) => _d.delete(recursive: recursive);
  @override
  void deleteSync({bool recursive = false}) => _sync(() => _d.deleteSync(recursive: recursive));
  @override
  Future<bool> exists() => _d.exists();
  @override
  bool existsSync() => _sync(_d.existsSync);
  @override
  Future<FileStat> stat() => _d.stat();
  @override
  FileStat statSync() => _sync(_d.statSync);
  @override
  Stream<FileSystemEvent> watch({int events = FileSystemEvent.all, bool recursive = false}) =>
      _d.watch(events: events, recursive: recursive);
  @override
  String toString() => _d.toString();
}

class _CountingFile implements File {
  _CountingFile(this._f, this._c);
  final File _f;
  final _Counts _c;

  T _sync<T>(T Function() call) {
    _c.add('sync_fs_calls');
    return call();
  }

  @override
  String get path => _f.path;
  @override
  Uri get uri => _f.uri;
  @override
  File get absolute => _f.absolute;
  @override
  Directory get parent => _f.parent;
  @override
  bool get isAbsolute => _f.isAbsolute;
  @override
  Future<File> create({bool recursive = false, bool exclusive = false}) =>
      _f.create(recursive: recursive, exclusive: exclusive);
  @override
  void createSync({bool recursive = false, bool exclusive = false}) =>
      _sync(() => _f.createSync(recursive: recursive, exclusive: exclusive));
  @override
  Future<File> rename(String newPath) => _f.rename(newPath);
  @override
  File renameSync(String newPath) => _sync(() => _f.renameSync(newPath));
  @override
  Future<File> copy(String newPath) => _f.copy(newPath);
  @override
  File copySync(String newPath) => _sync(() => _f.copySync(newPath));
  @override
  Future<int> length() => _f.length();
  @override
  int lengthSync() => _sync(_f.lengthSync);
  @override
  Future<DateTime> lastAccessed() => _f.lastAccessed();
  @override
  DateTime lastAccessedSync() => _sync(_f.lastAccessedSync);
  @override
  Future setLastAccessed(DateTime time) => _f.setLastAccessed(time);
  @override
  void setLastAccessedSync(DateTime time) => _sync(() => _f.setLastAccessedSync(time));
  @override
  Future<DateTime> lastModified() => _f.lastModified();
  @override
  DateTime lastModifiedSync() => _sync(_f.lastModifiedSync);
  @override
  Future setLastModified(DateTime time) => _f.setLastModified(time);
  @override
  void setLastModifiedSync(DateTime time) => _sync(() => _f.setLastModifiedSync(time));
  @override
  Future<RandomAccessFile> open({FileMode mode = FileMode.read}) => _f.open(mode: mode);
  @override
  RandomAccessFile openSync({FileMode mode = FileMode.read}) => _sync(() => _f.openSync(mode: mode));
  @override
  Stream<List<int>> openRead([int? start, int? end]) => _f.openRead(start, end);
  @override
  IOSink openWrite({FileMode mode = FileMode.write, Encoding encoding = utf8}) =>
      _f.openWrite(mode: mode, encoding: encoding);
  @override
  Future<Uint8List> readAsBytes() => _f.readAsBytes();
  @override
  Uint8List readAsBytesSync() => _sync(_f.readAsBytesSync);
  @override
  Future<String> readAsString({Encoding encoding = utf8}) => _f.readAsString(encoding: encoding);
  @override
  String readAsStringSync({Encoding encoding = utf8}) => _sync(() => _f.readAsStringSync(encoding: encoding));
  @override
  Future<List<String>> readAsLines({Encoding encoding = utf8}) => _f.readAsLines(encoding: encoding);
  @override
  List<String> readAsLinesSync({Encoding encoding = utf8}) => _sync(() => _f.readAsLinesSync(encoding: encoding));
  @override
  Future<File> writeAsBytes(List<int> bytes, {FileMode mode = FileMode.write, bool flush = false}) =>
      _f.writeAsBytes(bytes, mode: mode, flush: flush);
  @override
  void writeAsBytesSync(List<int> bytes, {FileMode mode = FileMode.write, bool flush = false}) =>
      _sync(() => _f.writeAsBytesSync(bytes, mode: mode, flush: flush));
  @override
  Future<File> writeAsString(String contents,
          {FileMode mode = FileMode.write, Encoding encoding = utf8, bool flush = false}) =>
      _f.writeAsString(contents, mode: mode, encoding: encoding, flush: flush);
  @override
  void writeAsStringSync(String contents,
          {FileMode mode = FileMode.write, Encoding encoding = utf8, bool flush = false}) =>
      _sync(() => _f.writeAsStringSync(contents, mode: mode, encoding: encoding, flush: flush));
  @override
  Future<bool> exists() => _f.exists();
  @override
  bool existsSync() => _sync(_f.existsSync);
  @override
  Future<FileSystemEntity> delete({bool recursive = false}) => _f.delete(recursive: recursive);
  @override
  void deleteSync({bool recursive = false}) => _sync(() => _f.deleteSync(recursive: recursive));
  @override
  Future<String> resolveSymbolicLinks() => _f.resolveSymbolicLinks();
  @override
  String resolveSymbolicLinksSync() => _sync(_f.resolveSymbolicLinksSync);
  @override
  Future<FileStat> stat() => _f.stat();
  @override
  FileStat statSync() => _sync(_f.statSync);
  @override
  Stream<FileSystemEvent> watch({int events = FileSystemEvent.all, bool recursive = false}) =>
      _f.watch(events: events, recursive: recursive);
  @override
  String toString() => _f.toString();
}
