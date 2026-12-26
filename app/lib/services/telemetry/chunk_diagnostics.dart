// Sends bounded technical metadata from retained phone recordings.
// Each account on this installation can turn off reports in Data & Privacy.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:crypto/crypto.dart';
import 'package:flutter/widgets.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/env/environment_profile.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/experiments/chunk_diagnostics_gate.dart';
import 'package:omi/services/pendant_journal/runtime.dart';
import 'package:omi/services/telemetry/capture_intervals.dart';
import 'package:omi/services/telemetry/foreground_poll.dart';
import 'package:omi/services/telemetry/phone_resource_observations.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

const _period = Duration(hours: 12);
final _receipt =
    RegExp(r'^(bp_(wh_)?[0-9a-f]{64}|(bp_)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$');

/// Never serialize the WAL itself: it also owns audio, locations and conversation material.
Map<String, Object>? chunkDiagnosticRow(Wal wal,
    {required String uid, required Hmac key, required int consentMs, required int sinceMs, required int observedMs}) {
  if (wal.ownerUid != uid ||
      wal.storage != WalStorage.disk ||
      wal.playbackCopy ||
      wal.holdForUser ||
      wal.onDeviceOnly ||
      wal.capturedOnDeviceOnly == true ||
      wal.status == WalStatus.inProgress) {
    return null;
  }
  final interval = syncUploadAudioBounds([wal]);
  if (!interval.start.isFinite || !interval.end.isFinite || interval.end < interval.start) return null;
  final start = (interval.start * 1000).round();
  final end = (interval.end * 1000).round();
  if (start < consentMs || end > observedMs) return null;
  final empty = wal.status == WalStatus.synced && wal.uploadRejectionReason == WalUploadRejection.emptyClip;
  int observedStamp(int stamp) => stamp >= consentMs && stamp <= observedMs ? stamp : 0;
  final confirmed = wal.status == WalStatus.synced && !empty ? observedStamp(wal.syncedAt * 1000) : 0;
  final accepted = observedStamp(wal.uploadedAt * 1000);
  final sealed = observedStamp(wal.sealedAtMs ?? 0);
  if (wal.status == WalStatus.synced && max(end, max(confirmed, accepted)) < sinceMs) return null;
  final handle = wal.jobId ?? wal.lastDiagnosticReceipt;
  return {
    'key': key.convert(utf8.encode(wal.custodyPath)).toString(),
    'start_ms': start,
    'end_ms': end,
    'estimated': wal.clockRun != null,
    'state': empty ? 'empty_local' : wal.status.name,
    if (sealed > 0) 'sealed_ms': sealed,
    if (accepted > 0) 'phone_accepted_ms': accepted,
    if (confirmed > 0) 'phone_confirmed_ms': confirmed,
    if (handle != null && _receipt.hasMatch(handle)) 'receipt': handle,
  };
}

/// The foreground cooldown is independent of the scheduled upload watermark.
class ChunkDiagnosticsCadence {
  final int now;
  final int consent;
  final int lastScheduled;
  final int lastOpenAttempt;

  const ChunkDiagnosticsCadence(
      {required this.now, required this.consent, required this.lastScheduled, required this.lastOpenAttempt});

  bool get scheduled => consent > 0 && now - max(lastScheduled, consent) >= _period.inMilliseconds;
  bool get screen =>
      consent > 0 && (lastOpenAttempt < consent || now - lastOpenAttempt >= const Duration(minutes: 1).inMilliseconds);
  int get floor => max(consent, now - const Duration(days: 30).inMilliseconds);
  int since({required bool full}) => full ? floor : max(lastScheduled, floor);
}

class _PendingReport {
  final String owner;
  final int consent;
  final int observed;
  final bool coversSchedule;
  final List<String> pages;
  int next = 0;

  _PendingReport(this.owner, this.consent, this.observed, this.coversSchedule, this.pages);
}

