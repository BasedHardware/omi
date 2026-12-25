part of 'capture_controller.dart';

/// Pauses and Resumes that a pendant has not answered. They outlive the process and sign-out.
/// Each belongs to one account and one pendant, named by a digest; true is a Pause.
class _PendantMuteRequests {
  _PendantMuteRequests(this._preferences, this._sinceBoot);

  /// How long a tap on Resume is still what the person wants when the pendant comes back muted.
  static const freshFor = Duration(minutes: 10);

  final SharedPreferencesUtil _preferences;
  final Duration? Function() _sinceBoot;

  // Not saved: after a restart nothing tells how old a tap is, so it counts as old.
  final _resumeTaps = <(String uid, String deviceId), Duration>{};

  /// How this phone last left or found each pendant. Found muted after it was left recording,
  /// it was paused by another phone.
  final _leftMuted = <String, bool>{};

  /// The person's own tap. A Pause ends every Resume for this pendant, whoever tapped it.
  Future<void> tapped(String deviceId, bool muted) async {
    if (muted) {
      _forgetResumes(deviceId);
      return _save((all) => all.removeWhere((key, asked) => key.startsWith(_digest(deviceId)) && asked == false));
    }
    // Left recording, or with a Pause it never took: a mute it comes back with is not ours.
    final at = _sinceBoot(), ours = _leftMuted[deviceId] ?? asked(deviceId) != true;
    if (at != null && ours) _resumeTaps[(_preferences.uid, deviceId)] = at;
  }

  /// The pendant is, or after a Pause that may have reached it can be, [muted].
  void leftMuted(String deviceId, bool muted) {
    _leftMuted[deviceId] = muted;
    if (!muted) _forgetResumes(deviceId);
  }

  void _forgetResumes(String deviceId) => _resumeTaps.removeWhere((key, _) => key.$2 == deviceId);

  /// Whether this account tapped Resume a short time ago and nothing says that another phone
  /// has changed the pause since.
  bool resumeCounts(String deviceId) {
    final at = _resumeTaps[(_preferences.uid, deviceId)], now = _sinceBoot();
    return at != null && now != null && now - at <= freshFor;
  }

  String _digest(String name) => sha256.convert(utf8.encode('pendant-mute:$name')).toString();

  /// The pendant first, so that one account's Pause finds the Resumes of the others.
  String _key(String deviceId) => '${_digest(deviceId)}:${_digest('${_preferences.uid}:$deviceId')}';

  Map<String, dynamic>? _load() {
    final saved = _preferences.getString(SharedPreferencesUtil.pendantMuteRequestsKey);
    if (saved.isEmpty) return null;
    try {
      return jsonDecode(saved) as Map<String, dynamic>;
    } catch (_) {
      return {};
    }
  }

  /// False until this app version has talked to a pendant here.
  bool get inUse => _load() != null;

  /// What the account signed in now last asked for; null when nothing waits.
  bool? asked(String deviceId) => _load()?[_key(deviceId)] as bool?;

  Future<void> ask(String deviceId, bool? muted) =>
      _save((all) => muted == null ? all.remove(_key(deviceId)) : all[_key(deviceId)] = muted);

  Future<void> _save(void Function(Map<String, dynamic> all) change) async {
    final saved = _load(), all = {...?saved};
    change(all);
    if (saved != null && mapEquals(saved, all)) return;
    await _preferences.saveString(SharedPreferencesUtil.pendantMuteRequestsKey, jsonEncode(all));
  }
}

/// What one physical link said about the pendant's mute. It says nothing about any other link.
class _PendantMuteEvidence {
  const _PendantMuteEvidence(this.deviceId, this.reading, this.connection, this.link);
  final String deviceId;
  final CaptureMuteReading reading;
  final OmiDeviceConnection? connection;
  final Object? link;

  bool get current => connection == null || connection!.physicalLink == link;
}

