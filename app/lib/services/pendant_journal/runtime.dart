import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:uuid/uuid.dart';

import 'package:flutter/foundation.dart' show visibleForTesting;
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart' show AppLifecycleListener, AppLifecycleState, WidgetsBinding;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';

import 'package:path_provider/path_provider.dart';

import 'package:omi/env/env.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/logger.dart';

import 'package:omi/services/telemetry/capture_intervals.dart';
import 'leaf.dart';
import 'store.dart';
import 'transport.dart';

/// When the journal sends. In front, every two seconds. In the background no timer runs: the packets that
/// keep arriving start one drain per [backgroundInterval] (a parked uplink's burst interval), so the CPU
/// is never woken for it and the radio sleeps in between. Leaving and returning drain at once.
@visibleForTesting
class JournalDrainCadence {
  JournalDrainCadence(this._drain, {DateTime Function()? now}) : _now = now ?? DateTime.now;

  static const foregroundInterval = Duration(seconds: 2);
  static const backgroundInterval = Duration(seconds: 150);

  final void Function() _drain;
  final DateTime Function() _now;
  Timer? _wake;
  AppLifecycleListener? _lifecycle;
  bool _foreground = true;
  late DateTime _drainedAt;

  static bool _inFront(AppLifecycleState? state) =>
      state == null || state == AppLifecycleState.resumed || state == AppLifecycleState.inactive;

  void start() {
    stop();
    _lifecycle = AppLifecycleListener(onStateChange: onLifecycle);
    _foreground = _inFront(WidgetsBinding.instance.lifecycleState);
    _arm();
  }

  void stop() {
    _wake?.cancel();
    _wake = null;
    _lifecycle?.dispose();
    _lifecycle = null;
  }

  void onLifecycle(AppLifecycleState state) {
    final foreground = _inFront(state);
    if (foreground == _foreground) return;
    _foreground = foreground;
    _wake?.cancel();
    _wake = null;
    _arm();
  }

  void onPacket() {
    if (_foreground) return;
    final elapsed = _now().difference(_drainedAt);
    if (!elapsed.isNegative && elapsed < backgroundInterval) return;
    _run();
  }

  void _arm() {
    if (_foreground) _wake = Timer.periodic(foregroundInterval, (_) => _run());
    _run();
  }

  void _run() {
    _drainedAt = _now();
    _drain();
  }
}

/// One store for the app. SQLite fences a previous writer across process
/// restart. Only the authenticated account may enumerate or drain its rows.
class PendantJournal {
  static final instance = PendantJournal();
  Future<PendantJournalStore>? _opening;
  PendantJournalStore? _store;
  JournalKey? _key;
  int? _source;
  bool _awaitingFrameStart = true;
  Object? _controller;
  int _revision = 0;
  late final _cadence = JournalDrainCadence(() => unawaited(drain()));
  Timer? _renewal;
  Future<void>? _sending;
  final _replay = JournalReplay();
  bool Function()? _allowed;
  bool Function()? _eligible;
  bool Function()? _stream;
  int _httpUntil = 0;
  int _retryAfter = 0;
  final _clock = Stopwatch()..start();

  static const enabled = bool.fromEnvironment('OMI_PENDANT_JOURNAL', defaultValue: true);

  Future<String> _path() async {
    final directory = Platform.isIOS
        ? await const MethodChannel('com.omi/pendant_journal').invokeMethod<String>('directory')
        : (await getApplicationSupportDirectory()).path;
    if (directory == null || directory.isEmpty) throw StateError('Journal directory unavailable');
    return '$directory/omi-pendant-v1.sqlite';
  }

  Future<PendantJournalStore> _open() async {
    final cached = _opening;
    if (cached != null) return cached;
    final result = () async {
      final path = await _path();
      final deleted = await readErasableAccountUids();
      final store = PendantJournalStore.open(path);
      for (final owner in deleted) {
        store.erase(owner, pendingOnly: false);
      }
      return _store = store;
    }();
    _opening = result;
    try {
      return await result;
    } catch (_) {
      _opening = null;
      rethrow;
    }
  }