class ChunkDiagnostics with WidgetsBindingObserver {
  static final instance = ChunkDiagnostics();
  final _prefs = SharedPreferencesUtil();
  LocalWalSyncImpl? _phone;
  late final ForegroundPoll _poll = ForegroundPoll(
    const Duration(minutes: 10),
    () => unawaited(sendIfDue()),
  );
  http.Client? _client;
  bool _busy = false;
  bool _runAgain = false;
  String? _openOwner;
  _PendingReport? _pending;
  int _revision = 0;
  DateTime? _nextAttempt;

  String _prefix(String uid) => 'chunk_diagnostics_${sha256.convert(utf8.encode(uid))}';
  int enabledSince(String uid) {
    final since = _prefs.getInt('${_prefix(uid)}_since');
    return since > _prefs.getInt('chunk_diagnostics_revoked_at') ? since : 0;
  }

  bool _needsEnrollment(String uid) =>
      _prefs.getInt('${_prefix(uid)}_since', defaultValue: -1) == -1 &&
      _prefs.getInt('chunk_diagnostics_revoked_at') == 0;

  bool sharingEnabled(String uid) =>
      AnalyticsManager.trackingEnabled && (enabledSince(uid) > 0 || _needsEnrollment(uid));

  /// The first eligible wake starts a prospective window. Zero is an explicit opt-out.
  Future<int> ensureEnrollment(String uid) async {
    if (_needsEnrollment(uid) && !await setEnabled(uid, true)) return 0;
    return enabledSince(uid);
  }

  Future<bool> setEnabled(String uid, bool value) async {
    final session = AuthService.instance.captureSessionSnapshot(expectedUid: uid);
    if (session == null) return false;
    _cancel();
    final base = _prefix(uid);
    final requestedAt = DateTime.now().millisecondsSinceEpoch;
    final revision = _revision;
    if (value) {
      if (enabledSince(uid) > 0) return true;
      if (!AnalyticsManager.trackingEnabled) return false;
      final random = Random.secure();
      if (!await _prefs.saveString('${base}_salt', base64Encode(List.generate(32, (_) => random.nextInt(256))))) {
        return false;
      }
    }
    if (revision != _revision || !AuthService.instance.isSessionSnapshotCurrent(session)) return false;
    final saved = await _prefs.saveInt('${base}_since', value ? requestedAt : 0);
    if (saved && !value) await _prefs.remove('${base}_capture');
    if (saved && value && _phone != null && !_busy) unawaited(sendIfDue());
    return saved;
  }

  void start(LocalWalSyncImpl phone) {
    stop();
    if (!Platform.isIOS && !Platform.isAndroid) return;
    PhoneResourceObservations.instance.start();
    _phone = phone;
    unawaited(phone.walReady.then((_) {
      if (identical(_phone, phone) && !ForegroundPoll.suppressed(WidgetsBinding.instance.lifecycleState)) {
        unawaited(sendIfDue());
      }
    }));
    WidgetsBinding.instance.addObserver(this);
    AnalyticsManager.trackingConsent.addListener(_cancel);
    AnalyticsManager.settledIdentity.addListener(_identityChanged);
    _poll.start();
    if (!ForegroundPoll.suppressed(WidgetsBinding.instance.lifecycleState)) {
      unawaited(sendIfDue());
    }
  }

  void _identityChanged() {
    final owner = _openOwner;
    _cancel();
    final uid = AnalyticsManager.settledIdentity.value;
    if (uid == null) return;
    if (uid == owner) _openOwner = owner;
    if (_busy) {
      _runAgain = true;
    } else if (!ForegroundPoll.suppressed(WidgetsBinding.instance.lifecycleState)) {
      unawaited(sendIfDue());
    }
  }

  void screenOpened() {
    if (!Platform.isIOS && !Platform.isAndroid || !AnalyticsManager.trackingEnabled) return;
    final uid = AuthService.instance.captureSessionSnapshot()?.ownerUid;
    if (uid == null || enabledSince(uid) <= 0) return;
    _openOwner = uid;
    if (_busy) {
      _runAgain = true;
    } else {
      unawaited(sendIfDue());
    }
  }

