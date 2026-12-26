import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/bee_key_store.dart';
import 'package:omi/services/devices/connectors/bee_cloud_api.dart';
import 'package:omi/services/devices/connectors/bee_protocol.dart';
import 'package:omi/services/devices/connectors/custom_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/native_ble_transport.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';

const int beeCmdGetFirmwareVersion = 0xC005;

const int _adtsHeaderLength = 7;

/// A valid ADTS frame is at most 8191 bytes, so a backlog this large means the
/// stream lost sync; drop it rather than grow without bound.
const int _maxAudioBufferBytes = 64 * 1024;

/// Result of the last encrypted-audio setup for a bracelet. The key page turns
/// each value into a localized message.
enum BeeEncryptionStatus {
  /// Decrypted audio holds whole AAC frames: the key is this bracelet's.
  ready,

  /// Key and session nonce are in place, but no decrypted audio has been checked
  /// yet. A key is only called working once its audio decodes.
  awaitingAudio,

  /// Key and nonce are set, but the bracelet reports Opus, which isn't decoded.
  opusNotSupported,

  /// The bracelet didn't answer the secure ID request.
  noSecureIds,

  /// The bracelet already holds a key and no key is stored for it here.
  sealedNoKey,

  /// The bracelet has no key yet and the stored key isn't a full token.
  needsFullToken,

  /// The stored token was issued for a different bracelet.
  wrongDevice,

  /// The bracelet didn't answer the key install.
  installNoReply,

  /// The bracelet refused the key token.
  installRejected,

  /// The bracelet didn't send a session nonce.
  noSessionNonce,

  /// [BeeDeviceConnection.keyCheckBytes] of decrypted audio held no whole AAC
  /// frame: the key isn't this bracelet's.
  keyDoesNotDecrypt,

  /// The setup failed for another reason.
  setupFailed,

  /// A key was just fetched or saved; it is used on the next connection.
  keySaved,

  /// Connected and the encrypted handshake is running; no key, nonce or decoded
  /// audio is confirmed yet, so capture is warming up and must not read as
  /// listening. Set before the secure-id round trips so no surface goes live
  /// during the handshake window.
  connecting,

  /// [BeeDeviceConnection.audioWait] passed in [awaitingAudio] with nothing
  /// readable. The first readable frame still ends it.
  noAudio,
}

class BeeDeviceConnection extends CustomDeviceConnection {
  final _audioBuffer = <int>[];
  String? _cachedFirmwareVersion;

  /// Result of the last encrypted-audio setup per bracelet (keyed by the Omi
  /// device id), for the key page.
  static final ValueNotifier<Map<String, BeeEncryptionStatus>> encryptionStatus =
      ValueNotifier<Map<String, BeeEncryptionStatus>>(const {});

  /// The bracelet is actually delivering decodable audio, so capture can show
  /// as live. A null status is firmware older than 0.6.1 on the plain-AAC path,
  /// which needs no key. Every other status means no decoded audio yet, so
  /// capture must not read as listening.
  static bool beeCaptureVerified(BeeEncryptionStatus? status) => status == null || status == BeeEncryptionStatus.ready;

  /// Capture is stuck on the key and only the user can move it (open the Bee
  /// audio key page, fetch or re-fetch the token). [BeeEncryptionStatus.ready]
  /// is live; [awaitingAudio] and [keySaved] are a short wait for the first
  /// decrypted audio, not a user action; a null status is the plain-AAC path.
  /// Everything else (no key, wrong key, key won't decrypt, install refused,
  /// Opus) needs the user.
  static bool beeCaptureActionRequired(BeeEncryptionStatus? status) =>
      status != null &&
      status != BeeEncryptionStatus.ready &&
      status != BeeEncryptionStatus.awaitingAudio &&
      status != BeeEncryptionStatus.keySaved &&
      status != BeeEncryptionStatus.connecting;

  /// Each bracelet's secure-id device id (hex) from its last handshake, keyed by
  /// the Omi device id. Needed as the `deviceId` in Bee's /ble/secure-key request
  /// and to check that a stored token belongs to the bracelet.
  static final ValueNotifier<Map<String, String>> secureDeviceIds = ValueNotifier<Map<String, String>>(const {});

  /// How long the handshake waits for each control reply. The same limit as the
  /// firmware version query, so a slow link while the phone is busy doesn't
  /// fail the handshake.
  static const Duration handshakeReplyTimeout = Duration(seconds: 5);
  static const Duration secureIdsRetryInterval = Duration(seconds: 3);
  static const int secureIdsAttempts = 4;

  /// Limit for the whole encrypted-audio handshake. Its steps' own reply limits
  /// could add up to about half a minute before audio is subscribed; past this,
  /// setup is called failed and audio is subscribed anyway.
  static const Duration setupDeadline = Duration(seconds: 15);

