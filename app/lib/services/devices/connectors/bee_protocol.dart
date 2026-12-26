import 'dart:convert';
import 'dart:typed_data';

import 'package:cryptography/cryptography.dart';
import 'package:cryptography/dart.dart';

// Byte-level pieces of the Bee bracelet's encrypted audio protocol (firmware
// 0.6.1 and later). Pure Dart with no Bluetooth, so it is unit-tested on its own.
//
// Control framing:
//   request = [cmd lo][cmd hi][payload]
//   reply   = [status lo][status hi] ...
//     0x8000 OK -> [echoed cmd lo][echoed cmd hi][payload]
//     0x8001 error, 0x8002 invalid parameter, 0x8003 unknown command
//     0x8004 SetEncryptionKey: a key is already set
//   events  = 0xA001..0xA005
//
// Audio notification = [sequence, 4 bytes big-endian][ciphertext]
// AES-128-CTR counter block = sessionNonce(12) || sequence(4, big-endian),
// one counter per packet, so a dropped notification only loses that packet.
// After decryption each packet is a slice of a continuous AAC ADTS stream.

const int beeCmdGetDeviceState = 0xC00A;
const int beeCmdSetEncryptionKey = 0xC018;
const int beeCmdGetSessionNonce = 0xC019;
const int beeCmdGetSecureIds = 0xC01B;

const int beeStatusOk = 0x8000;
const int beeStatusError = 0x8001;
const int beeStatusInvalidParam = 0x8002;
const int beeStatusUnknownCommand = 0x8003;
const int beeStatusKeyAlreadySet = 0x8004;

const int beeNonceLength = 12;
const int beeKeyLength = 16;

/// The full token Bee's firmware accepts on SetEncryptionKey (0xC018) is 108
/// bytes: magic(4) | device id(8) | AES-128 key(16) | aux(16) | ECDSA sig(64).
/// The firmware checks the length is exactly 108, that bytes 4..11 match the
/// chip's own device id, and an ECDSA P-256 signature over the first 44 bytes
/// made with Bee's key. So a token only works on the bracelet it was issued for,
/// and nobody but Bee can mint one.
const int beeTokenLength = 108;

/// Codec byte from GetDeviceState / the 0xA003 event.
enum BeeCodec { opus, aac, unknown }

BeeCodec beeCodecFromByte(int b) => switch (b) {
      0 => BeeCodec.opus,
      1 => BeeCodec.aac,
      _ => BeeCodec.unknown,
    };

/// One message off the control characteristic.
class BeeControlMessage {
  /// The 2-byte status or event id at the front of the message.
  final int status;

  /// For 0x8000 OK replies: the echoed command id. Otherwise null.
  final int? command;

  /// Bytes after the status (and after the echoed command for OK replies).
  final List<int> payload;

  const BeeControlMessage(this.status, this.command, this.payload);

  bool get isOk => status == beeStatusOk && command != null;
  bool get isKeyAlreadySet => status == beeStatusKeyAlreadySet;
  bool get isFailure =>
      status == beeStatusError || status == beeStatusInvalidParam || status == beeStatusUnknownCommand;

  /// A bare 0xC0xx reply. Current firmware wraps replies in 0x8000, but bare ones are accepted too.
  bool get isBareReply => (status >> 8) == 0xC0;

  /// The command this message answers, if it answers one.
  int? get answers => isOk ? command : (isBareReply ? status : null);

  static BeeControlMessage? parse(List<int> data) {
    if (data.length < 2) return null;
    final status = data[0] | (data[1] << 8);
    final rest = data.sublist(2);
    if (status == beeStatusOk) {
      if (rest.length < 2) return null;
      return BeeControlMessage(status, rest[0] | (rest[1] << 8), rest.sublist(2));
    }
    return BeeControlMessage(status, null, rest);
  }
}

/// Reply to GetSecureIds (0xC01B): 8-byte device id, then a "sealed" byte that
/// is non-zero once a key is installed on the bracelet.
class BeeSecureIds {
  final String deviceIdHex;
  final bool isSealed;

  const BeeSecureIds(this.deviceIdHex, this.isSealed);

  static BeeSecureIds? parse(List<int> payload) {
    if (payload.length < 9) return null;
    return BeeSecureIds(beeHex(payload.sublist(0, 8)), payload[8] != 0);
  }
}

/// Reply to GetSessionNonce (0xC019): the first 12 bytes are the nonce.
List<int>? beeParseSessionNonce(List<int> payload) {
  if (payload.length < beeNonceLength) return null;
  return List<int>.unmodifiable(payload.sublist(0, beeNonceLength));
}

/// Codec from a GetDeviceState (0xC00A) reply: [state][codec].
BeeCodec? beeParseDeviceStateCodec(List<int> payload) {
  if (payload.length < 2) return null;
  return beeCodecFromByte(payload[1]);
}

String beeHex(List<int> bytes) => bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();

