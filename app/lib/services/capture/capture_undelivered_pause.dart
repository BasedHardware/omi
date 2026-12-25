part of 'capture_controller.dart';

/// A pause the pendant has not confirmed: it was out of reach, or refused.
///
/// The pendant may still be recording, so the app says it is waiting instead of
/// Paused, and tries until the pendant confirms or the user resumes. The record
/// names its owner only by a digest and stays through sign-out: the owner's
/// pause is still delivered when they return, and nobody else's session replays
/// it.
class _UndeliveredPause {
  _UndeliveredPause(this._preferences);

  static const _retryDelays = [
    Duration(seconds: 2),
    Duration(seconds: 5),
    Duration(seconds: 15),
    Duration(seconds: 30),
  ];

  final SharedPreferencesUtil _preferences;

  /// Mute writes go out one at a time, so a retry cannot land after a newer Resume.
  Future<void> _writes = Future.value();
  Timer? _retry;
  int _attempts = 0;

  static String _ownerDigest(String uid, String deviceId) =>
      sha256.convert(utf8.encode('undelivered-pause:$uid:$deviceId')).toString();

  /// The pendant waiting for a pause, and whether the account signed in now made it.
  ({String deviceId, bool own})? get waiting {
    final saved = _preferences.getString(SharedPreferencesUtil.undeliveredPauseKey);
    final split = saved.indexOf(':');
    if (split < 0) return null;
    final deviceId = saved.substring(split + 1);
    return (deviceId: deviceId, own: saved.substring(0, split) == _ownerDigest(_preferences.uid, deviceId));
  }

  bool waitsFor(String deviceId) => waiting == (deviceId: deviceId, own: true);

  Future<void> remember(String deviceId) => _preferences.saveString(
      SharedPreferencesUtil.undeliveredPauseKey, '${_ownerDigest(_preferences.uid, deviceId)}:$deviceId');

  Future<void> forget() async {
    _retry?.cancel();
    if (waiting != null) await _preferences.saveString(SharedPreferencesUtil.undeliveredPauseKey, '');
  }

  Future<void> write(Future<void> Function() send) {
    final write = _writes.then((_) => send());
    _writes = write.then((_) {}, onError: (Object _) {});
    return write;
  }
}

extension UndeliveredPauseDelivery on CaptureController {
  /// Remembers a pause made while the pendant is away, or drops it for a Resume.
  Future<void> _setUndeliveredPause(bool paused) async {
    final deviceId = _pendantSuspension?.deviceId ?? _recordingDevice?.id ?? _preferences.btDevice.id;
    if (!paused) {
      await _undeliveredPause.forget();
    } else if (deviceId.isNotEmpty) {
      await _undeliveredPause.remember(deviceId);
    }
    _publishCaptureChange();
  }

  Future<DeviceMuteResolved> _resolveDeviceMute() async {
    final device = _recordingDevice;
    final waiting = _undeliveredPause.waiting;
    if (device != null && waiting?.deviceId == device.id) {
      // Another account uses this pendant now, or another phone read it since we
      // last could: what they set is newer than this pause.
      if (!waiting!.own || await _readByAnotherPhone(device.id)) {
        await _undeliveredPause.forget();
      } else {
        if (!isPaused) await _setCaptureMuted(true);
        _undeliveredPause._attempts = 0;
        await _deliverPause(device);
        return DeviceMuteResolved(isPaused);
      }
    }
    return DeviceMuteResolved(await applyReconnectMute(deviceMuted: await _readDeviceMute()));
  }

  Future<bool> _readByAnotherPhone(String deviceId) async {
    if (_pendantReadElsewhere != null) return _pendantReadElsewhere!(deviceId);
    final connection = await _ensureDeviceConnection(deviceId);
    return connection is OmiDeviceConnection && await connection.readByAnotherPhone();
  }

  /// Mutes [device] for a waiting pause, and again later on this link if it refuses.
  Future<void> _deliverPause(BtDevice device) async {
    final pause = _undeliveredPause;
    pause._retry?.cancel();
    try {
      await pause.write(() async {
        if (!pause.waitsFor(device.id)) return;
        await _sendDeviceMute(device, true);
        await pause.forget();
        await BatteryWidgetService().updateMuteState(true);
      });
    } catch (e) {
      Logger.debug('Pause not delivered to the pendant yet: $e');
      if (_captureControllerDisposed || !pause.waitsFor(device.id)) return;
      final delays = _UndeliveredPause._retryDelays;
      final delay = delays[pause._attempts.clamp(0, delays.length - 1)];
      pause._attempts++;
      pause._retry = lifetime.once(delay, () {
        // A new link asks again by itself.
        if (_recordingDevice?.id == device.id) unawaited(_deliverPause(device));
      });
    }
    _publishCaptureChange();
  }

  Future<bool?> _readDeviceMute() async {
    final device = _recordingDevice;
    if (device == null) return null;
    try {
      if (_deviceMuteReader != null) {
        return await _deviceMuteReader!(device.id);
      }
      final connection = await _ensureDeviceConnection(device.id);
      if (connection is OmiDeviceConnection) {
        return await connection.getCaptureMuted();
      }
    } catch (e) {
      Logger.debug('Failed to read device mute: $e');
    }
    return null;
  }

  Future<void> _writeDeviceMute(bool muted) async {
    final device = _recordingDevice;
    if (device == null) return;
    await _undeliveredPause.write(() async {
      await _sendDeviceMute(device, muted);
      await _undeliveredPause.forget();
    });
  }

  Future<void> _sendDeviceMute(BtDevice device, bool muted) async {
    if (_deviceMuteWriter != null) {
      await _deviceMuteWriter!(device.id, muted);
      return;
    }
    final connection = await _ensureDeviceConnection(device.id);
    if (connection == null) throw StateError('Capture connection unavailable');
    if (connection is OmiDeviceConnection) {
      await connection.setCaptureMuted(muted);
    }
  }
}
