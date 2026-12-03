// Owns journal admission, replay and erasure for the authenticated account.
// A sign-out hold fences transport callbacks before exposing pending originals.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';

import 'package:path_provider/path_provider.dart';

import 'package:omi/env/env.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/logger.dart';

import 'leaf.dart';
import 'store.dart';
import 'transport.dart';

class JournalSignOutHold {
  final Future<void> settled;
  final void Function() release;
  final Future<void> Function(bool Function() allowed) upload;
  JournalSignOutHold(this.settled, this.release, this.upload);
}

/// One store for the app. SQLite fences a previous writer across process
/// restart. Only the authenticated account may enumerate or drain its rows.
class PendantJournal {
  static final instance = PendantJournal();
  PendantJournal();
  PendantJournal.withStore(PendantJournalStore store)
      : _store = store,
        _opening = Future.value(store);
  Future<PendantJournalStore>? _opening;
  PendantJournalStore? _store;
  JournalKey? _key;
  int? _source;
  Object? _controller;
  int _revision = 0;
  final _replays = <Future<void>>{};
  final _signOutHolds = <String, Object>{};
  Timer? _wake;
  Future<void>? _sending;
  bool Function()? _allowed;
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
      final deleted = await readDeletedAccountUids();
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
    _stream = null;
    _wake?.cancel();
    _wake = null;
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

  /// The ready message describes a registered, funded epoch and the current
  /// privacy generation. No cached advertisement is replayed after restart.
  Future<void> advertise(
    Object controller,
    dynamic capability, {
    required String owner,
    required String device,
    required String firmware,
    required bool Function() eligible,
    required bool Function() stream,
  }) async {
    if (_signOutHolds.containsKey(owner)) return;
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
        !eligible()) return;
    final gen = capability['generation'] as int;
    if (gen < 0 || gen >= 9007199254740992) return;
    final session = AuthService.instance.captureSessionSnapshot(expectedUid: owner);
    final base = Env.apiBaseUrl;
    if (session == null || base != Env.profile.defaultApiBaseUrl || Uri.parse(base!).scheme != 'https') return;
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
      if (!current() || !store.hasWriterCapacity) return;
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
      _stream = stream;
      // Refuse a reused epoch as a new writer, but recover previous pending
      // ranges even when this login currently has no new source to write.
      final qualified = firmware.isNotEmpty &&
          firmware != 'Unknown' &&
          capability['firmware'] == firmware &&
          capability['profile'] == 'omi-gatt-mtu100-opus320-v1';
      if (_signOutHolds.containsKey(owner)) return;
      _source = store.start(key, fragmentFloor: qualified ? 94 : 17);
    } catch (_) {
      Logger.debug('Pendant journal writer unavailable');
    }
    if (!current() || _key == null) return;
    _wake = Timer.periodic(const Duration(seconds: 2), (_) => unawaited(drain()));
    unawaited(drain());
  }

  bool append(Object controller, int counter, int fragment, List<int> bytes, {required bool end}) {
    final source = _source;
    if (source == null || !identical(controller, _controller)) return false;
    if (!(_allowed?.call() ?? false)) {
      disconnect(controller);
      return false;
    }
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
    if (end) {
      try {
        _store!.endAt(source, counter);
      } catch (_) {
        Logger.debug('Pendant journal End pending');
      } finally {
        _source = null;
      }
    }
    return true;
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
    if (store == null || key == null || current == null || !current() || _clock.elapsedMilliseconds < _retryAfter)
      return;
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
        final leaves = store.nextPage(key.owner, key.generation, live: _stream?.call() == true || _source == null);
        if (leaves.isEmpty) break;
        if (!await sendJournalPage(store, leaves, send: adapter.call, authorized: current, socket: preferSocket)) break;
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

  /// Stop both producers before taking the snapshot the confirmation describes.
  /// Any server Put already on the wire may finish. Its stale callback cannot
  /// mark local bytes STORED or remove them from an explicit local deletion.
  JournalSignOutHold holdForSignOut(String owner) {
    final token = Object();
    _signOutHolds[owner] = token;
    _revision++;
    if (_key?.owner == owner && _controller != null) disconnect(_controller!);
    final active = [..._replays, if (_sending case final send?) send];
    return JournalSignOutHold(Future.wait(active).then((_) {}), () {
      if (identical(_signOutHolds[owner], token)) _signOutHolds.remove(owner);
    }, (allowed) => _recover(owner, allowed, token));
  }

  Future<int> drainableFrames(String owner) async {
    if (_store == null && !await File(await _path()).exists()) return 0;
    return (await _open()).drainableFrames(owner);
  }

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
  Future<void> recover(String owner, bool Function() cloudAllowed) {
    final operation = _recover(owner, cloudAllowed, null);
    _replays.add(operation);
    return operation.whenComplete(() => _replays.remove(operation));
  }

  Future<void> _recover(String owner, bool Function() cloudAllowed, Object? hold) async {
    try {
      bool permitted() => identical(_signOutHolds[owner], hold) && cloudAllowed();
      if (!enabled || owner.isEmpty || !permitted() || !await hasReplayWork(owner) || !permitted()) return;
      if (_key?.owner == owner && _allowed?.call() == true) {
        await drain();
        return;
      }
      final auth = AuthService.instance;
      final session = auth.captureSessionSnapshot(expectedUid: owner);
      final base = Env.apiBaseUrl;
      final revision = _revision;
      if (session == null || base == null || base != Env.profile.defaultApiBaseUrl || !base.startsWith('https://'))
        return;
      bool current() =>
          revision == _revision &&
          auth.isSessionSnapshotCurrent(session) &&
          permitted() &&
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
          cap['generation'] is! int) return;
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
        final leaves = store.nextPage(owner, cap['generation'], live: false);
        if (leaves.isEmpty ||
            !await sendJournalPage(store, leaves, send: adapter.call, authorized: current, socket: false)) break;
      }
    } catch (_) {
      Logger.debug('Pendant journal recovery pending');
    }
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
