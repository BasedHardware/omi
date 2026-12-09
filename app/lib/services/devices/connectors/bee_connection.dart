import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/bee_key_store.dart';
import 'package:omi/services/devices/connectors/bee_cloud_api.dart';
import 'package:omi/services/devices/connectors/bee_protocol.dart';
import 'package:omi/services/devices/connectors/custom_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/utils/logger.dart';

const int beeCmdGetFirmwareVersion = 0xC005;

class BeeDeviceConnection extends CustomDeviceConnection {
  final _audioBuffer = <int>[];
  String? _cachedFirmwareVersion;

  /// Plain-language result of the last encrypted-audio setup, for the key page.
  final ValueNotifier<String?> encryptionStatus = ValueNotifier<String?>(null);

  String? secureDeviceIdHex;
  final audioUnavailable = ValueNotifier<bool>(false);

  // Encrypted firmware (0.6.1 and later).
  bool _encrypted = false;
  BeeAudioDecryptor? _decryptor;
  List<int>? _nonce;
  final _adts = BeeAdtsAssembler();
  final _firstPlaintext = <int>[];
  bool _verifiedAudio = false;

  BeeDeviceConnection(super.device, super.transport);

  /// Audio is subscribed only after the key and session nonce are in place,
  /// the same order Bee's own app uses.
  @override
  bool get subscribeAudioOnConnect => false;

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

