// Decides which recordings the pendant journal saves, and sends the audio the live socket lost.
// One store for the app. Only the signed-in account's rows are ever read, sent or handed on.
import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart' show visibleForTesting;
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart' show AppLifecycleListener, AppLifecycleState, WidgetsBinding;
import 'package:path_provider/path_provider.dart';
import 'package:provider/provider.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/capture_committed_event.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/telemetry/capture_intervals.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/logger.dart';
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

/// What the journal reads from the rest of the app.
class PendantJournalHost {
  const PendantJournalHost();

  bool enrolled() => AnalyticsManager().isBooleanFeatureEnabledCached(PendantJournal.enabledFlag);

  /// Null until the server has said whether this account keeps audio in the cloud.
  bool? cloudStorageOn() {
    final user = globalNavigatorKey.currentContext?.read<UserProvider>();
    return user == null || !user.privateCloudSyncKnown ? null : user.privateCloudSyncEnabled;
  }

  /// Whether the session that is signed in now is still the current one. Null when [owner] is not signed in.
  bool Function()? session(String owner) {
    final auth = AuthService.instance;
    final session = auth.captureSessionSnapshot(expectedUid: owner);
    return session == null ? null : () => auth.isSessionSnapshotCurrent(session);
  }

  bool sendsAudio() {
    final preferences = SharedPreferencesUtil();
    return !preferences.deviceMuted &&
        !preferences.useCustomStt &&
        !OnDeviceTranscriptionController.instance.shouldKeepAudioLocal;
  }

  /// Whether gaps are sent by themselves. Null while the flag is not known yet, also when it has no rule.
  bool? repairsGaps() => SharedPreferencesUtil().autoSyncOfflineRecordings
      ? AnalyticsManager().resolvedCachedBoolean(PendantJournal.enabledFlag)
      : false;

  Uri? endpoint() {
    final base = Env.apiBaseUrl;
    return base == null || !Env.journalAuthority(base) ? null : Uri.parse(base).resolve('v1/sync/audio/journal-gaps');
  }

  Future<String?> token() => AuthService.instance.getIdToken();

  LocalWalSyncImpl? phone() => switch (ServiceManager.instance().wal.getSyncs().phone) {
        final LocalWalSyncImpl phone => phone,
        _ => null,
      };

  Future<String> directory() async {
    final directory = Platform.isIOS
        ? await const MethodChannel('com.omi/pendant_journal').invokeMethod<String>('directory')
        : (await getApplicationSupportDirectory()).path;
    if (directory == null || directory.isEmpty) throw StateError('Journal directory unavailable');
    return directory;
  }

  int now() => DateTime.now().millisecondsSinceEpoch;
}

/// The account whose waiting audio is sent, and whether that is still allowed.
typedef _Sender = ({String owner, Uri endpoint, bool Function() allowed});

class PendantJournal {
  PendantJournal({this.host = const PendantJournalHost()});

  /// Replaced only by tests.
  static PendantJournal instance = PendantJournal();

  static const enabledFlag = 'pendant_journal';
  static const _decideMs = 30000;
  static const _roundPieces = 20; // With the pause below, under the server's 60 requests a minute.
  static const _roundPauseMs = 30000;
  static const _unknownFlagMs = 600000;
  static const _evidencePrefix = 'pendant_journal:';

  final PendantJournalHost host;
  Future<PendantJournalStore>? _opening;
  PendantJournalStore? _store;

  // The recording, decided at its first frame.
  Object? _controller;
  String? _recording;
  bool _enrolled = false;
  ({JournalSource key, int id})? _source;
  ({JournalSource key, int id})? _last; // The same after it closed.

  // Sending.
  late final _cadence = JournalDrainCadence(() => unawaited(drain()));
  _Sender? _sender;
  JournalTransport? _transport;
  Future<void>? _sending;
  bool _undecided = true; // A receipt, a refusal or an ended recording may settle more frames.
  int _decidedAt = 0;
  int _pausedUntil = 0;
  int? _flagUnknownSince;