  /// How long [BeeEncryptionStatus.awaitingAudio] may last before it is called
  /// [BeeEncryptionStatus.noAudio]. A quiet room doesn't count: it still sends
  /// audio frames, and the first one ends the wait.
  static const Duration audioWait = Duration(minutes: 2);
  Timer? _audioWaitTimer;

  // Encrypted firmware (0.6.1 and later).
  bool _encrypted = false;
  BeeAudioDecryptor? _decryptor;
  List<int>? _nonce;
  final _adts = BeeAdtsAssembler();
  bool _dropLogged = false;

  /// A whole AAC frame has come out of this session's decrypted audio.
  bool _keyVerified = false;

  /// Decrypted bytes seen in this session before any whole frame.
  int _unverifiedBytes = 0;

  /// How much decrypted audio may pass without one whole ADTS frame before the
  /// key is called wrong. A frame is at most [BeeAdtsAssembler.maxFrameLength]
  /// bytes, so even a session that starts mid-frame holds a whole frame and the
  /// next header within twice that. A packet can start mid-frame, so the first
  /// packet alone can't tell a wrong key from a right one.
  static const int keyCheckBytes = 2 * BeeAdtsAssembler.maxFrameLength + 2;

  /// The handshake has run at least once on this connection object, so a link
  /// that comes back without a new [connect] needs it run again.
  bool _setupStarted = false;

  /// Counts handshake runs. A run that hit [setupDeadline], or that a newer run
  /// replaced, sees a different value and stops at its next step without
  /// touching the status or the session.
  int _setupRun = 0;

  /// [connect] is running. It runs the handshake itself once the link is up, so
  /// a link that comes up during it must not start a second one.
  bool _inConnect = false;

  /// Started when [connect] starts, so each setup step is logged with the
  /// milliseconds since then.
  final Stopwatch _sinceConnect = Stopwatch();

  /// The first audio packet of this link has been logged.
  bool _firstAudioLogged = false;

  BeeDeviceConnection(super.device, super.transport);

  /// One step of connection setup, written to the debug log file when the
  /// user has turned file logging on. Holds only the step, timing and
  /// command/status codes: no device ids, keys, nonces, tokens or audio.
  /// A small in-memory ring of the most recent encrypted-audio trace events, so
  /// one diagnostics export carries the whole timeline: discovery and control
  /// subscriptions are in the native ble_log; this adds the key handshake, the
  /// live key install and the first decoded audio frame, each with its
  /// milliseconds-since-connect. Redacted by construction: steps carry only
  /// names, counts and flags, never keys, tokens, device serials or audio.
  static final List<Map<String, Object?>> _setupTrace = <Map<String, Object?>>[];
  static const int _setupTraceMax = 500;

  /// An unmodifiable copy of the recent encrypted-audio trace, for the export.
  static List<Map<String, Object?>> get recentSetupTrace => List<Map<String, Object?>>.unmodifiable(_setupTrace);

  void _trace(String step, [Map<String, Object?> fields = const {}]) {
    final ms = _sinceConnect.isRunning ? _sinceConnect.elapsedMilliseconds : null;
    Logger.debug('[Bee] $step${fields.isEmpty ? '' : ' $fields'}${ms == null ? '' : ' at ${ms}ms'}');
    final event = <String, Object?>{
      't': DateTime.now().toUtc().toIso8601String(),
      'step': step,
      if (ms != null) 'ms': ms,
      ...fields
    };
    _setupTrace.add(event);
    if (_setupTrace.length > _setupTraceMax) {
      _setupTrace.removeRange(0, _setupTrace.length - _setupTraceMax);
    }
    unawaited(DebugLogManager.logEvent('bee_setup', {'step': step, if (ms != null) 'ms': ms, ...fields})
        .catchError((Object _) {}));
  }

  static String _hex(int code) => '0x${code.toRadixString(16).toUpperCase()}';

  /// Audio is subscribed only after the key and session nonce are in place,
  /// the same order Bee's own app uses.
  @override
  bool get subscribeAudioOnConnect => false;

  bool get isEncryptedStream => _encrypted;

  @override
  String get serviceUuid => beeServiceUuid;

  @override
  String get controlCharacteristicUuid => "05e1f93c-d8d0-5ed8-dd88-379e4c1a3e3e";

  @override
  String get audioCharacteristicUuid => beeAudioCharacteristicUuid;

  @override
  int get unmuteCommandCode => 0xC006;

  @override
  int get muteCommandCode => 0xC006;

  @override
  int get batteryCommandCode => 0xC00F;

  @override
  List<int> get unmuteCommandData => [0x01];