/// The key material held for a bracelet: either a bare 16-byte AES key, or the
/// full 108-byte Bee-signed key token (AES key = token bytes 12..27).
class BeeKeyMaterial {
  final Uint8List bytes;

  BeeKeyMaterial._(this.bytes);

  /// Exactly 16 bytes (the key itself) or exactly 108 bytes (the full token).
  /// Every other length is refused, so a signature or some other field can never
  /// be stored as a key by mistake.
  static BeeKeyMaterial? fromBytes(List<int> raw) {
    var bytes = List<int>.of(raw);
    // A whole 0xC018 write was pasted: drop the leading command id (18 C0).
    if (bytes.length == beeTokenLength + 2 && bytes[0] == 0x18 && bytes[1] == 0xC0) {
      bytes = bytes.sublist(2);
    }
    if (bytes.length != beeKeyLength && bytes.length != beeTokenLength) return null;
    return BeeKeyMaterial._(Uint8List.fromList(bytes));
  }

  /// Parses pasted text. Hex (any spacing, colons, an optional 0x per byte) is
  /// accepted. Text that is not hex is tried as base64. Returns
  /// null when neither gives a usable length.
  static BeeKeyMaterial? parse(String input) {
    final trimmed = input.trim();
    if (trimmed.isEmpty) return null;
    final bytes = _tryHex(trimmed) ?? _tryBase64(trimmed);
    if (bytes == null) return null;
    return fromBytes(bytes);
  }

  static List<int>? _tryHex(String s) {
    final noPrefix = s.replaceAll(RegExp(r'0[xX]'), '');
    if (!RegExp(r'^[0-9a-fA-F\s:,\-]+$').hasMatch(noPrefix)) return null;
    final hex = noPrefix.replaceAll(RegExp(r'[^0-9a-fA-F]'), '');
    if (hex.isEmpty || hex.length.isOdd) return null;
    return [for (var i = 0; i < hex.length; i += 2) int.parse(hex.substring(i, i + 2), radix: 16)];
  }

  static List<int>? _tryBase64(String s) {
    final compact = s.replaceAll(RegExp(r'\s'), '');
    try {
      return base64.decode(base64.normalize(compact.replaceAll('-', '+').replaceAll('_', '/')));
    } catch (_) {
      return null;
    }
  }

  /// The 16-byte AES-128-CTR audio key.
  Uint8List get ctrKey => bytes.length == beeKeyLength ? bytes : Uint8List.sublistView(bytes, 12, 28);

  bool get isToken => bytes.length == beeTokenLength;

  /// Whether this can be written to an unsealed bracelet with 0xC018: only the
  /// full token, never a bare key.
  bool get isInstallable => isToken;

  /// The bracelet device id a token was issued for (token bytes 4..11, hex), or
  /// null for a bare key, which carries no device id.
  String? get deviceIdHex => isToken ? beeHex(bytes.sublist(4, 12)) : null;

  /// Whether this is a token issued for the bracelet with [secureDeviceIdHex].
  /// Never true for a bare key: it names no bracelet, so only decrypted audio
  /// can show that it is this bracelet's.
  bool isBoundTo(String secureDeviceIdHex) => deviceIdHex == secureDeviceIdHex.toLowerCase();

  /// Whether this is a token issued for a different bracelet. False for a bare
  /// key, which names none.
  bool isForAnotherBracelet(String secureDeviceIdHex) {
    final id = deviceIdHex;
    return id != null && id != secureDeviceIdHex.toLowerCase();
  }

  String get hex => beeHex(bytes);
}

/// One audio notification split into its sequence number and ciphertext.
class BeeAudioPacket {
  final int sequence;
  final List<int> ciphertext;

  const BeeAudioPacket(this.sequence, this.ciphertext);

  static BeeAudioPacket? parse(List<int> data) {
    if (data.length < 4) return null;
    final seq = (data[0] << 24) | (data[1] << 16) | (data[2] << 8) | data[3];
    return BeeAudioPacket(seq, data.sublist(4));
  }
}

/// 16-byte CTR counter block: nonce(12) || sequence(4, big-endian).
Uint8List? beeCounterBlock(List<int> nonce, int sequence) {
  if (nonce.length != beeNonceLength) return null;
  final block = Uint8List(16);
  block.setAll(0, nonce);
  block[12] = (sequence >> 24) & 0xFF;
  block[13] = (sequence >> 16) & 0xFF;
  block[14] = (sequence >> 8) & 0xFF;
  block[15] = sequence & 0xFF;
  return block;
}

/// AES-128-CTR packet decryptor. The counter increments as a 128-bit
/// big-endian number across 16-byte blocks within a packet (standard CTR, as in
/// NIST SP 800-38A).
class BeeAudioDecryptor {
  static const _aes = DartAesCtr.with128bits(macAlgorithm: MacAlgorithm.empty);

  final SecretKeyData _key;