  void disconnect(Object controller) {
    if (!identical(controller, _controller)) return;
    _revision++;
    _allowed = null;
    _eligible = null;
    _stream = null;
    _renewal?.cancel();
    _renewal = null;
    _cadence.stop();
    final source = _source;
    _source = null;
    _key = null;
    _controller = null;
    if (source != null) {
      try {
        _store?.closeSource(source);
      } catch (_) {
        Logger.debug('Pendant journal seal pending');
      }
    }
  }

  /// Old listen servers do not advertise v1. A capable phone can explicitly
  /// negotiate with the REST receiver while legacy capture continues.
  Future<Object?> register(String owner, String device, bool Function() eligible) async {
    final base = Env.apiBaseUrl;
    final auth = AuthService.instance;
    // Cheap gates first: a socket without an eligible owner never touches the auth session.
    if (!enabled || base == null || !Env.journalAuthority(base) || !eligible()) return null;
    final principal = auth.captureSessionSnapshot(expectedUid: owner);
    if (principal == null) return null;
    bool current() => Env.apiBaseUrl == base && auth.isSessionSnapshotCurrent(principal) && eligible();
    final existing = _key;
    final epoch = _source != null && existing?.owner == owner && existing?.device == device
        ? existing!.epoch
        : const Uuid().v4().replaceAll('-', '');
    final response = await executeApi<Object?>(
        request: ApiRequest(
            url: Uri.parse(base).resolve('v1/pendant-journal/epochs').toString(),
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({'version': 1, 'device': device, 'epoch': epoch})),
        decode: jsonDecode,
        canSend: current);
    if (!current() || response is! ApiSuccess<Object?>) return null;
    final data = response.data;
    return data is Map && data['epoch'] == epoch ? data : null;
  }

  /// The ready message describes a registered, funded epoch and the current
  /// privacy generation. No cached advertisement is replayed after restart.
  Future<void> advertise(
    Object controller,
    dynamic capability, {
    required String owner,
    required String device,
    required bool Function() eligible,
    required bool Function() stream,
  }) async {
    if (_key != null &&
        identical(controller, _controller) &&
        capability is Map &&
        _allowed?.call() == true &&
        capability['version'] is int &&
        capability['version'] == 1 &&
        capability['enabled'] == true &&
        capability['cloud_audio'] == true &&
        capability['owner'] == _key!.owner &&
        owner == _key!.owner &&
        capability['device'] == _key!.device &&
        device == _key!.device &&
        capability['epoch'] == _key!.epoch &&
        capability['generation'] is int &&
        capability['generation'] == _key!.generation) {
      return;
    }
    if (_controller != null) disconnect(_controller!);
    if (!enabled ||
        capability is! Map ||
        capability['version'] != 1 ||
        capability['version'] is! int ||
        capability['enabled'] != true ||
        capability['cloud_audio'] != true ||
        capability['owner'] != owner ||
        capability['device'] != device ||
        capability['generation'] is! int ||
        capability['epoch'] is! String ||
        !RegExp(r'^[a-f0-9]{32}$').hasMatch(capability['epoch']) ||
        !RegExp(r'^[a-f0-9]{64}$').hasMatch(device) ||
        owner.isEmpty ||
        !eligible()) {
      return;
    }
    final gen = capability['generation'] as int;
    if (gen < 0 || gen >= 9007199254740992) return;
    final session = AuthService.instance.captureSessionSnapshot(expectedUid: owner);
    final base = Env.apiBaseUrl;
    if (session == null || base == null || !Env.journalAuthority(base)) return;
    final key = (owner: owner, device: device, epoch: capability['epoch'] as String, generation: gen);
    _retryAfter = 0;
    _controller = controller;
    final revision = ++_revision;
    bool current() =>
        revision == _revision &&
        Env.apiBaseUrl == base &&
        AuthService.instance.isSessionSnapshotCurrent(session) &&
        eligible();
    try {
      final store = await _open();
      if (!current()) return;
      // A full journal still owns pending audio. Only start() needs writer capacity.
      // Offer is read-only. Probe the actual data path while legacy capture
      // continues. These synthetic bytes are never put or claimed as audio.
      final probe = [
        JournalLeaf.seal(key, 0, [
          Uint8List.fromList([0xf8, 0xff, 0xfe])
        ])
      ];
      final offer = envelope(probe);
      final adapter =
          JournalTransport(Uri.parse(base).resolve('v1/pendant-journal'), AuthService.instance.getIdToken, current);
      final states = receiptStates(probe, offer, await adapter.call(offer, false));
      if (!current() || states.single != 'missing') return;
      _key = key;
      _allowed = current;
      _eligible = eligible;
      _stream = stream;
      // Refuse a reused epoch as a new writer, but recover previous pending
      // ranges even when this login currently has no new source to write.
      // The Omi Opus BLE path sends audio only at ATT MTU >= 100.
      // ATT notification and Omi fragment headers consume three bytes each.
      if (store.hasWriterCapacity) _source = store.start(key, fragmentFloor: 100 - 3 - 3);
      _awaitingFrameStart = true;
    } catch (_) {
      Logger.debug('Pendant journal writer unavailable');
    }
    if (!current() || _key == null) return;
    _cadence.start();
  }