  @override
  List<int> get muteCommandData => [0x00];

  @override
  BleAudioCodec get audioCodec => BleAudioCodec.aac;

  // Bee LED brightness. Confirmed against the original Myna firmware client:
  // SetBrightness 0xC016 with payload [0x01, 0-255], GetBrightness 0xC017 with
  // [0x01] replying a 0-255 byte. The settings slider is 0-100%, so map both ways.
  static const int _cmdSetBrightness = 0xC016;
  static const int _cmdGetBrightness = 0xC017;

  int? _lastLedPercent;

  @override
  Future<int> performGetFeatures() async => OmiFeatures.ledDimming;

  @override
  Future<void> performSetLedDimRatio(int ratio) async {
    final percent = ratio.clamp(0, 100);
    final byte = (percent * 255 / 100).round().clamp(0, 255);
    final epoch = connectionEpoch;
    if (!_stillConnected(epoch)) return;
    try {
      if (transport is NativeBleTransport) {
        await _awaitControlNotifying();
        if (!_stillConnected(epoch)) return;
      }
      await transport.writeCharacteristic(
          serviceUuid, controlCharacteristicUuid, encodeCommand(_cmdSetBrightness, [0x01, byte]));
      _lastLedPercent = percent;
      _trace('led_set', {'percent': percent});
    } catch (e) {
      _trace('led_set_failed', {'error': e.runtimeType.toString()});
    }
  }

  @override
  Future<int?> performGetLedDimRatio() async {
    final epoch = connectionEpoch;
    if (!_stillConnected(epoch)) return _lastLedPercent;
    final reply = await _request(_cmdGetBrightness, const [0x01], epoch: epoch);
    if (reply != null && reply.answers == _cmdGetBrightness && reply.payload.isNotEmpty) {
      final byte = reply.payload.first & 0xFF;
      _lastLedPercent = (byte * 100 / 255).round().clamp(0, 100);
    }
    return _lastLedPercent;
  }

  @override
  Map<String, dynamic> parseResponse(List<int> data) {
    if (data.length < 2) return {'type': 'unknown', 'data': data};

    final responseCode = data[0] | (data[1] << 8);
    final payload = data.length > 2 ? data.sublist(2) : <int>[];

    if (responseCode == 0x8000 && payload.length >= 2) {
      final echoedCmd = payload[0] | (payload[1] << 8);
      final actualPayload = payload.length > 2 ? payload.sublist(2) : <int>[];
      return {'type': 'response', 'code': echoedCmd, 'payload': actualPayload};
    }

    if (payload.isEmpty) {
      return {'type': 'echo', 'code': responseCode, 'payload': payload};
    }

    return {'type': 'response', 'code': responseCode, 'payload': payload};
  }

  /// Returns the next complete ADTS frame; any further frames stay buffered.
  /// The audio listener uses [processAudioPackets], which drains them all.
  @override
  List<int>? processAudioPacket(List<int> data) {
    if (!_appendAudioPayload(data)) return null;
    return _nextAdtsFrame();
  }

  // The base audio listener calls this for every notification. The plain path
  // is David's drain-all over his base firmware; the encrypted path decrypts
  // first, then splits ADTS frames, so a Bee is only ever "listening" once a
  // packet has actually decrypted.
  @override
  List<List<int>> processAudioPackets(List<int> data) {
    if (!_firstAudioLogged) {
      _firstAudioLogged = true;
      _trace('first_audio_packet', {'bytes': data.length, 'encrypted': _encrypted});
    }
    if (_encrypted) {
      final decryptor = _decryptor;
      final nonce = _nonce;
      if (decryptor == null || nonce == null) {
        _dropOnce('no key or session nonce');
        return const [];
      }
      List<int>? plaintext;
      try {
        plaintext = decryptor.decryptPacket(data, nonce);
      } catch (e) {
        _dropOnce('decrypt failed: $e');
        return const [];
      }
      if (plaintext == null || plaintext.isEmpty) {
        _dropOnce('packet too short (${data.length} bytes)');
        return const [];
      }
      final frames = _adts.append(plaintext);
      if (!_keyVerified) {
        _checkKey(plaintext.length);
      } else if (frames.isNotEmpty && encryptionStatus.value[device.id] != BeeEncryptionStatus.ready) {
        // A newly saved key says keySaved while this session still decodes.
        _status(BeeEncryptionStatus.ready);
      }
      return frames;
    }
    final List<List<int>> frames;
    if (beeFirmwareUsesEncryption(_cachedFirmwareVersion) == null) {
      // These bytes may be encrypted, and noise can look like one frame: each
      // frame needs the next one's header, as on the encrypted path.
      frames = data.length < 2 ? const [] : _adts.append(data.sublist(2));
    } else {
      if (!_appendAudioPayload(data)) return const [];
      frames = [];
      for (var frame = _nextAdtsFrame(); frame != null; frame = _nextAdtsFrame()) {
        frames.add(frame);
      }
    }
    // Sound that decodes is readable, whatever the setup said.
    if (frames.isNotEmpty) _clearStatus(device.id);
    return frames;
  }

