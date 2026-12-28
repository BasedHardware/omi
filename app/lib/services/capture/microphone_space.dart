// Owns the free-space check for phone recording: before it starts, and while it runs.
// A recording never starts without room to save it, and one under way stops before the phone is full.
part of 'capture_controller.dart';

/// The microphone has not opened. Unknown space is reported separately.
class MicrophoneStorageDenied implements Exception {
  const MicrophoneStorageDenied({required this.unknown});
  final bool unknown;
}

enum MicStorageNotice { low, stopped, unconfirmed }

extension MicrophoneStorageControl on CaptureController {
  void installMicStorageNotices({
    required Future<void> Function(MicStorageNotice notice, bool background) present,
    required VoidCallback clear,
  }) {
    _micSpace.present = present;
    _micSpace.clear = clear;
    final syncs = _wal.getSyncs();
    if (syncs is! WalSyncs) return;
    final ring = syncs.ring;
    void failed() {
      final uid = _preferences.uid;
      if (_captureControllerDisposed || uid.isEmpty || uid == _deletingCaptureOwner) return;
      _micSpace.report(MicStorageNotice.unconfirmed, background: _appSuspended);
    }

    ring.onTransferSaveFailed = failed;
    lifetime.own(() {
      if (ring.onTransferSaveFailed == failed) ring.onTransferSaveFailed = null;
    });
  }

  Future<int?> _recordingHeadroom() async {
    final phone = _wal.getSyncs().phone;
    if (phone is! LocalWalSyncImpl) return null;
    try {
      return await phone.microphoneHeadroom();
    } catch (_) {
      return null;
    }
  }

  Future<void> _checkRunningMicrophone(bool Function() owns, Timer timer) async {
    if (_micSpace.checking) return;
    final epoch = _micSpace.epoch;
    _micSpace.checking = true;
    final room = await _recordingHeadroom();
    if (epoch != _micSpace.epoch) return;
    _micSpace.checking = false;
    if (!owns() || !timer.isActive || _micSpace.stopping) return;
    // A failed stat is not evidence that the phone is full. Keep the existing
    // writer's durability check and report any unconfirmed tail separately.
    if (room == null) return;
    if (room < _MicrophoneSpace.closeHeadroom) {
      _micSpace.stopping = true;
      timer.cancel();
      _queueMicrophoneStop('phone_storage');
    } else if (room < _MicrophoneSpace.warnHeadroom && !_micSpace.warned) {
      _micSpace.report(MicStorageNotice.low, background: _appSuspended);
    }
  }
}

class _MicrophoneSpace {
  // Additional to the existing 512 MiB floor. Leave room to flush the final
  // frame block, index and receipt before ordinary admission would refuse it.
  static const closeHeadroom = 1 << 20;
  static const warnHeadroom = 17 << 20;

  Future<void> Function(MicStorageNotice, bool)? present;
  VoidCallback? clear;
  MicrophoneStorageDenied? denied;
  bool warned = false;
  bool checking = false;
  bool stopping = false;
  int epoch = 0;
  MicStorageNotice? _notice;
  bool _inBackground = false;
  Future<void> _presentation = Future.value();

  void begin(int? room) {
    reset();
    checkStart(room);
  }

  void checkStart(int? room) {
    if (room == null || room < closeHeadroom) {
      denied = MicrophoneStorageDenied(unknown: room == null);
      throw denied!;
    }
  }

  void opened(int room, {required bool background}) {
    if (room < warnHeadroom) report(MicStorageNotice.low, background: background);
  }

  void report(MicStorageNotice notice, {required bool background}) {
    if (notice == MicStorageNotice.low) warned = true;
    _notice = notice;
    _inBackground = background;
    final generation = epoch;
    _queue(() async {
      if (generation == epoch && _notice == notice && _inBackground == background) {
        if (!background && notice != MicStorageNotice.low) _notice = null;
        await present?.call(notice, background);
      }
    });
  }

  void background() {
    final notice = _notice;
    if (notice != null && !_inBackground) report(notice, background: true);
  }

  void foreground() {
    if (!_inBackground) return;
    final notice = _notice;
    _inBackground = false;
    _queue(() => clear?.call());
    if (notice != null && notice != MicStorageNotice.low) report(notice, background: false);
  }

  void draining() {
    epoch++;
    checking = false;
    if (_notice == MicStorageNotice.low) {
      _notice = null;
      if (_inBackground) _queue(() => clear?.call());
      _inBackground = false;
    }
  }

  void reset() {
    draining();
    if (_inBackground) _queue(() => clear?.call());
    _notice = null;
    _inBackground = false;
    warned = false;
    stopping = false;
    denied = null;
  }

  // A previous account's delayed notification must settle before cancellation.
  void _queue(FutureOr<void> Function() action) {
    _presentation = _presentation.then((_) => action()).catchError((Object error) {
      Logger.debug('Storage notice unavailable: ${error.runtimeType}');
    });
  }
}