  bool append(Object controller, int counter, int fragment, List<int> bytes) {
    final source = _source;
    if (source == null || !identical(controller, _controller)) return false;
    if (!(_allowed?.call() ?? false)) {
      disconnect(controller);
      return false;
    }
    if (_awaitingFrameStart && fragment != 0) return false;
    try {
      if (!_store!.append(source, counter, fragment, bytes)) {
        _source = null;
        return false;
      }
    } catch (_) {
      // The failed packet continues immediately through normal capture.
      _sealWriter();
      Logger.debug('Pendant journal storage unavailable');
      return false;
    }
    if (fragment == 0) CaptureIntervals.active?.journaledFrame(_key!.owner);
    _awaitingFrameStart = false;
    _cadence.onPacket();
    return true;
  }

  bool endAt(Object controller, int counter) {
    final source = _source;
    if (source == null || !identical(controller, _controller)) return false;
    try {
      if (!_store!.endAt(source, counter)) return false;
      _source = null;
      unawaited(drain());
      return true;
    } catch (_) {
      Logger.debug('Pendant journal End pending');
      return false;
    }
  }

  Future<void> renewAfterEnd(
    Object controller, {
    required bool Function() currentSocket,
  }) async {
    final key = _key;
    final authorized = _allowed;
    final eligible = _eligible;
    final stream = _stream;
    if (key == null ||
        authorized == null ||
        eligible == null ||
        stream == null ||
        !identical(controller, _controller) ||
        !authorized()) {
      return;
    }
    await _renew(controller, key, eligible, stream, currentSocket);
  }

  // Retries until this socket has a writer again: a failed registration and a
  // failed re-advertisement (probe refused, storage full, transport error) both
  // leave _source null. advertise() bumps the revision, so the retry is keyed
  // on the controller, eligibility and socket instead of the old writer.
  Future<void> _renew(Object controller, JournalKey key, bool Function() eligible, bool Function() stream,
      bool Function() currentSocket) async {
    bool live() => _source == null && identical(controller, _controller) && eligible() && currentSocket();
    final offer = await register(key.owner, key.device, live);
    // The new epoch gets its own writer. Both epochs remain drainable by owner
    // and generation, including the terminal short page of the earlier epoch.
    if (offer != null && live()) {
      await advertise(controller, offer, owner: key.owner, device: key.device, eligible: eligible, stream: stream);
    }
    if (!live()) return;
    _renewal?.cancel();
    _renewal = Timer(const Duration(seconds: 10), () {
      if (live()) unawaited(_renew(controller, key, eligible, stream, currentSocket));
    });
  }

  void _sealWriter() {
    final source = _source;
    _source = null;
    if (source != null) {
      try {
        _store?.closeSource(source);
      } catch (_) {
        Logger.debug('Pendant journal seal pending');
      }
    }
  }

  Future<void> drain() {
    final current = _sending;
    if (current != null) return current;
    final run = _pump();
    _sending = run;
    return run.whenComplete(() => _sending = null);
  }