  bool _appendAudioPayload(List<int> data) {
    if (data.length < 2) return false;
    _audioBuffer.addAll(data.sublist(2));
    if (_audioBuffer.length > _maxAudioBufferBytes) {
      _audioBuffer.removeRange(0, _audioBuffer.length - _maxAudioBufferBytes);
    }
    return true;
  }

  /// Mirrors macOS `BeeDeviceConnection.nextADTSFrame`: skip bytes until an
  /// ADTS sync word whose frame length covers at least its own header.
  List<int>? _nextAdtsFrame() {
    while (_audioBuffer.length >= _adtsHeaderLength) {
      if (_audioBuffer[0] != 0xFF || (_audioBuffer[1] & 0xF0) != 0xF0) {
        _audioBuffer.removeAt(0);
        continue;
      }

      final frameLength = ((_audioBuffer[3] & 0x03) << 11) | (_audioBuffer[4] << 3) | ((_audioBuffer[5] & 0xE0) >> 5);
      if (frameLength < _adtsHeaderLength) {
        _audioBuffer.removeAt(0);
        continue;
      }
      if (_audioBuffer.length < frameLength) return null;

      final frame = _audioBuffer.sublist(0, frameLength);
      _audioBuffer.removeRange(0, frameLength);
      return frame;
    }
    return null;
  }

  static const List<List<int>> _dischargeStates = [
    [4200, 100],
    [4100, 85],
    [4000, 65],
    [3900, 50],
    [3800, 35],
    [3700, 15],
    [3600, 5],
    [3500, 1],
    [3400, 0],
  ];

  static const List<List<int>> _chargingStates = [
    [4250, 100],
    [4180, 85],
    [4080, 65],
    [3980, 50],
    [3880, 35],
    [3780, 15],
    [3680, 5],
    [3580, 1],
    [3480, 0],
  ];

  /// Interpolates battery percentage from millivolts using the Bee LiPo calibration curve.
  static int millivoltsToPercentage(int millivolts, bool isCharging) {
    final states = isCharging ? _chargingStates : _dischargeStates;
    if (millivolts >= states.first[0]) {
      return states.first[1];
    }
    if (millivolts <= states.last[0]) {
      return states.last[1];
    }

    for (int i = 0; i < states.length - 1; i++) {
      final high = states[i];
      final low = states[i + 1];
      if (millivolts <= high[0] && millivolts >= low[0]) {
        final vRange = high[0] - low[0];
        if (vRange == 0) return high[1];
        final pRange = high[1] - low[1];
        final vDiff = high[0] - millivolts;
        final pct = high[1] - ((vDiff * pRange) / vRange).round();
        return pct.clamp(0, 100);
      }
    }
    return 0;
  }

  @override
  Map<String, dynamic>? parseBatteryResponse(List<int> payload) {
    if (payload.length < 2) return null;

    if (payload.length == 2) {
      // Legacy 2-byte format: [percentage, charging]
      return {
        'level': payload[0].clamp(0, 100),
        'is_charging': payload[1] != 0,
      };
    }

    // 3-byte voltage format: [mv_low, mv_high, charging_state]
    final millivolts = payload[0] | (payload[1] << 8);

    // Reject implausible voltage readings (< 3.0V or > 4.5V)
    if (millivolts < 3000 || millivolts > 4500) {
      return null;
    }

    final isCharging = payload[2] != 0;
    final level = millivoltsToPercentage(millivolts, isCharging);

    return {
      'level': level,
      'is_charging': isCharging,
    };
  }

  /// Judges the key by whole frames, not by how one packet starts.
  void _checkKey(int decryptedBytes) {
    if (_adts.framesFound > 0) {
      _keyVerified = true;
      _trace('key_ok', {'frames': _adts.framesFound});
      // Only now is the key known to work. This also takes back a slow start
      // that was called a wrong key.
      _status(BeeEncryptionStatus.ready);
      return;
    }
    final before = _unverifiedBytes;
    _unverifiedBytes += decryptedBytes;
    if (before < keyCheckBytes && _unverifiedBytes >= keyCheckBytes) {
      _trace('key_no_frames', {'decrypted_bytes': _unverifiedBytes});
      _status(BeeEncryptionStatus.keyDoesNotDecrypt);
    }
  }