/// Pause and Resume of the pendant itself. The pendant is asked first and its answer
/// decides. Until it answers the phone stays paused, also after a Resume: it must not
/// look like recording over a pendant that is muted.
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

  /// The Omi pendant that a Pause or Resume is for, also while it is away. Other devices
  /// are never asked.
  String? get _askedPendantId {
    final device = _recordingDevice, suspended = _pendantSuspension, paired = _preferences.btDevice;
    final (id, type) = device != null
        ? (device.id, device.type)
        : suspended?.deviceId != null
            ? (suspended!.deviceId!, suspended.deviceType)
            : (paired.id, paired.type);
    return id.isNotEmpty && (type == DeviceType.omi || type == DeviceType.openglass) ? id : null;
  }

  Future<void> _tappedPendantMute(String deviceId, bool muted) {
    _pendantResumeExpiry?.cancel();
    if (!muted) {
      _pendantResumeExpiry = lifetime.once(_PendantMuteRequests.freshFor + const Duration(seconds: 1), () {
        final device = _recordingDevice;
        if (device != null && _pendantMuteRequests.asked(device.id) == false) unawaited(_checkPendantMute(device));
      });
    }
    return _pendantMuteRequests.tapped(deviceId, muted);
  }

  /// Remembers a Pause or Resume made while the pendant cannot be asked.
  Future<void> _askPendantMute(bool muted) async {
    if (_askedPendantId case final id?) {
      await _tappedPendantMute(id, muted);
      await _pendantMuteRequests.ask(id, muted);
    }
    _publishPendantMute();
  }

  /// The person's own Pause or Resume on a live link. It ends any older request;
  /// a refusal reaches the caller, who says so.
  Future<void> _writeDeviceMute(bool muted) async {
    final device = _recordingDevice;
    if (device == null) return;
    _pendantMuteAttempts = 0;
    await _tappedPendantMute(device.id, muted);
    // A refused Pause leaves the capture running, so it does not wait. A Resume does.
    await _pendantMuteRequests.ask(device.id, muted ? null : false);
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
  /// Null: the pendant gave no answer to follow, so the phone's own state stays.
  Future<bool?> _settlePendantMute(BtDevice device) async {
    final requests = _pendantMuteRequests, uid = _preferences.uid;
    // A pause from an app version that did not save requests may never have reached the pendant.
    if (!requests.inUse &&
        isPaused &&
        !silencePaused &&
        !_preferences.batchModeEnabled &&
        device.id == _preferences.btDevice.id) {
      await requests.ask(device.id, true);
    }
    final asked = requests.asked(device.id);
    final reading = await _readPendantMute(device);
    if (uid != _preferences.uid || _recordingDevice?.id != device.id || requests.asked(device.id) != asked) {
      return isPaused;
    }
    if (reading == CaptureMuteReading.unknown) {
      _checkPendantMuteLater(device);
      return asked == true ? true : null;
    }
    final muted = switch (reading) {
      CaptureMuteReading.muted => true,
      CaptureMuteReading.recording => false,
      _ => null,
    };
    // A pendant found muted may have been paused by another phone since the Resume, and nothing
    // on it tells. A fresh Resume is sent; an old one is asked again.
    final send = asked != null && asked != muted && (asked || muted == null || requests.resumeCounts(device.id));
    if (!send) {
      _pendantMuteAttempts = 0;
      await requests.ask(device.id, null);
      return muted;
    }
    try {
      await _sendPendantMute(device, asked, () => requests.asked(device.id) == asked);
      _pendantMuteAttempts = 0;
      return asked;
    } catch (e) {
      Logger.debug('Pendant did not confirm mute $asked yet: $e');
      if (!asked && _pendantMuteAttempts >= _retryDelays.length) {
        await _endResumeIfMuted(device);
        return _pendantMute != CaptureMuteReading.recording;
      }
      _checkPendantMuteLater(device);
      // Whatever was asked, a pendant that may still be paused is not shown as recording.
      return true;
    }
  }

  /// Drops a Resume that is not sent any more: a pendant that is still muted is Paused until the next tap.
  Future<void> _endResumeIfMuted(BtDevice device) async {
    final uid = _preferences.uid;
    await _readPendantMute(device);
    if (uid != _preferences.uid || _pendantMute != CaptureMuteReading.muted) return;
    if (_pendantMuteRequests.asked(device.id) == false) await _pendantMuteRequests.ask(device.id, null);
    _publishPendantMute();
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
    if (muted) _pendantMuteRequests.leftMuted(device.id, true);
    if (connection is OmiDeviceConnection) {
      final link = connection.physicalLink;
      final reading = await connection.setCaptureMuted(muted,
          stillWanted: stillWanted, onTaken: () => _pendantMuteRequests.leftMuted(device.id, muted));
      _pendantMuteEvidence = _PendantMuteEvidence(device.id, reading, connection, link);
    } else {
      await writer?.call(device.id, muted);
      await _readPendantMute(device);
    }
    // Compare before clearing: the answer belongs to the account and request that sent it.
    requireWanted();
    await _pendantMuteRequests.ask(device.id, null);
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
          link = connection.physicalLink;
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
    if (reading == CaptureMuteReading.muted || reading == CaptureMuteReading.recording) {
      _pendantMuteRequests.leftMuted(device.id, reading == CaptureMuteReading.muted);
    }
    return reading;
  }

  /// Asks again on this link a few times. After that only a new link or the person's
  /// own tap asks. A Resume refused to the end is dropped; a silent pendant is still waited for.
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
  /// asked for still reaches the pendant, which would otherwise store audio meanwhile. A Resume
  /// waits for the other source to end, but not longer than it counts.
  Future<void> _deliverPauseBesideOwner() async {
    final device = _recordingDevice;
    if (device == null) return;
    final asked = _pendantMuteRequests.asked(device.id);
    if (asked == true) await _settlePendantMute(device);
    if (asked == false && !_pendantMuteRequests.resumeCounts(device.id)) await _endResumeIfMuted(device);
  }

  /// The link is down or was replaced, so nothing is known about the pendant.
  void _forgetPendantMute() {
    _pendantMuteEvidence = null;
    _pendantMuteRetry?.cancel();
    _pendantMuteAttempts = 0;
    _pendantLinksLost++;
    if (isPaused) unawaited(_showMuteOnWidget());
  }

  void _publishPendantMute() {
    if (isPaused) unawaited(_showMuteOnWidget());
    _publishCaptureChange();
  }

  /// The widget knows only muted or not: not before a Pause is answered, still after a Resume.
  Future<void> _showMuteOnWidget() => BatteryWidgetService().updateMuteState(!pausePending || resumePending);
}
