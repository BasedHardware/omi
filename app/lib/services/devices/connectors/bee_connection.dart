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
  static final ValueNotifier<String?> encryptionStatus = ValueNotifier<String?>(null);

  /// The bracelet's secure-id device id (hex) from the last handshake, needed as
  /// the `deviceId` in Bee's /ble/secure-key request. The key page reads it.
  static final ValueNotifier<String?> secureDeviceIdHex = ValueNotifier<String?>(null);

  // Encrypted firmware (0.6.1 and later).
  bool _encrypted = false;
  BeeAudioDecryptor? _decryptor;
  List<int>? _nonce;
  final _adts = BeeAdtsAssembler();
  bool _firstPacketLogged = false;
  bool _dropLogged = false;

  BeeDeviceConnection(super.device, super.transport);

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
    if (!_firstPacketLogged) {
      _firstPacketLogged = true;
      final adts = beeLooksLikeAdts(plaintext);
      Logger.debug(
          '[Bee] first decrypted packet: ${plaintext.length} bytes, ${adts ? "ADTS ok" : "not ADTS (wrong key?)"}');
      if (!adts) {
        _report('Audio is arriving but does not decrypt to AAC. The stored key is probably not this bracelet\'s key.');
      }
    }
    return _adts.append(plaintext);
  }

  void _dropOnce(String why) {
    if (_dropLogged) return;
    _dropLogged = true;
    Logger.debug('[Bee] encrypted audio not decoding: $why');
  }

  static void _report(String status) {
    Logger.debug('[Bee] $status');
    encryptionStatus.value = status;
  }

  /// Test hook: install a key and nonce as if the handshake had finished.
  @visibleForTesting
  void debugSetEncryptedSession(List<int> key, List<int> nonce) {
    _encrypted = true;
    _decryptor = BeeAudioDecryptor(key);
    _nonce = List<int>.unmodifiable(nonce);
    _adts.reset();
    _firstPacketLogged = false;
    _dropLogged = false;
  }

  @override
  Future<void> connect({Function(String deviceId, DeviceConnectionState state)? onConnectionStateChanged}) async {
    await BeeKeyStore.warmUp();
    await super.connect(onConnectionStateChanged: onConnectionStateChanged);
    await _queryFirmwareVersion();
    if (_cachedFirmwareVersion != null) {
      device = device.copyWith(firmwareRevision: _cachedFirmwareVersion);
    }
    try {
      await _setUpEncryptionIfNeeded();
    } catch (e) {
      _report('Encrypted audio setup failed: $e');
    }
    startAudioSubscription();
  }

  /// The encrypted-audio handshake: GetSecureIds, then either reuse the
  /// key a sealed bracelet already has, or install the Bee-signed token on an
  /// unsealed one (0xC018), then GetSessionNonce. Firmware older than 0.6.1
  /// skips all of this and keeps the plain AAC path.
  Future<void> _setUpEncryptionIfNeeded() async {
    final usesEncryption = beeFirmwareUsesEncryption(_cachedFirmwareVersion);
    if (usesEncryption == false) {
      encryptionStatus.value = null;
      return;
    }

    final idsReply = await _request(beeCmdGetSecureIds, const []);
    final ids =
        (idsReply != null && idsReply.answers == beeCmdGetSecureIds) ? BeeSecureIds.parse(idsReply.payload) : null;
    if (ids == null) {
      if (usesEncryption == true) {
        _encrypted = true;
        _report('The bracelet did not answer the secure ID request, so encrypted audio is not set up.');
      }
      return;
    }
    _encrypted = true;
    secureDeviceIdHex.value = ids.deviceIdHex;
    Logger.debug('[Bee] secure IDs read, sealed=${ids.isSealed}');

    final material = await BeeKeyStore.load();
    if (ids.isSealed) {
      if (material == null) {
        _report(
            'This bracelet already has a key. Fetch it with your Bee login, or paste it, under Bee audio key, then reconnect.');
        return;
      }
    } else {
      // The firmware only takes Bee's full signed token on 0xC018. A bare 16-byte
      // key can decrypt a bracelet already sealed with it, but can't be installed.
      if (material == null || !material.isInstallable) {
        _report(
            'This bracelet has no key yet. It needs the full Bee key token (108 bytes), which you can fetch with your Bee login under Bee audio key. A bare 16-byte key is not enough to install.');
        return;
      }
      final reply = await _request(beeCmdSetEncryptionKey, material.bytes);
      if (reply == null) {
        _report('The bracelet did not answer the key install (0xC018).');
        return;
      }
      if (reply.isKeyAlreadySet) {
        // Carry on: if it was a different key, the first packet won't decrypt to
        // ADTS and the key page says so.
        Logger.debug('[Bee] key already set on the bracelet; continuing with the stored key');
      } else if (reply.answers != beeCmdSetEncryptionKey) {
        _report('The bracelet rejected the key token (status 0x${reply.status.toRadixString(16)}).');
        return;
      }
    }

    final nonceReply = await _request(beeCmdGetSessionNonce, const []);
    final nonce = (nonceReply != null && nonceReply.answers == beeCmdGetSessionNonce)
        ? beeParseSessionNonce(nonceReply.payload)
        : null;
    if (nonce == null) {
      _report('The bracelet did not send a session nonce (0xC019).');
      return;
    }

    final stateReply = await _request(beeCmdGetDeviceState, const []);
    final codec = (stateReply != null && stateReply.answers == beeCmdGetDeviceState)
        ? beeParseDeviceStateCodec(stateReply.payload)
        : null;

    _decryptor = BeeAudioDecryptor(material.ctrKey);
    _nonce = nonce;
    _adts.reset();
    _firstPacketLogged = false;
    _dropLogged = false;
    if (codec == BeeCodec.opus) {
      _report('Key and nonce are set, but the bracelet reports Opus audio. This build only decodes AAC from Bee.');
    } else {
      _report('Encrypted audio ready (${material.description}).');
    }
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

  // MARK: - Fetch the key from Bee's server
  //
  // Each path reproduces the Bee app's request for this bracelet's signed key
  // token (see bee_cloud_api.dart for the full flow), stores the result in secure
  // storage, and leaves it for the next connection's handshake to install (0xC018)
  // or decrypt with. The device id comes from the last handshake's secure IDs.

  /// The main path: a durable session token plus the account recovery
  /// passphrase. Derives proof/secret itself, verifies them with Bee, and
  /// fetches the key. Only the session token has to be captured (once).
  static Future<BeeKeyMaterial> fetchKeyFromBeeAccountWithPassphrase({
    required String sessionToken,
    required String passphrase,
  }) async {
    final result = await BeeAccountAuth.fetchBraceletKeyWithPassphrase(
      sessionToken: sessionToken,
      passphrase: passphrase,
      deviceIdHex: _requireDeviceId(),
    );
    return _store(result);
  }

  /// Session token plus captured proof/secret, no
  /// recovery passphrase. Mints a fresh ephemeral from the durable session token.
  static Future<BeeKeyMaterial> fetchKeyFromBeeAccountWithProofSecret({
    required String sessionToken,
    required String proof,
    required String secret,
  }) async {
    final result = await BeeAccountAuth.fetchBraceletKeyWithProofSecret(
      sessionToken: sessionToken,
      proof: proof,
      secret: secret,
      deviceIdHex: _requireDeviceId(),
    );
    return _store(result);
  }

  /// Calls /ble/secure-key directly with captured
  /// account headers (proof, secret, and an ephemeral or Bearer session token).
  static Future<BeeKeyMaterial> fetchKeyFromBeeServer({
    required String host,
    required String proof,
    required String secret,
    required String sessionToken,
    String? amazonToken,
  }) async {
    final token = await BeeCloudApi.fetchBraceletToken(
      host: host,
      deviceIdHex: _requireDeviceId(),
      proof: proof,
      secret: secret,
      sessionToken: sessionToken,
      amazonToken: amazonToken,
    );
    return _store(BeeKeyFetchResult(token, host));
  }

  static String _requireDeviceId() {
    final id = secureDeviceIdHex.value;
    if (id == null || id.isEmpty) {
      throw const BeeCloudException('Connect the bracelet first so Omi knows its device id, then fetch the key.');
    }
    return id;
  }

  static Future<BeeKeyMaterial> _store(BeeKeyFetchResult result) async {
    final material = result.material; // throws BeeCloudException on a bad size
    await BeeKeyStore.save(material);
    encryptionStatus.value = 'Fetched ${material.description} from Bee. Reconnect the bracelet to use it.';
    Logger.debug('[Bee] fetched a ${result.keyToken.length}-byte key token via ${result.apiHost}; stored.');
    return material;
  }
}