  void _dropOnce(String why) {
    if (_dropLogged) return;
    _dropLogged = true;
    _trace('audio_dropped', {'why': why});
  }

  void _status(BeeEncryptionStatus status) {
    _trace('status', {'status': status.name});
    _audioWaitTimer?.cancel();
    if (status == BeeEncryptionStatus.awaitingAudio) {
      _audioWaitTimer = Timer(audioWait, () {
        if (encryptionStatus.value[device.id] == BeeEncryptionStatus.awaitingAudio) {
          _status(BeeEncryptionStatus.noAudio);
        }
      });
    }
    _report(device.id, status);
  }

  static void _report(String deviceId, BeeEncryptionStatus status) {
    Logger.debug('[Bee] encryption status: ${status.name}');
    encryptionStatus.value = {...encryptionStatus.value, deviceId: status};
  }

  static void _clearStatus(String deviceId) {
    if (!encryptionStatus.value.containsKey(deviceId)) return;
    encryptionStatus.value = Map.of(encryptionStatus.value)..remove(deviceId);
  }

  /// Whether this connection is still the live link it was when [epoch] was read.
  bool _stillConnected(int epoch) => status == DeviceConnectionState.connected && connectionEpoch == epoch;

  /// Forgets the session's key and nonce, so packets are dropped instead of
  /// decrypting to noise until a handshake sets a new session up.
  void _resetSession() {
    _decryptor = null;
    _nonce = null;
    _adts.reset();
    _dropLogged = false;
    _keyVerified = false;
    _unverifiedBytes = 0;
    _firstAudioLogged = false;
  }

  /// Drops everything kept for [deviceId]: its stored key, and the status and
  /// secure id kept in memory. Called when the bracelet is forgotten, so the key
  /// doesn't outlive the pairing and a new pairing starts clean.
  static Future<void> forget(String deviceId) async {
    _clearStatus(deviceId);
    if (secureDeviceIds.value.containsKey(deviceId)) {
      secureDeviceIds.value = Map.of(secureDeviceIds.value)..remove(deviceId);
    }
    // Clears unconditionally: forgetDevice only calls this for a Bee (or an
    // unknown device), so a paired Bee forgotten before it has connected this
    // launch still has its key removed.
    try {
      await BeeKeyStore.clear(deviceId);
    } catch (e) {
      Logger.debug('[Bee] could not clear the stored key: $e');
    }
  }

  /// The link came back without a new [connect] (a native auto-reconnect keeps
  /// the audio subscription). The session nonce belonged to the old link, so
  /// run the handshake again for the new one. On the first connection [connect]
  /// runs it itself.
  @override
  void onPhysicalConnectionEstablished() {
    super.onPhysicalConnectionEstablished();
    if (!_setupStarted) return;
    _trace('link_up', {'in_connect': _inConnect});
    _resetSession();
    // A reconnect through connect() (a saved device's forced reconnect) brings
    // the link up inside it; connect() runs the handshake, so don't run two at
    // once on the same control channel.
    if (_inConnect) return;
    // Not inside the transport's state callback: the handshake writes to the link.
    // Re-query the firmware version first: a firmware change between link-ups can
    // flip the encrypted/plain path, and the cached version is otherwise read only
    // on the first connect(). Read the epoch after the query, as connect() does.
    unawaited(Future<void>.microtask(() async {
      await _queryFirmwareVersion();
      await _finishSetup(connectionEpoch);
    }));
  }

  @override
  void onPhysicalConnectionLost() {
    super.onPhysicalConnectionLost();
    _trace('link_lost');
    _audioWaitTimer?.cancel();
    _resetSession();
  }

  /// Test hook: install a key and nonce as if the handshake had finished.
  @visibleForTesting
  void debugSetEncryptedSession(List<int> key, List<int> nonce) {
    _resetSession();
    _encrypted = true;
    _decryptor = BeeAudioDecryptor(key);
    _nonce = List<int>.unmodifiable(nonce);
  }

  @override
  Future<void> connect({Function(String deviceId, DeviceConnectionState state)? onConnectionStateChanged}) async {
    _inConnect = true;
    _sinceConnect
      ..reset()
      ..start();
    _trace('connect_start');
    try {
      await BeeKeyStore.warmUp(device.id);
      // A saved-pendant reconnect reuses this object; a partial frame from the
      // previous link would desync the new stream.
      _audioBuffer.clear();
      await super.connect(onConnectionStateChanged: onConnectionStateChanged);
      _trace('services_discovered');
      await _queryFirmwareVersion();
      _trace('firmware', {'version': _cachedFirmwareVersion ?? 'no reply'});
      if (_cachedFirmwareVersion != null) {
        device = device.copyWith(firmwareRevision: _cachedFirmwareVersion);
      }
    } finally {
      _inConnect = false;
    }
    // Read the epoch after the firmware query, so a link that dropped and came
    // back during the query still gets its handshake.
    await _finishSetup(connectionEpoch);
  }

