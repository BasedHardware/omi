part of 'capture_controller.dart';

/// A phone-only onboarding take. No transcript, upload or durable audio exists
/// until Save. Stopping input and deciding whether to keep the take are distinct.
abstract interface class PhoneMicDraft {
  Future<bool> pause();
  Future<bool> save();
  Future<void> discard();
}

extension _DraftFinish on CaptureController {
  // A notification or Live Activity can also ask to finish. A private take
  // has no live conversation to process. Stop only its own input for review.
  CaptureEvent _finishEvent(FinishRequested event) {
    final key = _phoneDraft?.sessionKey;
    if (key == null || (event.phoneSessionKey != null && key != event.phoneSessionKey) || !ownsPhoneMicSession(key)) {
      return event;
    }
    return PhoneStopRequested(reason: 'user_stopped', userStop: true, sessionKey: key);
  }

  Future<void> _requestFinish(FinishRequested event) async {
    final outcome = await _capture.dispatch(_finishEvent(event));
    outcome.throwIfFailed();
  }
}

class _PhoneDraft implements PhoneMicDraft {
  _PhoneDraft(this.controller, this.ledger, this.admits, this.onLevel, this.onStopped)
      : owner = controller._preferences.uid,
        generation = ledger.sessionGeneration,
        revision = controller._preferences.sttRevision {
    _latchPolicy();
  }

  final CaptureController controller;
  final LocalWalSyncImpl ledger;
  final String owner;
  final int generation;
  final int revision;
  final bool Function() admits;
  final void Function(double) onLevel;
  final VoidCallback onStopped;
  bool localOnly = false;
  String? sessionKey;
  late String recording;
  late DateTime started;
  // MicrophoneFrames emits 100 Opus packets/s, each at most 80 bytes.
  static const _frameLimit = 120 * 100;
  final _frames = <List<int>>[];
  bool _stopped = false;
  bool _discarded = false;
  bool _saved = false;
  Future<bool>? _saving;
  Future<bool>? _pausing;

  bool get _current =>
      !_discarded &&
      admits() &&
      !controller._captureControllerDisposed &&
      owner == controller._preferences.uid &&
      owner != controller._deletingCaptureOwner &&
      controller._auth.isSignedIn() &&
      ledger.sessionGeneration == generation;

  void bind(ActiveCaptureSession? session) {
    if (!_current || session == null || session.accountId != owner || session.recordingId == null) {
      throw StateError('Phone draft owner retired');
    }
    _latchPolicy();
    sessionKey = session.sessionKey;
    recording = session.recordingId!;
    started = controller._now();
  }

  // Privacy is monotonic within a take. An on-device route can be transient
  // (e.g. overflow) without ever changing the user’s stored preference.
  void _latchPolicy() {
    if (localOnly) return;
    localOnly = LocalSttCustody.keepsPhoneAudio ||
        OnDeviceTranscriptionController.instance.shouldKeepAudioLocal ||
        controller._preferences.sttWritePending ||
        controller._preferences.sttRevision != revision ||
        controller._preferences.onDeviceSttSelected;
  }

  void accept(WalFrame frame) {
    if (_stopped || !_current || _frames.length >= _frameLimit || frame.payload.isEmpty) return;
    _latchPolicy();
    _frames.add(frame.payload);
    if (_frames.length % 6 == 1) onLevel((frame.payload.length / 80).clamp(0.0, 1.0));
    if (_frames.length == _frameLimit) controller._queueMicrophoneStop('draft_limit');
  }

  void stopped() {
    _stopped = true;
    if (_current && _frames.isNotEmpty) controller._reviewingPhoneDraft = this;
    if (_pausing == null && !_discarded) scheduleMicrotask(onStopped);
  }

  void retire() {
    if (identical(controller._reviewingPhoneDraft, this)) controller._reviewingPhoneDraft = null;
    _discarded = true;
    _frames.clear();
  }

  @override
  Future<bool> pause() => _pausing ??= _pause();

  Future<bool> _pause() async {
    final key = sessionKey;
    if (!_stopped && key != null && controller.ownsPhoneMicSession(key)) {
      try {
        await controller.stopPhoneMicSession(key);
      } catch (e) {
        Logger.debug('First recording stop failed: ${e.runtimeType}');
      }
    } else if (!_stopped && key != null && identical(controller._phoneDraft, this)) {
      // An interruption can stage the loss of mic ownership before input.stop()
      // delivers its last frames. Join that stop instead of caching an empty take.
      await controller._capture.pendingDrain;
    }
    return _current && _stopped && _frames.isNotEmpty;
  }

  @override
  Future<bool> save() => _saving ??= _save().whenComplete(() => _saving = null);

  Future<bool> _save() async {
    if (_saved) return true;
    if (!await pause() || !_current) return false;
    _latchPolicy();
    try {
      final wal = await ledger.savePhoneDraft(
        recording: recording,
        owner: owner,
        generation: generation,
        started: started,
        frames: _frames,
        localOnly: localOnly,
        current: () => _current,
      );
      if (wal == null) return false;
      _saved = true;
      retire();
      // The committed take is already safe. A transient recovery failure must
      // never turn Save into a second write. Use the capture owner's wake path.
      if (isAutoUploadEligible(wal)) {
        unawaited(controller._autoSyncSessionWals(trigger: WakeTrigger.liveTailDurable).catchError(
              (Object e, StackTrace stack) => controller._reportDetachedCaptureError('phone draft recovery', e, stack),
            ));
      }
      return true;
    } catch (e) {
      Logger.debug('First recording save failed: ${e.runtimeType}');
      return false;
    }
  }

  @override
  Future<void> discard() async {
    if (_saving != null) await _saving;
    retire();
    await pause();
  }
}