  void _cancel() {
    _runAgain = false;
    _openOwner = null;
    CaptureIntervals.active = null;
    _revision++;
    _pending = null;
    _client?.close();
    _nextAttempt = null;
  }

  void stop() {
    if (!_poll.active) return;
    CaptureIntervals.active?.checkpoint(boundary: true);
    _poll.stop();
    WidgetsBinding.instance.removeObserver(this);
    AnalyticsManager.trackingConsent.removeListener(_cancel);
    AnalyticsManager.settledIdentity.removeListener(_identityChanged);
    PhoneResourceObservations.instance.stop();
    _phone = null;
    _cancel();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (!_poll.active) return;
    CaptureIntervals.active?.checkpoint(boundary: true);
    _poll.onLifecycle(state);
    if (state == AppLifecycleState.resumed) unawaited(sendIfDue());
  }

  Future<void> sendIfDue() async {
    if (!ForegroundPoll.suppressed(WidgetsBinding.instance.lifecycleState)) {
      unawaited(PhoneResourceObservations.instance.sample());
    }
    final phone = _phone;
    if (_busy || phone == null || !AnalyticsManager.trackingEnabled) return;
    _busy = true;
    try {
      final auth = AuthService.instance;
      final session = auth.captureSessionSnapshot();
      final base = Env.apiBaseUrl;
      if (session == null ||
          base == null ||
          ![AppEnvironmentProfile.production, AppEnvironmentProfile.mobileBeta]
              .any((p) => Uri.parse(base).resolve('/') == Uri.parse(p.defaultApiBaseUrl)) ||
          Env.hasApiBaseUrlOverride) {
        return;
      }
      final uid = session.ownerUid;
      if (AnalyticsManager.settledIdentity.value != uid) return;
      final enabled = await ensureEnrollment(uid);
      if (enabled <= 0) return;
      final prefix = _prefix(uid);
      if (!auth.isSessionSnapshotCurrent(session) ||
          !identical(_phone, phone) ||
          AnalyticsManager.settledIdentity.value != uid ||
          !AnalyticsManager.trackingEnabled ||
          enabledSince(uid) != enabled) {
        return;
      }
      final previous = CaptureIntervals.active;
      final firstWake = previous == null || previous.owner != uid || previous.consent != enabled;
      if (firstWake) {
        final storageKey = '${prefix}_capture';
        late final CaptureIntervals intervals;
        intervals = CaptureIntervals(
          owner: uid,
          consent: enabled,
          saved: _prefs.getString(storageKey),
          now: () => DateTime.now().millisecondsSinceEpoch,
          eligible: () =>
              AnalyticsManager.trackingEnabled &&
              AnalyticsManager.settledIdentity.value == uid &&
              enabledSince(uid) == enabled &&
              AnalyticsManager().isBooleanFeatureEnabledCached(ChunkDiagnosticsGate.enabledFlag),
          pendingRanges: () => PendantJournal.instance.pendingRanges(uid),
          pendingWals: () => phone.pendingPendantWals(intervals),
          save: (data) => _prefs.saveString(storageKey, data),
        );
        CaptureIntervals.active = intervals;
      }
      final last = _prefs.getInt('${prefix}_last');
      final now = DateTime.now().toUtc();
      final observed = now.millisecondsSinceEpoch;
      final cadence = ChunkDiagnosticsCadence(
          now: observed, consent: enabled, lastScheduled: last, lastOpenAttempt: _prefs.getInt('${prefix}_opened'));
      final requested = _openOwner == uid;
      final open = requested && cadence.screen;
      if (requested && !open) _openOwner = null;
      if (!phone.fleetInventoryReady ||
          (!open && (!cadence.scheduled && _pending == null || now.isBefore(_nextAttempt ?? DateTime(1970))))) {
        // Identity settlement clears the flag cache. Start observation before
        // the first 12-hour report even if no other feature reloads flags.
        if (firstWake && !AnalyticsManager().isBooleanFeatureEnabledCached(ChunkDiagnosticsGate.enabledFlag)) {
          unawaited(ChunkDiagnosticsGate.refresh());
        }
        return;
      }
      final generation = phone.sessionGeneration;
      final revision = _revision;
      bool current() =>
          revision == _revision &&
          identical(_phone, phone) &&
          phone.sessionGeneration == generation &&
          phone.fleetInventoryReady &&
          AnalyticsManager.trackingEnabled &&
          AnalyticsManager.settledIdentity.value == uid &&
          auth.isSessionSnapshotCurrent(session) &&
          enabledSince(uid) == enabled;
      if (!current()) return;
      final capture = CaptureIntervals.active;
      capture?.checkpoint(at: observed, boundary: true);
      final device = _prefs.btDevice;
      if (open) {
        _openOwner = null;
        // Reserve the minute before any network call, including failed attempts and across app restarts.
        if (!await _prefs.saveInt('${prefix}_opened', observed) || !current()) return;
      }
      _nextAttempt = now.add(const Duration(minutes: 10));
      final admitted = await ChunkDiagnosticsGate.refresh();
      if (!current()) return;
      if (!admitted) {
        _nextAttempt = now.add(_period);
        return;
      }
      final token = await auth.getIdToken();
      if (!current() || token == null || token.isEmpty) return;
      var pending = _pending;
      if (open ||
          pending == null ||
          pending.owner != uid ||
          pending.consent != enabled ||
          observed - pending.observed >= const Duration(days: 1).inMilliseconds) {
        final salt = _prefs.getString('${prefix}_salt');
        if (salt.isEmpty) return;
        final key = Hmac(sha256, base64Decode(salt));
        final rows = await phone.getAllWals();
        final since = cadence.since(full: open);
        final captureRows = capture?.intervals(since, observed) ?? [];
        final chunks = <Map<String, Object>>[];
        var omitted = 0;
        for (var i = 0; i < rows.length; i++) {
          if (i % 100 == 0) {
            await Future<void>.delayed(Duration.zero);
            if (!current()) return;
          }
          final row = chunkDiagnosticRow(rows[i],
              uid: uid, key: key, consentMs: cadence.floor, sinceMs: since, observedMs: observed);
          if (row == null) continue;
          if (chunks.length == 200 * 64) {
            omitted++;
          } else {
            chunks.add(row);
          }
        }
        final health = device.id.isEmpty ? <String, int>{} : await _health(device.id, since, observed);
        if (omitted == 0) {
          health['pending_audio_ms'] = chunks
              .where((c) => c['state'] == 'miss')
              .fold<int>(0, (total, c) => total + (c['end_ms'] as int) - (c['start_ms'] as int));
        }
        final pages = max(1, (chunks.length + 199) ~/ 200);
        final resources = PhoneResourceObservations.instance;
        await resources.ensureLoaded();
        if (!current()) return;
        final resourceRows = resources.intervals(max(enabled, since), observed);
        final storage = resources.storageSince(enabled, observed);
        final firmware = device.firmwareRevision;
        final bodies = <String>[];
        for (var page = 0; page < pages; page++) {
          final body = <String, Object?>{
            'version': 1,
            'window': observed ~/ _period.inMilliseconds,
            'observed_ms': observed,
            'since_ms': since,
            'report_id': key.convert(utf8.encode('report/$observed')).toString(),
            'page': page,
            'pages': pages,
            'omitted': omitted,
            'platform': Platform.operatingSystem,
            'build': int.tryParse(PlatformManager.instance.appBuild),
            if (device.id.isNotEmpty && RegExp(r'^\d{1,4}\.\d{1,4}\.\d{1,4}$').hasMatch(firmware)) 'firmware': firmware,
            'health': health,
            'chunks': chunks.sublist(page * 200, min((page + 1) * 200, chunks.length)),
          };
          if (page == 0) {
            if (storage.isNotEmpty) body['phone_storage'] = storage;
            // Preserve the parent's page body bound even for a dense 200-chunk page.
            var budget = 128 * 1024 - utf8.encode(jsonEncode(body)).length - 64;
            final counts = <Map<String, int>>[];
            for (final row in captureRows.reversed) {
              budget -= jsonEncode(row).length + 1;
              if (budget < 0) break;
              counts.add(row);
            }
            if (counts.isNotEmpty) body['capture_intervals'] = counts.reversed.toList();
            final included = <Map<String, Object>>[];
            for (final row in resourceRows.reversed) {
              final interval = {
                ...row,
                'interval_id': key.convert(utf8.encode("resource/${row['start_ms']}/${row['end_ms']}")).toString(),
              };
              budget -= jsonEncode(interval).length + 1;
              if (budget < 0) break;
              included.add(interval);
            }
            if (included.isNotEmpty) body['phone_intervals'] = included.reversed.toList();
          }
          bodies.add(jsonEncode(body));
        }
        if (!current()) return;
        pending = _pending = _PendingReport(uid, enabled, observed, cadence.scheduled, bodies);
      }
      final client = _client = http.Client();
      final uri = Uri.parse('${base.endsWith('/') ? base : '$base/'}v1/mobile/chunk-diagnostics');
      while (pending.next < pending.pages.length) {
        if (!current()) return;
        final request = http.Request('POST', uri)
          ..followRedirects = false
          ..headers.addAll({'Authorization': 'Bearer $token', 'Content-Type': 'application/json'})
          ..body = pending.pages[pending.next];
        final response = await client.send(request).timeout(const Duration(seconds: 15));
        await response.stream.drain<void>().timeout(const Duration(seconds: 5));
        if (response.statusCode != 201) return;
        pending.next++;
      }
      if (current() && (!pending.coversSchedule || await _prefs.saveInt('${prefix}_last', pending.observed))) {
        _pending = null;
      }
    } catch (_) {
      // A later app wake retries; telemetry cannot fail a recording or show a dialog.
    } finally {
      _client?.close();
      _client = null;
      _busy = false;
      if (_runAgain) {
        _runAgain = false;
        unawaited(sendIfDue());
      }
    }
  }