  Future<String> _path() async => '${await host.directory()}/omi-pendant-v1.sqlite';

  Future<bool> _exists() async => _store != null || await File(await _path()).exists();

  Future<PendantJournalStore> _open() => _opening ??= () async {
        try {
          final path = await _path();
          final deleted = await readErasableAccountUids();
          final store = PendantJournalStore.open(path);
          for (final owner in deleted) {
            store.erase(owner, accountDeleted: true);
          }
          return _store = store;
        } catch (_) {
          _opening = null;
          rethrow;
        }
      }();

  /// Opens the store ahead of an enrolled recording's first frame.
  Future<void> prepare() async {
    if (_store != null || !host.enrolled()) return;
    try {
      await _open();
    } catch (_) {
      _enrolled = false; // This recording stays with the ordinary safety copy.
      Logger.debug('Pendant journal unavailable');
    }
  }

  // ---- Recording ------------------------------------------------------------------------------------

  /// Whether the journal may save the next frame of [recording]. The flag is read once, at the recording's
  /// first frame. [eligible] is null while the journal has to wait, for the cloud setting or a parked uplink; a
  /// frame that arrives while it is false leaves the rest of the recording to the ordinary safety copy.
  bool admits(Object controller, String recording, bool? Function() eligible) {
    if (!identical(controller, _controller) || recording != _recording) {
      _controller = controller;
      _recording = recording;
      _enrolled = host.enrolled();
      if (!_enrolled) _closeSource();
    }
    if (!_enrolled) return false;
    final now = eligible();
    if (now == false) _leaveRecording();
    if (now != true) return false;
    if (_store == null) unawaited(prepare());
    return _store != null;
  }

  /// Commits one completed frame before it goes to the socket. False leaves it to the ordinary safety copy.
  bool keep(JournalSource source, int frame, List<int> packet, {required int fragment, required bool live}) {
    final store = _store;
    if (store == null || !_enrolled) return false;
    try {
      // Audio that could never be sent does not belong here.
      if (_sender?.owner != source.owner && !_startSender(source.owner, () => host.cloudStorageOn() == true)) {
        _leaveRecording();
        return false;
      }
      if (_source?.key != source) {
        _closeSource();
        _last = _source = (key: source, id: store.start(source));
      }
      if (fragment == 0 && store.append(_source!.id, frame, host.now(), packet, live: live)) {
        CaptureIntervals.active?.journaledFrame(source.owner);
        _cadence.onPacket();
        return true;
      }
    } catch (_) {
      Logger.debug('Pendant journal storage unavailable');
    }
    _leaveRecording();
    return false;
  }

  /// Gives up [frame], the first part of a packet whose next part [keep] refused, so the ordinary copy has both.
  bool takeBack(String owner, String captureRoot, int clockEpoch, int frame) {
    final last = _last;
    if (last == null || last.key.owner != owner || last.key.captureRoot != captureRoot) return false;
    if (last.key.clockEpoch != clockEpoch) return false;
    try {
      return _store?.takeBack(last.id, frame) ?? false;
    } catch (_) {
      Logger.debug('Pendant journal storage unavailable');
      return false;
    }
  }

  void _leaveRecording() {
    _enrolled = false;
    _closeSource();
  }

  void _closeSource() {
    final source = _source;
    if (source == null) return;
    _source = null;
    _undecided = true;
    try {
      _store?.closeSource(source.id);
    } catch (_) {
      Logger.debug('Pendant journal seal pending');
    }
  }

  /// The recording ends here. Sending ends too, for a pause, a sign-out or a shutdown, unless only the pendant left.
  void disconnect(Object controller, {bool keepSending = false}) {
    if (!identical(controller, _controller)) return;
    _closeSource();
    if (!keepSending) _stopSender();
  }

  // ---- Receipts -------------------------------------------------------------------------------------

