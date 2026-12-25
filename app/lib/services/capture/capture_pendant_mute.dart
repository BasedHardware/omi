part of 'capture_controller.dart';

/// A Pause or Resume the pendant has not confirmed, and what it last confirmed to
/// this phone. Both outlive the process.
///
/// Stored per pendant as `{last: bool?, asks: {digest(account, pendant): muted}}`.
/// The digest keeps a request through sign-out without naming its owner, and out
/// of any other account's session.
class _PendantMuteRequests {
  _PendantMuteRequests(this._preferences);

  final SharedPreferencesUtil _preferences;

  static String _owner(String uid, String deviceId) =>
      sha256.convert(utf8.encode('pendant-mute:$uid:$deviceId')).toString();

  Map<String, dynamic> _load() {
    try {
      return jsonDecode(_preferences.getString(SharedPreferencesUtil.pendantMuteRequestsKey)) as Map<String, dynamic>;
    } catch (_) {
      return {};
    }
  }

  Map<String, dynamic>? _entry(String deviceId) => _load()[deviceId] as Map<String, dynamic>?;

  Future<void> _save(String deviceId, {required bool? last, required Map<String, dynamic> asks}) {
    final all = _load();
    all[deviceId] = {'last': last, 'asks': asks};
    return _preferences.saveString(SharedPreferencesUtil.pendantMuteRequestsKey, jsonEncode(all));
  }

  bool isKnown(String deviceId) => _entry(deviceId) != null;

  /// What the account signed in now last asked for and the pendant has not confirmed.
  bool? asked(String deviceId) =>
      (_entry(deviceId)?['asks'] as Map<String, dynamic>?)?[_owner(_preferences.uid, deviceId)] as bool?;

  /// The mute the pendant last confirmed to this phone; null after a write whose reply was lost.
  bool? last(String deviceId) => _entry(deviceId)?['last'] as bool?;

  /// Saves the newest request on this phone. It replaces everybody's older one.
  Future<void> ask(String deviceId, bool? muted) =>
      _save(deviceId, last: last(deviceId), asks: {if (muted != null) _owner(_preferences.uid, deviceId): muted});

  /// A read. Only this account's own request can be settled by it.
  Future<void> read(String deviceId, bool? muted, {bool settled = false}) async {
    final entry = _entry(deviceId);
    final asks = {...?entry?['asks'] as Map<String, dynamic>?};
    if (settled) asks.remove(_owner(_preferences.uid, deviceId));
    if (entry != null && entry['last'] == muted && asks.length == (entry['asks'] as Map).length) return;
    await _save(deviceId, last: muted, asks: asks);
  }

  /// A write leaves for the pendant: until it answers, its state is not known.
  Future<void> sending(String deviceId) => read(deviceId, null);

  /// The pendant confirmed a write, which is newer than every request waiting on this phone.
  Future<void> wrote(String deviceId, bool? muted) => _save(deviceId, last: muted, asks: {});
}

/// What one physical link said about the pendant's mute. It says nothing about any other link.
class _PendantMuteEvidence {
  const _PendantMuteEvidence(this.deviceId, this.reading, this.connection, this.link);
  final String deviceId;
  final CaptureMuteReading reading;
  final OmiDeviceConnection? connection;
  final Object? link;

  bool get current => connection == null || connection!.captureMuteLink == link;
}

/// Pause and Resume of the pendant itself. The pendant is asked first and its
/// answer decides; a request it has not confirmed is saved and asked again.
extension PendantMuteSync on CaptureController {
  static const _retryDelays = [
    Duration(seconds: 2),
    Duration(seconds: 5),
    Duration(seconds: 15),
    Duration(seconds: 30),
  ];

  /// Null while the pendant's mute is not known on the link that is up now.
  CaptureMuteReading? get _pendantMute {
    final evidence = _pendantMuteEvidence;
    return evidence != null && evidence.deviceId == _recordingDevice?.id && evidence.current ? evidence.reading : null;
  }

  /// The pendant cannot keep audio now: it said it is muted, or it has no mute and
  /// this phone is dropping what it sends. Old firmware stores audio only while no
  /// phone is connected, so its pause lasts exactly as long as the link.
  bool get _pendantHoldsPause => switch (_pendantMute) {
        CaptureMuteReading.muted => true,
        CaptureMuteReading.unsupported => isPaused && _bleBytesStream == null,
        _ => false,
      };