  /// Runs the encrypted-audio handshake, then subscribes to audio. Returns
  /// whether audio was subscribed.
  Future<bool> _finishSetup(int epoch) async {
    _setupStarted = true;
    final run = ++_setupRun;
    try {
      await _setUpEncryptionIfNeeded(epoch, run).timeout(setupDeadline);
    } on TimeoutException {
      if (run == _setupRun) {
        // The handshake still running stops at its next step.
        _setupRun++;
        _trace('setup_timed_out', {'limit_ms': setupDeadline.inMilliseconds});
        _status(BeeEncryptionStatus.setupFailed);
      }
    } catch (e) {
      // Only the live run may set the status, as the timeout branch above does:
      // a superseded run that throws must not overwrite the current run's state.
      if (run == _setupRun) {
        _trace('setup_failed', {'error': e.runtimeType.toString()});
        _status(BeeEncryptionStatus.setupFailed);
      }
    }
    // Always subscribe once setup has finished or failed (pendant audio
    // retention), but never on a link that dropped while the handshake ran.
    if (_stillConnected(epoch)) {
      startAudioSubscription();
      _trace('audio_subscribed');
      return true;
    }
    _trace('link_dropped_during_setup');
    return false;
  }

  /// Test hook: run the handshake and audio subscription on a link that is
  /// already up, as [connect] does after the firmware query. Returns whether
  /// audio was subscribed.
  @visibleForTesting
  Future<bool> debugFinishSetup(String firmwareVersion) {
    _cachedFirmwareVersion = firmwareVersion;
    return _finishSetup(connectionEpoch);
  }

  /// Rerun the handshake on the current link without dropping its audio subscription.
  /// During connect or while offline the normal handshake will install the saved key.
  /// The connection epoch guards against a link drop during the rerun.
  Future<void> installKeyOnLiveLink() async {
    if (_inConnect || status != DeviceConnectionState.connected) {
      // Log why it did nothing, so a diagnostics export shows whether the live
      // install ran at all.
      _trace('live_install_skipped', {'in_connect': _inConnect, 'link': status.name});
      return;
    }
    final epoch = connectionEpoch;
    _trace('live_install_begin', {'epoch': epoch});
    _resetSession();
    final subscribed = await _finishSetup(epoch);
    _trace('live_install_done', {'audio_subscribed': subscribed, 'status': _beeStatusName});
  }

  String get _beeStatusName => (encryptionStatus.value[device.id])?.name ?? 'none';