  Future<void> _pump() async {
    final key = _key;
    final store = _store;
    final current = _allowed;
    if (store == null || key == null || current == null || !current() || _clock.elapsedMilliseconds < _retryAfter) {
      return;
    }
    final endpoint = Uri.parse(Env.apiBaseUrl!).resolve('v1/pendant-journal');
    final adapter = JournalTransport(endpoint, AuthService.instance.getIdToken, current);
    final preferSocket = _stream?.call() == true && _clock.elapsedMilliseconds >= _httpUntil;
    try {
      final end = store.nextEnd(key.owner, key.generation);
      if (end != null) {
        final reply = await adapter.call(end, preferSocket);
        if (!current()) return;
        store.endStored(key.owner, end, reply);
      }
      for (var i = 0; i < 8 && current(); i++) {
        if (!await _replay.sendNext(store, key.owner, key.generation,
            live: _stream?.call() == true || _source == null,
            send: adapter.call,
            authorized: current,
            socket: preferSocket)) {
          break;
        }
      }
    } catch (error) {
      if (!current()) return;
      if (preferSocket) {
        _httpUntil = _clock.elapsedMilliseconds + 60000;
        await _pump();
      } else {
        _retryAfter = _clock.elapsedMilliseconds + 60000;
        // A transport delay does not revoke the writer. An authoritative
        // refusal hands subsequent notifications back to released capture.
        if (error is JournalAdmissionRefused) _sealWriter();
      }
      Logger.debug('Pendant journal transfer pending');
    }
  }

  int? pendingRanges(String owner) => _store?.pendingRanges(owner);

  Future<int> pendingFrames(String owner) async {
    if (_store == null && !await File(await _path()).exists()) return 0;
    return (await _open()).pendingFrames(owner);
  }

  Future<bool> hasReplayWork(String owner) async {
    if (!enabled || owner.isEmpty || (_store == null && !await File(await _path()).exists())) return false;
    return (await _open()).hasReplayWork(owner);
  }

  /// A returning account can flush its closed sources without a paired device.
  /// Discovery carries no manifest or audio. Old servers answer 404.
  Future<void> recover(String owner, bool Function() cloudAllowed) async {
    try {
      if (!enabled || owner.isEmpty || !cloudAllowed() || !await hasReplayWork(owner)) return;
      if (_key?.owner == owner && _allowed?.call() == true) {
        await drain();
        return;
      }
      final auth = AuthService.instance;
      final session = auth.captureSessionSnapshot(expectedUid: owner);
      final base = Env.apiBaseUrl;
      final revision = _revision;
      if (session == null || base == null || !Env.journalAuthority(base)) return;
      bool current() =>
          revision == _revision &&
          auth.isSessionSnapshotCurrent(session) &&
          cloudAllowed() &&
          !SharedPreferencesUtil().useCustomStt &&
          !OnDeviceTranscriptionController.instance.shouldKeepAudioLocal &&
          Env.apiBaseUrl == base;
      if (!current()) return;
      final endpoint = Uri.parse(base).resolve('v1/pendant-journal');
      final result = await executeApi<Object?>(
          request: ApiRequest(url: '$endpoint/capabilities', method: 'GET'), decode: jsonDecode, canSend: current);
      if (!current() || result is! ApiSuccess<Object?>) return;
      final cap = result.data;
      if (cap is! Map ||
          cap['owner'] != owner ||
          cap['version'] is! int ||
          cap['version'] != 1 ||
          cap['cloud_audio'] != true ||
          cap['replay'] != true ||
          cap['generation'] is! int) {
        return;
      }
      final store = await _open();
      final adapter = JournalTransport(endpoint, auth.getIdToken, current);
      while (current()) {
        final end = store.nextEnd(owner, cap['generation']);
        if (end != null) {
          final response = await adapter.call(end, false);
          if (!current()) return;
          store.endStored(owner, end, response);
          continue;
        }
        if (!await _replay.sendNext(store, owner, cap['generation'],
            live: false, send: adapter.call, authorized: current, socket: false)) {
          break;
        }
      }
    } catch (_) {
      Logger.debug('Pendant journal recovery pending');
    }
  }

  Future<void> accountRestored(String owner) async {
    if (_store == null && !await File(await _path()).exists()) return;
    (await _open()).accountRestored(owner);
  }

  Future<void> erase(String owner, {required bool pendingOnly, required bool Function() authorized}) async {
    if (_store == null && !await File(await _path()).exists()) return;
    final store = await _open();
    if (!authorized()) throw StateError('Account changed');
    if (_key?.owner == owner && _controller != null) disconnect(_controller!);
    _revision++; // Fence any recovery issued without a live capture controller.
    store.erase(owner, pendingOnly: pendingOnly);
  }
}