  BeeAudioDecryptor(List<int> key)
      : assert(key.length == beeKeyLength),
        _key = SecretKeyData(List<int>.unmodifiable(key));

  List<int> decrypt(List<int> ciphertext, List<int> counterBlock) {
    if (counterBlock.length != 16) {
      throw ArgumentError('Bee counter block must be 16 bytes, got ${counterBlock.length}');
    }
    if (ciphertext.isEmpty) return const [];
    return _aes.decryptSync(
      SecretBox(ciphertext, nonce: counterBlock, mac: Mac.empty),
      secretKey: _key,
    );
  }

  /// Decrypts a whole audio notification with the session nonce. Null when the
  /// packet is too short or the nonce is the wrong size.
  List<int>? decryptPacket(List<int> notification, List<int> nonce) {
    final packet = BeeAudioPacket.parse(notification);
    if (packet == null) return null;
    final counter = beeCounterBlock(nonce, packet.sequence);
    if (counter == null) return null;
    return decrypt(packet.ciphertext, counter);
  }
}

/// Reassembles the decrypted ADTS byte stream: find the ADTS sync, trust the
/// 13-bit frame length, wait when a frame is incomplete or not yet confirmed by
/// the next header. Every whole frame is returned, from the first one of the
/// session, with its ADTS header, one frame per item, because the backend's AAC
/// decoder (backend/utils/aac.py) takes one ADTS frame per packet.
///
/// A candidate header is checked before it is trusted: layer bits, sampling
/// index, a length that fits a real frame, and the next frame's sync. A frame
/// is held until the first bytes of the next header arrive, so that next sync
/// can always confirm it rather than the frame going out on faith; this costs
/// one frame of latency but never lets a wrong key's noise out as audio. A
/// header that fails is a false sync inside audio data: the parser moves on by
/// one byte instead of waiting on it, so a bad header costs at most one frame
/// rather than stalling the stream.
class BeeAdtsAssembler {
  static const int maxBuffered = 16384;

  /// Largest frame accepted. ADTS caps a raw AAC block at 6144 bits per channel,
  /// so 2 channels plus a 9-byte header fit in 1545 bytes; 2048 leaves room.
  static const int maxFrameLength = 2048;

  final List<int> _buffer = [];
  int _framesFound = 0;

  /// Whole, valid frames found since the last [reset].
  int get framesFound => _framesFound;

  static bool _isSync(List<int> b, int i) => b[i] == 0xFF && (b[i + 1] & 0xF6) == 0xF0;

  List<List<int>> append(List<int> data) {
    _buffer.addAll(data);
    final frames = <List<int>>[];
    var i = 0;
    while (i + 7 <= _buffer.length) {
      // 12-bit sync, then layer bits 00 (MPEG ID bit may be either value).
      if (!_isSync(_buffer, i)) {
        i++;
        continue;
      }
      final samplingIndex = (_buffer[i + 2] >> 2) & 0x0F;
      final headerLength = (_buffer[i + 1] & 0x01) == 1 ? 7 : 9;
      final length = ((_buffer[i + 3] & 0x03) << 11) | (_buffer[i + 4] << 3) | (_buffer[i + 5] >> 5);
      if (samplingIndex > 12 || length <= headerLength || length > maxFrameLength) {
        i++; // false sync: skip it instead of waiting on a frame that will never be valid
        continue;
      }
      if (i + length > _buffer.length) break; // genuine header, frame still arriving
      // Trust a frame only once the next header is here to confirm it. A wrong
      // key decrypts to noise, and a candidate that passes the cheap checks but
      // sits at the very end of the buffer used to be emitted on faith: held
      // until the next sync arrives, that noise is rejected instead of drifting
      // out as audio and reading as live. A real stream keeps arriving, so this
      // costs one frame of latency, not a lost frame.
      if (i + length + 2 > _buffer.length) break;
      if (!_isSync(_buffer, i + length)) {
        i++; // the frame doesn't end at another header, so this one was false
        continue;
      }
      _framesFound++;
      frames.add(_buffer.sublist(i, i + length));
      i += length;
    }
    if (i > 0) _buffer.removeRange(0, i);
    if (_buffer.length > maxBuffered) _buffer.clear();
    return frames;
  }

  void reset() {
    _buffer.clear();
    _framesFound = 0;
  }
}

/// Firmware 0.6.1 and later encrypts audio (Omi's existing threshold).
/// Returns null when the version string can't be read.
bool? beeFirmwareUsesEncryption(String? version) {
  if (version == null || version.isEmpty) return null;
  final parts = version.split('.');
  if (parts.length < 3) return null;
  final major = int.tryParse(parts[0]);
  final minor = int.tryParse(parts[1]);
  final patch = int.tryParse(parts[2]);
  if (major == null || minor == null || patch == null) return null;
  if (major > 0) return true;
  if (minor > 6) return true;
  return minor == 6 && patch >= 1;
}