  /// Marks the frames a receipt proves and offers them to the playback copy.
  void receipt(MessageEvent event, String owner) {
    final store = _store;
    final receipt = switch (event) {
      AudioCustodyEvent() => event,
      CaptureCommittedEvent() => event.audioCustody,
      _ => null,
    };
    if (store == null || receipt == null) return;
    final phone = host.phone();
    final generation = phone?.sessionGeneration;
    try {
      _confirm(store, owner, receipt, phone, generation);
    } catch (_) {
      Logger.debug('Pendant journal receipt pending');
    }
  }

  void _confirm(
      PendantJournalStore store, String owner, AudioCustodyEvent event, LocalWalSyncImpl? phone, int? generation) {
    final confirmed = store.applyReceipt(owner, event);
    if (confirmed.isEmpty) return;
    _undecided = true;
    CaptureIntervals.active?.transfer(owner, receipts: 1);
    if (phone == null || generation == null) return;
    for (final run in confirmed) {
      phone.keepJournalPlayback(run, sessionGeneration: generation);
    }
  }

  // ---- Sending --------------------------------------------------------------------------------------

  bool _startSender(String owner, bool Function() cloudAllowed) {
    _stopSender();
    final session = host.session(owner);
    final endpoint = host.endpoint();
    if (session == null || endpoint == null) return false;
    bool allowed() => session() && cloudAllowed() && host.sendsAudio() && host.endpoint() == endpoint;
    _sender = (owner: owner, endpoint: endpoint, allowed: allowed);
    _undecided = true;
    _cadence.start();
    return true;
  }

  void _stopSender() {
    _sender = null;
    _cadence.stop();
    _transport?.close();
    _transport = null;
  }

  /// One round. The frames that wait for longer than a receipt takes are decided, then sent or handed on.
  Future<void> drain() => _sending ??= _round().whenComplete(() => _sending = null);

  Future<void> _round() async {
    final store = _store, sender = _sender, now = host.now();
    if (store == null || sender == null) return;
    bool current() => identical(sender, _sender) && sender.allowed();
    if (!current()) {
      _closeSource();
      _stopSender();
      return;
    }
    try {
      final repairs = _repairsGaps(now);
      if (repairs != null && (_undecided || now - _decidedAt >= _decideMs || now < _decidedAt)) {
        _undecided = false;
        _decidedAt = now;
        store.decide(sender.owner, now, repairGaps: repairs);
      }
      await _handOver(store, sender.owner, current);
      bool sends() => current() && host.repairsGaps() == true;
      if (sends() && now >= _pausedUntil) await _sendGaps(store, sender, current, sends);
      // Nothing left and nobody recording: no timer stays behind.
      if (identical(sender, _sender) && _source == null && !_undecided && !store.hasWork(sender.owner)) {
        _stopSender();
      }
    } catch (error) {
      Logger.debug('Pendant journal round pending: ${error.runtimeType}');
    }
  }

  /// False leaves gaps to the ordinary offline queue, which waits for a manual sync when Auto Sync is off. While the
  /// flag is not known nothing is decided, so a cold start keeps its gaps, but not for good.
  bool? _repairsGaps(int now) {
    final answer = host.repairsGaps();
    if (answer != null) {
      _flagUnknownSince = null;
      return answer;
    }
    return now - (_flagUnknownSince ??= now) < _unknownFlagMs ? null : false;
  }

  /// What an ended recording left without a receipt goes to the ordinary offline queue.
  Future<void> _handOver(PendantJournalStore store, String owner, bool Function() current) async {
    final phone = host.phone();
    if (phone == null) return;
    for (var i = 0; i < _roundPieces && current(); i++) {
      final run = store.nextOffline(owner);
      if (run == null) return;
      final file = await phone.adoptJournalRun(run, sessionGeneration: phone.sessionGeneration);
      if (file == null) return;
      store.release(run, file);
    }
  }

