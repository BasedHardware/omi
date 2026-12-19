// Keep the 10 s safety copy for unprotected sources. With firmware custody,
// the first buffered frame owns one deadline. Marks never push it out.
part of 'local_wal_sync.dart';

extension _PendantTailSchedule on LocalWalSyncImpl {
  bool get _protectedTail => _protectedSince != null;

  void _tailCustodyChanged(String deviceId) {
    if (_appBackground && deviceId == _deviceId) _syncTailSchedule();
  }

  void _syncTailSchedule() {
    if (_flushingTimer?.isActive != true) return;
    final protected =
        pendantTailDrainInterval == LocalWalSyncImpl.backgroundRingCustodyDrainInterval && LockedParkV2.enabled;
    if (_protectedTail == protected && (protected || _pendantTimer != null)) return;
    _pendantTimer?.cancel();
    _pendantTimer = null;
    _protectedSince = protected ? _now() : null;
    _pendantTicksSinceDrain = 0;
    if (protected) {
      if (_frames.isNotEmpty) _armProtectedTail();
    } else {
      _pendantTimer = _periodic(LocalWalSyncImpl.pendantDrainInterval, (_) => _tailTick());
    }
  }

  void _armProtectedTail() {
    // Stay aligned to lock even if a Standard batch owned the first frames.
    const interval = LocalWalSyncImpl.backgroundRingCustodyDrainInterval;
    final elapsed = _now().difference(_protectedSince!).inMicroseconds;
    final delay = interval - Duration(microseconds: elapsed % interval.inMicroseconds);
    _pendantTimer = _once(delay, () async {
      _pendantTimer = null;
      await _tailTick();
      // A failed seal or frames arriving during I/O still need a deadline.
      if (_protectedTail && _pendantTimer == null && _frames.isNotEmpty) _armProtectedTail();
    });
  }

  Future<void> _tailTick() async {
    final generation = _sessionGeneration;
    if (_walReady.isCompleted && !_initialIndexAdmissionPending) _heldWalSignal.hourly(_wals, _now());
    if (_protectedTail || _pendantTailDrainDue()) {
      await _logTickFailure('pendant drain', _drainPendantTail(generation));
    }
    if (!_protectedTail) await _logTickFailure('phone-mic drain', _drainPhoneTail(generation));
    _maybeRecoverOrphanAudio();
  }
}