  /// Remembers a Pause or Resume made while the pendant cannot be asked.
  Future<void> _askPendantMute(bool muted) async {
    final deviceId = _pendantSuspension?.deviceId ?? _recordingDevice?.id ?? _preferences.btDevice.id;
    if (deviceId.isNotEmpty) await _pendantMuteRequests.ask(deviceId, muted);
    _publishPendantMute();
  }

  /// The person's own Pause or Resume on a live link. It ends any older request;
  /// a refusal reaches the caller, who says so.
  Future<void> _writeDeviceMute(bool muted) async {
    final device = _recordingDevice;
    if (device == null) return;
    _pendantMuteAttempts = 0;
    await _pendantMuteRequests.ask(device.id, null);
    try {
      await _sendPendantMute(device, muted, () => true);
    } catch (_) {
      // Either state is possible now. Read it again; do not write.
      _checkPendantMuteLater(device);
      rethrow;
    }
  }

  Future<DeviceMuteResolved> _resolveDeviceMute() async {
    final device = _recordingDevice;
    if (device == null) return DeviceMuteResolved(await applyReconnectMute(deviceMuted: null));
    final paused = await _settlePendantMute(device);
    final resolved = await applyReconnectMute(deviceMuted: paused);
    _publishPendantMute();
    return DeviceMuteResolved(resolved);
  }

  /// Reads the pendant, then delivers this person's waiting request if there is one.
  /// Null: the pendant gave no answer to follow, so the phone's own pause stays.
  Future<bool?> _settlePendantMute(BtDevice device) async {
    final requests = _pendantMuteRequests;
    final uid = _preferences.uid;
    final last = requests.last(device.id);
    var asked = requests.asked(device.id);
    // A pause from an app version that did not save requests may never have reached the pendant.
    if (!requests.isKnown(device.id) &&
        isPaused &&
        !silencePaused &&
        !_preferences.batchModeEnabled &&
        _preferences.getString(SharedPreferencesUtil.pendantMuteRequestsKey).isEmpty &&
        device.id == _preferences.btDevice.id) {
      asked = true;
      await requests.ask(device.id, true);
    }
    final reading = await _readPendantMute(device);
    if (uid != _preferences.uid || _recordingDevice?.id != device.id) return isPaused;
    final muted = switch (reading) {
      CaptureMuteReading.muted => true,
      CaptureMuteReading.recording => false,
      _ => null,
    };
    if (reading == CaptureMuteReading.unknown) {
      _checkPendantMuteLater(device);
      return asked;
    }
    // Muted, although this phone last saw it recording and sent no mute since: somebody
    // else paused it. Nothing says whether that or this Resume came later, so it stays paused.
    final pausedElsewhere = asked == false && muted == true && last == false;
    if (asked == null || asked == muted || pausedElsewhere) {
      _pendantMuteAttempts = 0;
      await requests.read(device.id, muted, settled: asked != null);
      return muted;
    }
    try {
      await _sendPendantMute(device, asked, () => requests.asked(device.id) == asked);
      _pendantMuteAttempts = 0;
      return asked;
    } catch (e) {
      Logger.debug('Pendant did not confirm mute $asked yet: $e');
      _checkPendantMuteLater(device);
      // Whatever was asked, a pendant that may still be paused is not shown as recording.
      return true;
    }
  }