  Future<void> _sendGaps(
      PendantJournalStore store, _Sender sender, bool Function() current, bool Function() sends) async {
    final transport = _transport = JournalTransport(sender.endpoint, host.token, sends);
    try {
      for (var sent = 0; sends(); sent++) {
        if (sent == _roundPieces) {
          _pausedUntil = host.now() + _roundPauseMs;
          return;
        }
        final gap = store.nextGap(sender.owner, host.now());
        if (gap == null) return;
        final phone = host.phone();
        final generation = phone?.sessionGeneration;
        CaptureIntervals.active?.transfer(sender.owner, attempts: 1);
        final (:outcome, :receipts) = await transport.send(gap.toJson());
        // The account left or paused: the same cut is sent again when it may be.
        if (!current()) return;
        for (final receipt in receipts) {
          _confirm(store, sender.owner, receipt, phone, generation);
        }
        if (!sends()) return;
        if (outcome == JournalOutcome.closed) {
          store.closed(gap);
          _undecided = true;
        } else if (outcome == JournalOutcome.conflict) {
          store.conflicted(gap);
        } else if (store.isPending(gap)) {
          if (outcome == JournalOutcome.partial && store.sendRest(gap)) continue;
          // A 409 is an answer: the piece was not stored, so the attempt is not used up.
          final answered = outcome == JournalOutcome.partial || outcome == JournalOutcome.pending;
          store.failed(gap, host.now(), counted: !answered);
          return;
        }
      }
    } finally {
      transport.close();
      if (identical(_transport, transport)) _transport = null;
    }
  }

  /// Sends what an earlier recording of [owner] left behind, without a pendant.
  Future<void> recover(String owner, bool Function() cloudAllowed) async {
    if (owner.isEmpty || !cloudAllowed() || !await hasReplayWork(owner) || !cloudAllowed()) return;
    if (_sender?.owner != owner && !_startSender(owner, cloudAllowed)) return;
    await drain();
  }

  Future<bool> hasReplayWork(String owner) async =>
      owner.isNotEmpty && await _exists() && (await _open()).hasWork(owner);

  int? pendingRanges(String owner) => _store?.pendingRanges(owner);

  // ---- Proof for the pendant's own copy ---------------------------------------------------------------

  static String evidenceName(String captureRoot, int clockEpoch, int first) =>
      '$_evidencePrefix$captureRoot:$clockEpoch:$first';

  static bool isEvidence(String name) => name.startsWith(_evidencePrefix);

  /// The bytes of frames this process journaled. At once: a pendant that leaves takes the chance to prove them along.
  ({int bytes, String digest})? evidence(String owner, String captureRoot, int clockEpoch, int first, int count) =>
      _store?.evidence(owner, captureRoot, clockEpoch, first, count);

  /// The bytes behind [name], read again from the journal and, through [recording], from the offline recordings
  /// that took frames over.
  Future<({int bytes, String digest})?> evidenceNamed(
      String owner, String name, int count, Future<List<List<int>>?> Function(String file) recording) async {
    final parts = name.substring(_evidencePrefix.length).split(':');
    if (parts.length != 3) return null;
    final epoch = int.tryParse(parts[1]), first = int.tryParse(parts[2]);
    if (owner.isEmpty || epoch == null || first == null || !await _exists()) return null;
    final held = (await _open()).held(owner, parts.first, epoch, first, count);
    if (held == null) return null;
    for (final run in held.adopted) {
      final packets = await recording(run.file);
      if (packets == null || packets.length != run.end - run.first) return null;
      for (final (i, packet) in packets.indexed) {
        held.packets[run.first + i] = packet;
      }
    }
    return PendantJournalStore.proof(held.packets, first, count);
  }

  // ---- Account --------------------------------------------------------------------------------------

  Future<void> accountRestored(String owner) async {
    if (await _exists()) (await _open()).accountRestored(owner);
  }

  /// Deletes only [owner]'s audio. [accountDeleted] also refuses new audio until the account is restored.
  Future<void> erase(String owner, {required bool accountDeleted, required bool Function() authorized}) async {
    if (!await _exists()) return;
    final store = await _open();
    if (!authorized()) throw StateError('Account changed');
    if (_source?.key.owner == owner) _closeSource();
    if (_sender?.owner == owner) _stopSender();
    store.erase(owner, accountDeleted: accountDeleted);
  }
}