  /// The encrypted-audio handshake: GetSecureIds, then either reuse the
  /// key a sealed bracelet already has, or install the Bee-signed token on an
  /// unsealed one (0xC018), then GetSessionNonce. Firmware older than 0.6.1
  /// skips all of this and keeps the plain AAC path.
  Future<void> _setUpEncryptionIfNeeded(int epoch, int run) async {
    final id = device.id;
    final usesEncryption = beeFirmwareUsesEncryption(_cachedFirmwareVersion);
    if (usesEncryption == false) {
      // A downgraded bracelet (was encrypted, now plain) must not keep the old
      // encrypted flag, or its plain audio would be dropped waiting for a
      // decryptor that the plain path never sets up.
      _encrypted = false;
      _clearStatus(id);
      return;
    }
    if (!_setupLive(epoch, run)) return;

    // Encrypted firmware (or not yet known): until a frame actually decrypts,
    // capture is warming up and must never read as listening. Set this before
    // the secure-id round trips (up to ~12 s), the window that showed
    // "Listening" at zero audio.
    _status(BeeEncryptionStatus.connecting);

    // Ask again every 3 s, up to four asks in all, if the secure IDs don't come back (a bracelet
    // that just woke can miss the first request).
    BeeControlMessage? idsReply;
    for (var attempt = 0; attempt < secureIdsAttempts && idsReply == null; attempt++) {
      if (!_setupLive(epoch, run)) return;
      idsReply = await _request(beeCmdGetSecureIds, const [], epoch: epoch, timeout: secureIdsRetryInterval);
    }
    if (!_setupLive(epoch, run)) return;
    final ids =
        (idsReply != null && idsReply.answers == beeCmdGetSecureIds) ? BeeSecureIds.parse(idsReply.payload) : null;
    if (ids == null) {
      if (usesEncryption == true) {
        _encrypted = true;
        _setupStatus(run, BeeEncryptionStatus.noSecureIds);
        return;
      }
      // Unknown firmware may still send plain AAC. Wait for a complete frame.
      _encrypted = false;
      _setupStatus(run, BeeEncryptionStatus.awaitingAudio);
      return;
    }
    _encrypted = true;
    secureDeviceIds.value = {...secureDeviceIds.value, id: ids.deviceIdHex};
    _trace('secure_ids', {'sealed': ids.isSealed});

    final material = await BeeKeyStore.load(id);
    if (material != null && material.isForAnotherBracelet(ids.deviceIdHex)) {
      // A token only works on the bracelet it was issued for. Don't install it
      // or decrypt with it. A bare key names no bracelet, so it is tried, and
      // the first decrypted audio decides whether it is this one's.
      _setupStatus(run, BeeEncryptionStatus.wrongDevice);
      return;
    }
    if (ids.isSealed) {
      if (material == null) {
        _setupStatus(run, BeeEncryptionStatus.sealedNoKey);
        return;
      }
    } else {
      // The firmware only takes Bee's full signed token on 0xC018. A bare 16-byte
      // key can decrypt a bracelet already sealed with it, but can't be installed.
      if (material == null || !material.isInstallable) {
        _setupStatus(run, BeeEncryptionStatus.needsFullToken);
        return;
      }
      if (!_setupLive(epoch, run)) return;
      final reply = await _request(beeCmdSetEncryptionKey, material.bytes, epoch: epoch);
      if (reply == null) {
        _setupStatus(run, BeeEncryptionStatus.installNoReply);
        return;
      }
      if (reply.isKeyAlreadySet) {
        // Carry on: if it was a different key, the decrypted audio holds no AAC
        // frames, so the status goes to keyDoesNotDecrypt, never to ready.
        _trace('key_already_set');
      } else if (reply.answers != beeCmdSetEncryptionKey) {
        _trace('key_install_refused', {'status': _hex(reply.status)});
        _setupStatus(run, BeeEncryptionStatus.installRejected);
        return;
      }
    }

    if (!_setupLive(epoch, run)) return;
    final nonceReply = await _request(beeCmdGetSessionNonce, const [], epoch: epoch);
    final nonce = (nonceReply != null && nonceReply.answers == beeCmdGetSessionNonce)
        ? beeParseSessionNonce(nonceReply.payload)
        : null;
    if (nonce == null) {
      _setupStatus(run, BeeEncryptionStatus.noSessionNonce);
      return;
    }

    if (!_setupLive(epoch, run)) return;
    final stateReply = await _request(beeCmdGetDeviceState, const [], epoch: epoch);
    final codec = (stateReply != null && stateReply.answers == beeCmdGetDeviceState)
        ? beeParseDeviceStateCodec(stateReply.payload)
        : null;

    if (!_setupLive(epoch, run)) return;
    _resetSession();
    _decryptor = BeeAudioDecryptor(material.ctrKey);
    _nonce = nonce;
    // Not ready yet: ready waits for the first decrypted audio to hold whole
    // AAC frames (see _checkKey).
    _setupStatus(
        run, codec == BeeCodec.opus ? BeeEncryptionStatus.opusNotSupported : BeeEncryptionStatus.awaitingAudio);
  }

  /// Whether handshake [run] on link [epoch] may go on: the link is the same one
  /// and no deadline or newer run has replaced it.
  bool _setupLive(int epoch, int run) => run == _setupRun && _stillConnected(epoch);

  /// Reports [status] only for the current handshake run.
  void _setupStatus(int run, BeeEncryptionStatus status) {
    if (run == _setupRun) _status(status);
  }

  /// The bracelet answers on the control characteristic, so the first command after a connect is
  /// written only once native has confirmed notifications there; written earlier, its reply can be
  /// lost before the descriptor write lands.
  Future<void> _awaitControlNotifying() async {
    final link = transport;
    if (link is NativeBleTransport) {
      if (!await link.ensureNotifying(serviceUuid, controlCharacteristicUuid)) {
        _trace('control_notify', {'confirmed': false});
      } else {
        _trace('control_notify', {'confirmed': true});
      }
    }
  }