  Future<Map<String, int>> _health(String id, int since, int now) async {
    final result = <String, int>{};
    final native = BleHostApi();
    try {
      final snapshot = await native.getDeviceDiagnostics(id).timeout(const Duration(seconds: 2));
      final events = snapshot.disconnectHistory.where((e) => e.timestamp >= since && e.timestamp <= now);
      result['reconnects'] = events.where((e) => e.timeToReconnectMs > 0).length;
      result['failed_connects'] = events.where((e) => e.eventType == 'fail_to_connect').length;
      final levels = events.map((e) => e.lastRssi).where((v) => v >= -127 && v < 0);
      if (levels.isNotEmpty) result['weakest_disconnect_rssi'] = levels.reduce(min);
    } catch (_) {}
    try {
      final samples = await native.getBatteryHistory(id).timeout(const Duration(seconds: 2));
      final levels = samples
          .where((p) => p.timestamp >= since && p.timestamp <= now)
          .map((p) => p.level)
          .where((v) => v >= 0 && v <= 100);
      if (levels.isNotEmpty) {
        result['battery_min'] = levels.reduce(min);
        result['battery_max'] = levels.reduce(max);
      }
    } catch (_) {}
    try {
      // This getter reads retained native diagnostics. Only two integer counters cross the wire.
      final nativeJson = await native.getExtendedDeviceDiagnostics(id).timeout(const Duration(seconds: 2));
      final extended = jsonDecode(nativeJson);
      if (extended is Map) {
        for (final field in ['received', 'expected']) {
          final count = extended['audio_packets_$field'];
          if (count is int && count >= 0 && count <= 2147483647) result['packets_$field'] = count;
        }
      }
    } catch (_) {}
    return result;
  }
}