  @override
  List<int>? processAudioPacket(List<int> data) {
    if (data.length < 2) return null;
    _audioBuffer.addAll(data.sublist(2));

    while (_audioBuffer.length >= 7) {
      if (_audioBuffer[0] != 0xFF || (_audioBuffer[1] & 0xF0) != 0xF0) {
        _audioBuffer.removeAt(0);
        continue;
      }

      final frameLength = ((_audioBuffer[3] & 0x03) << 11) | (_audioBuffer[4] << 3) | ((_audioBuffer[5] & 0xE0) >> 5);

      if (_audioBuffer.length >= frameLength) {
        final frame = _audioBuffer.sublist(0, frameLength);
        _audioBuffer.removeRange(0, frameLength);
        return frame;
      }
      break;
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

  @override
  List<List<int>> processAudioFrames(List<int> data) {
    if (!_encrypted) return super.processAudioFrames(data);
    final decryptor = _decryptor;
    final nonce = _nonce;
    if (decryptor == null || nonce == null) return const [];
    List<int>? plaintext;
    try {
      plaintext = decryptor.decryptPacket(data, nonce);
    } catch (_) {
      _decryptor = null;
      _audioFailed('Could not decrypt this bracelet’s audio.');
      return const [];
    }
    if (plaintext == null || plaintext.isEmpty) return const [];
    if (_verifiedAudio) return _adts.append(plaintext);
    _firstPlaintext.addAll(plaintext);
    if (_firstPlaintext.length < 7) return const [];
    if (!beeLooksLikeAdts(_firstPlaintext)) {
      _decryptor = null;
      _firstPlaintext.clear();
      _audioFailed('The stored key did not decrypt this bracelet’s audio.');
      return const [];
    }
    final frames = _adts.append(_firstPlaintext);
    _firstPlaintext.clear();
    _verifiedAudio = true;
    _report('Encrypted audio ready');
    return frames;
  }

  void _report(String status) {
    Logger.debug('[Bee] $status');
    encryptionStatus.value = status;
  }

  void _audioFailed(String message) {
    _report(message);
    audioUnavailable.value = true;
  }

  @override
  void onPhysicalConnectionLost() {
    secureDeviceIdHex = null;
    _decryptor = null;
    _nonce = null;
    _adts.reset();
    _firstPlaintext.clear();
    _verifiedAudio = false;
    audioUnavailable.value = false;
    encryptionStatus.value = null;
  }

  @override
  Future<void> connect({Function(String deviceId, DeviceConnectionState state)? onConnectionStateChanged}) async {
    await super.connect(onConnectionStateChanged: onConnectionStateChanged);
    await _queryFirmwareVersion();
    if (_cachedFirmwareVersion != null) {
      device = device.copyWith(firmwareRevision: _cachedFirmwareVersion);
    }
    try {
      await _setUpEncryptionIfNeeded();
    } catch (e) {
      _audioFailed('Encrypted audio setup failed: $e');
    }
    startAudioSubscription();
  }

  Future<BeeKeyMaterial> fetchKeyFromBeeServer({
    required String host,
    required String proof,
    required String secret,
    required String sessionToken,
  }) async {
    final id = secureDeviceIdHex;
    if (id == null) throw const BeeCloudException('Connect the Bee bracelet first.');
    final token = await BeeCloudApi.fetchBraceletToken(
      host: host,
      proof: proof,
      secret: secret,
      sessionToken: sessionToken,
      deviceIdHex: id,
    );
    final material = BeeKeyMaterial.fromBytes(token);
    if (material == null || material.tokenDeviceIdHex != id) {
      throw const BeeCloudException('Bee did not return a key token for this bracelet.');
    }
    await BeeKeyStore.save(id, material);
    return material;
  }

  /// The encrypted-audio handshake: GetSecureIds, then either reuse the
  /// key a sealed bracelet already has, or install the Bee-signed token on an
  /// unsealed one (0xC018), then GetSessionNonce. Firmware older than 0.6.1
  /// skips all of this and keeps the plain AAC path.
  Future<void> _setUpEncryptionIfNeeded() async {
    encryptionStatus.value = null;
    final usesEncryption = beeFirmwareUsesEncryption(_cachedFirmwareVersion);
    _encrypted = usesEncryption == true;
    if (usesEncryption == false) return;

    final idsReply = await _request(beeCmdGetSecureIds, const []);
    final ids =
        (idsReply != null && idsReply.answers == beeCmdGetSecureIds) ? BeeSecureIds.parse(idsReply.payload) : null;
    if (ids == null) {
      if (usesEncryption == true) {
        _audioFailed('The bracelet did not answer the secure ID request, so encrypted audio is not set up.');
      }
      return;
    }
    _encrypted = true;
    secureDeviceIdHex = ids.deviceIdHex;
    device = device.copyWith(beeSecureDeviceId: ids.deviceIdHex);
    Logger.debug('[Bee] secure IDs read, sealed=${ids.isSealed}');

    final material = await BeeKeyStore.load(ids.deviceIdHex);
    if (ids.isSealed) {
      if (material == null) {
        _audioFailed('No audio key is stored for this sealed bracelet.');
        return;
      }
    } else {
      if (material == null || !material.isInstallable) {
        _audioFailed('This unsealed bracelet requires its signed Bee key token.');
        return;
      }
      final reply = await _request(beeCmdSetEncryptionKey, material.bytes);
      if (reply == null) {
        _audioFailed('The bracelet did not answer the key install (0xC018).');
        return;
      }
      if (!reply.isKeyAlreadySet && reply.answers != beeCmdSetEncryptionKey) {
        _audioFailed('The bracelet rejected the key token (status 0x${reply.status.toRadixString(16)}).');
        return;
      }
    }

    final nonceReply = await _request(beeCmdGetSessionNonce, const []);
    final nonce = (nonceReply != null && nonceReply.answers == beeCmdGetSessionNonce)
        ? beeParseSessionNonce(nonceReply.payload)
        : null;
    if (nonce == null) {
      _audioFailed('The bracelet did not send a session nonce (0xC019).');
      return;
    }

    final stateReply = await _request(beeCmdGetDeviceState, const []);
    final codec = (stateReply != null && stateReply.answers == beeCmdGetDeviceState)
        ? beeParseDeviceStateCodec(stateReply.payload)
        : null;

    if (codec == BeeCodec.opus) {
      _audioFailed('This bracelet reports Opus audio. This build only decodes AAC from Bee.');
      return;
    }
    _decryptor = BeeAudioDecryptor(material.ctrKey);
    _nonce = nonce;
  }

  /// Sends one control command and waits for the reply that answers it. Error
  /// replies (0x8001 to 0x8003) and "key already set" (0x8004) carry no command
  /// id, so they count as the answer to whatever is pending; the handshake sends
  /// one command at a time.
  Future<BeeControlMessage?> _request(int command, List<int> payload,
      {Duration timeout = const Duration(seconds: 5)}) async {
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
      await transport.writeCharacteristic(serviceUuid, controlCharacteristicUuid, encodeCommand(command, payload));
      return await completer.future.timeout(timeout);
    } on TimeoutException {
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
      'firmwareRevision': _cachedFirmwareVersion ?? '0.6.0',
      'hardwareRevision': '1.0.0',
      'manufacturerName': 'Bee',
    };
  }
}