  /// Sends one control command and waits for the reply that answers it. Error
  /// replies (0x8001 to 0x8003) and "key already set" (0x8004) carry no command
  /// id, so they count as the answer to whatever is pending; the handshake sends
  /// one command at a time.
  Future<BeeControlMessage?> _request(int command, List<int> payload,
      {required int epoch, Duration timeout = handshakeReplyTimeout}) async {
    final completer = Completer<BeeControlMessage>();
    final sub = transport.getCharacteristicStream(serviceUuid, controlCharacteristicUuid).listen((data) {
      if (completer.isCompleted) return;
      final message = BeeControlMessage.parse(data);
      if (message == null) return;
      if (message.answers == command || message.isFailure || message.isKeyAlreadySet) {
        completer.complete(message);
      }
    });
    try {
      if (transport is NativeBleTransport) {
        await _awaitControlNotifying();
        // The wait can outlast the link; never write a stale handshake step onto a new one.
        if (!_stillConnected(epoch)) return null;
      }
      await transport.writeCharacteristic(serviceUuid, controlCharacteristicUuid, encodeCommand(command, payload));
      _trace('write', {'cmd': _hex(command)});
      final reply = await completer.future.timeout(timeout);
      _trace('reply', {
        'cmd': _hex(command),
        'answers': reply.answers == null ? 'none' : _hex(reply.answers!),
        'status': _hex(reply.status)
      });
      return reply;
    } on TimeoutException {
      _trace('no_reply', {'cmd': _hex(command)});
      return null;
    } finally {
      await sub.cancel();
    }
  }

  Future<void> _queryFirmwareVersion() async {
    try {
      final response = await sendFirmwareCommand();
      if (response != null && response.length >= 3) {
        final patch = response[0];
        final minor = response[1];
        final major = response[2];
        _cachedFirmwareVersion = '$major.$minor.$patch';
      }
    } catch (_) {
      // Ignore errors during firmware query
    }
  }

  Future<List<int>?> sendFirmwareCommand() async {
    final completer = Completer<List<int>>();
    late final StreamSubscription sub;

    sub = transport.getCharacteristicStream(serviceUuid, controlCharacteristicUuid).listen((data) {
      final response = parseResponse(data);
      if (response['type'] == 'response' && response['code'] == beeCmdGetFirmwareVersion) {
        if (!completer.isCompleted) {
          completer.complete(response['payload'] as List<int>);
        }
      }
    });

    try {
      final command = encodeCommand(beeCmdGetFirmwareVersion, []);
      if (transport is NativeBleTransport) await _awaitControlNotifying();
      await transport.writeCharacteristic(serviceUuid, controlCharacteristicUuid, command);
      return await completer.future.timeout(const Duration(seconds: 5));
    } on TimeoutException {
      return null;
    } finally {
      await sub.cancel();
    }
  }

  Future<Map<String, String>> getDeviceInfo() async {
    return {
      'modelNumber': 'Bee',
      'firmwareRevision': _cachedFirmwareVersion ?? 'Unknown',
      'hardwareRevision': '1.0.0',
      'manufacturerName': 'Bee',
    };
  }

  // MARK: - Fetch the key from Bee's server

  /// The main path: a session token plus the account recovery passphrase.
  /// Derives proof/secret itself, verifies them with Bee, and fetches the key.
  static Future<BeeKeyMaterial> fetchKeyFromBeeAccountWithPassphrase({
    required String deviceId,
    required String sessionToken,
    required String passphrase,
  }) async {
    final secureId = _requireSecureId(deviceId);
    final result = BeeAccountAuth.fetchBraceletKeyWithPassphrase(
      sessionToken: sessionToken,
      passphrase: passphrase,
      deviceIdHex: secureId,
    );
    return storeFetchedKey(deviceId, secureId, result);
  }

  /// Session token plus captured proof/secret, no recovery passphrase.
  static Future<BeeKeyMaterial> fetchKeyFromBeeAccountWithProofSecret({
    required String deviceId,
    required String sessionToken,
    required String proof,
    required String secret,
  }) async {
    final secureId = _requireSecureId(deviceId);
    final result = BeeAccountAuth.fetchBraceletKeyWithProofSecret(
      sessionToken: sessionToken,
      proof: proof,
      secret: secret,
      deviceIdHex: secureId,
    );
    return storeFetchedKey(deviceId, secureId, result);
  }

  static String _requireSecureId(String deviceId) {
    final id = secureDeviceIds.value[deviceId];
    if (id == null || id.isEmpty) throw const BeeCloudException(BeeFetchFailure.notConnected);
    return id;
  }

  static Future<BeeKeyMaterial> storeFetchedKey(
      String deviceId, String secureId, Future<BeeKeyFetchResult> pending) async {
    final generation = BeeKeyStore.generation(deviceId);
    void checkCurrent() {
      if (generation != BeeKeyStore.generation(deviceId)) throw const BeeCloudException(BeeFetchFailure.notConnected);
    }

    final result = await pending;
    checkCurrent();
    final material = result.materialFor(secureId); // throws on a bad size or another bracelet's token
    await BeeKeyStore.save(deviceId, material);
    checkCurrent();
    _report(deviceId, BeeEncryptionStatus.keySaved);
    Logger.debug('[Bee] fetched a ${result.keyToken.length}-byte key token via ${result.apiHost}; stored.');
    return material;
  }
}