  Future<void> _sendPendantMute(BtDevice device, bool muted, bool Function() requested) async {
    final uid = _preferences.uid;
    final links = _pendantLinksLost;
    bool stillWanted() =>
        !_captureControllerDisposed &&
        uid == _preferences.uid &&
        links == _pendantLinksLost &&
        _recordingDevice?.id == device.id &&
        requested();
    void requireWanted() {
      if (!stillWanted()) throw StateError('Capture mute request superseded');
    }

    final writer = _deviceMuteWriter;
    final connection = writer == null ? await _ensureDeviceConnection(device.id) : null;
    if (writer == null && connection == null) throw StateError('Capture connection unavailable');
    requireWanted();
    _pendantMuteEvidence = null;
    await _pendantMuteRequests.sending(device.id);
    if (connection is OmiDeviceConnection) {
      final link = connection.captureMuteLink;
      final reading = await connection.setCaptureMuted(muted, stillWanted: stillWanted);
      _pendantMuteEvidence = _PendantMuteEvidence(device.id, reading, connection, link);
    } else {
      await writer?.call(device.id, muted);
      await _readPendantMute(device);
    }
    // Compare before clearing: the answer belongs to the account and request that sent it.
    requireWanted();
    await _pendantMuteRequests.wrote(
        device.id, _pendantMuteEvidence?.reading == CaptureMuteReading.unsupported ? null : muted);
  }

  Future<CaptureMuteReading> _readPendantMute(BtDevice device) async {
    var reading = CaptureMuteReading.unknown;
    OmiDeviceConnection? omi;
    Object? link;
    try {
      if (_deviceMuteReader != null) {
        reading = switch (await _deviceMuteReader!(device.id)) {
          true => CaptureMuteReading.muted,
          false => CaptureMuteReading.recording,
          null => CaptureMuteReading.unsupported,
        };
      } else {
        final connection = await _ensureDeviceConnection(device.id);
        if (connection is OmiDeviceConnection) {
          omi = connection;
          link = connection.captureMuteLink;
          if (link != _pendantMuteAttemptsLink) _pendantMuteAttempts = 0;
          _pendantMuteAttemptsLink = link;
          reading = await connection.readCaptureMute();
        } else if (connection != null) {
          reading = CaptureMuteReading.unsupported;
        }
      }
    } catch (e) {
      Logger.debug('Failed to read device mute: $e');
    }
    if (_recordingDevice?.id == device.id) {
      _pendantMuteEvidence = _PendantMuteEvidence(device.id, reading, omi, link);
    }
    return reading;
  }

  /// Asks again on this link a few times. After that only a new link or the person's
  /// own tap asks; the app goes on saying that it waits for the device.
  void _checkPendantMuteLater(BtDevice device) {
    _pendantMuteRetry?.cancel();
    if (_pendantMuteAttempts >= _retryDelays.length) return;
    final links = _pendantLinksLost;
    _pendantMuteRetry = lifetime.once(_retryDelays[_pendantMuteAttempts++], () {
      if (links == _pendantLinksLost && _recordingDevice?.id == device.id) {
        unawaited(_checkPendantMute(device));
      }
    });
  }

  Future<void> _checkPendantMute(BtDevice device) async {
    final wasPaused = isPaused;
    await _dispatchLogged(const PendantMuteCheckRequested());
    // A refused Resume left nothing running. The pendant records after all, so take its audio.
    if (wasPaused && !isPaused && canRetryPendantControl(device.id)) await streamDeviceRecording(device: device);
  }

  /// Settles the mute with a pendant this phone already holds, and starts or stops
  /// its audio to match.
  Future<DeviceMuteResolved> _refreshPendantMute() async {
    final wasPaused = isPaused;
    final resolved = await _resolveDeviceMute();
    if (_capture.stagedReadModel.pendantOwns && resolved.paused != wasPaused) {
      await (resolved.paused ? _pauseDeviceTailBody() : _resumeDeviceTailBody());
    }
    return resolved;
  }

  /// Another source has the capture. Its policy stays as it is, but a Pause this person
  /// asked for still reaches the pendant, which would otherwise store audio meanwhile.
  Future<void> _deliverPauseBesideOwner() async {
    final device = _recordingDevice;
    if (device != null && _pendantMuteRequests.asked(device.id) == true) await _settlePendantMute(device);
  }

  /// The link is down or was replaced, so nothing is known about the pendant.
  void _forgetPendantMute() {
    _pendantMuteEvidence = null;
    _pendantMuteRetry?.cancel();
    _pendantMuteAttempts = 0;
    _pendantLinksLost++;
    if (isPaused) unawaited(BatteryWidgetService().updateMuteState(!pausePending));
  }

  void _publishPendantMute() {
    if (isPaused) unawaited(BatteryWidgetService().updateMuteState(!pausePending));
    _publishCaptureChange();
  }
}
