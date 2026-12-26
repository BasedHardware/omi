import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/bee_key_store.dart';
import 'package:omi/services/devices/connectors/bee_cloud_api.dart';
import 'package:omi/services/devices/connectors/bee_connection.dart';
import 'package:omi/services/devices/connectors/bee_protocol.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/device_transport.dart';

// Test vectors below were generated with Python's `cryptography` package
// (AES-128 in CTR mode, counter = nonce(12) || sequence(4, big-endian)).
// The NIST vector is SP 800-38A, F.5.1 (CTR-AES128.Encrypt), block 1.

class _NullTransport extends DeviceTransport {
  @override
  String get deviceId => 'test-bee-device';
  @override
  Future<void> connect() async {}
  @override
  Future<void> disconnect() async {}
  @override
  Future<bool> isConnected() async => true;
  @override
  Future<bool> ping() async => true;
  @override
  Stream<List<int>> getCharacteristicStream(String s, String c) => const Stream.empty();
  @override
  Future<List<int>> readCharacteristic(String s, String c) async => [];
  @override
  Future<void> writeCharacteristic(String s, String c, List<int> d) async {}
  @override
  Stream<DeviceTransportState> get connectionStateStream => const Stream.empty();
  @override
  Future<void> dispose() async {}
}

/// A bracelet that answers the handshake's control commands. Replies use the
/// firmware's framing: status 0x8000, the command id, then the payload.
class _FakeBeeTransport extends DeviceTransport {
  _FakeBeeTransport(
      {required this.sealed,
      this.secureId = const [1, 2, 3, 4, 5, 6, 7, 8],
      this.dropOn,
      this.upOnConnect = false,
      this.slowWrites = const {}});

  final bool sealed;
  final List<int> secureId;

  /// Command after which the link drops instead of answering.
  final int? dropOn;

  /// [connect] reports the link up, as NativeBleTransport does.
  final bool upOnConnect;

  /// Commands whose write takes this long to go through, as a stalled link can.
  final Map<int, Duration> slowWrites;

  final _control = StreamController<List<int>>.broadcast();
  final _state = StreamController<DeviceTransportState>.broadcast(sync: true);
  final writes = <int>[];
  List<int>? installedToken;
  int audioSubscriptions = 0;

  /// The session nonce the bracelet hands out; a test can change it to stand
  /// for a new link.
  List<int> nonce = vNonce;

  /// The firmware version reply ([patch, minor, major]); a test can change it to
  /// stand for a firmware change between link-ups. Default 0.6.1.
  List<int> firmware = const [1, 6, 0];

  void emit(DeviceTransportState s) => _state.add(s);

  List<int>? _payloadFor(int cmd) => switch (cmd) {
        beeCmdGetSecureIds => [...secureId, sealed ? 1 : 0],
        beeCmdSetEncryptionKey => const [],
        beeCmdGetSessionNonce => nonce,
        beeCmdGetDeviceState => const [1, 1],
        beeCmdGetFirmwareVersion => firmware,
        _ => null,
      };

  @override
  String get deviceId => 'test-bee-device';
  @override
  Future<void> connect() async {
    if (upOnConnect) emit(DeviceTransportState.connected);
  }

  @override
  Future<void> disconnect() async {}
  @override
  Future<bool> isConnected() async => true;
  @override
  Future<bool> ping() async => true;
  @override
  Stream<List<int>> getCharacteristicStream(String s, String c) {
    if (c == beeAudioCharacteristicUuid) {
      audioSubscriptions++;
      return const Stream.empty();
    }
    // A cancel that completes in the caller's zone, so a handshake can finish under fakeAsync.
    return Stream.multi((listener) {
      final sub = _control.stream.listen(listener.add);
      listener.onCancel = () async => unawaited(sub.cancel());
    });
  }

  @override
  Future<List<int>> readCharacteristic(String s, String c) async => [];
  @override
  Future<void> writeCharacteristic(String s, String c, List<int> d) async {
    final cmd = d[0] | (d[1] << 8);
    writes.add(cmd);
    final slow = slowWrites[cmd];
    if (slow != null) await Future<void>.delayed(slow);
    if (cmd == beeCmdSetEncryptionKey) installedToken = d.sublist(2);
    if (cmd == dropOn) {
      emit(DeviceTransportState.disconnected);
      return;
    }
    final payload = _payloadFor(cmd);
    if (payload == null) return;
    scheduleMicrotask(() => _control.add([0x00, 0x80, cmd & 0xFF, cmd >> 8, ...payload]));
  }

  @override
  Stream<DeviceTransportState> get connectionStateStream => _state.stream;
  @override
  Future<void> dispose() async {}
}

const _handshakeCommands = [beeCmdGetSecureIds, beeCmdSetEncryptionKey, beeCmdGetSessionNonce, beeCmdGetDeviceState];

List<int> _hex(String s) => [for (var i = 0; i < s.length; i += 2) int.parse(s.substring(i, i + 2), radix: 16)];

const vKey = [0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x1b, 0x1c, 0x1d, 0x1e, 0x1f];
const vNonce = [0xa1, 0xa2, 0xa3, 0xa4, 0xa5, 0xa6, 0xa7, 0xa8, 0xa9, 0xaa, 0xab, 0xac];
// 108-byte test token: magic, device id, then vKey at bytes 12..27, then filler.
final vToken = _hex(
    'beef00010102030405060708101112131415161718191a1b1c1d1e1f3333333333333333333333333333333355555555555555555555555555555555555555555555555555555555555555555555555555555555555555555555555555555555555555555555555555555555');
const vCounterA = [0xa1, 0xa2, 0xa3, 0xa4, 0xa5, 0xa6, 0xa7, 0xa8, 0xa9, 0xaa, 0xab, 0xac, 0x00, 0x00, 0x00, 0x01];
const vSeqA = 0x00000001;
final vPlainA = _hex('01080f161d242b323940474e555c636a71787f868d949ba2a9b0b7bec5ccd3dae1e8eff6fd040b12');
final vCipherA = _hex('b9719211ac79672f913868be34afed4b43d4e72c626820748d9bbb2d42e6bae2662dc5393500e5e0');
const vCounterB = [0xa1, 0xa2, 0xa3, 0xa4, 0xa5, 0xa6, 0xa7, 0xa8, 0xa9, 0xaa, 0xab, 0xac, 0x00, 0xab, 0xcd, 0xef];
const vSeqB = 0x00abcdef;
const vPlainB = [0xef, 0xf6, 0xfd, 0x04, 0x0b];
const vCipherB = [0x74, 0xf6, 0x9b, 0x38, 0x12];
const vCounterWrap = [0xa1, 0xa2, 0xa3, 0xa4, 0xa5, 0xa6, 0xa7, 0xa8, 0xa9, 0xaa, 0xab, 0xac, 0xff, 0xff, 0xff, 0xff];
const vSeqWrap = 0xffffffff;
final vPlainWrap =
    _hex('ff060d141b222930373e454c535a61686f767d848b9299a0a7aeb5bcc3cad1d8dfe6edf4fb020910171e252c333a4148');
final vCipherWrap =
    _hex('f0fb7d1380efc71dd31fd83282430dd04b83ebd3a98397d6eabaa2f07e3c150bd03bb6bbe51f975eb5b98828fa3c6f55');
final vStreamPackets = <List<int>>[
  _hex('00000064e7050606973b09c6e47bbb2f4fcc073c489161aa864b321a4e7c86a4b27b'),
  _hex('0000006518856e46874a331b4f7d874a520a8c988624ed0904406c8a29f8a9433a709b4176939760a599a840732f90519297a8289319'),
  _hex('000000668527ee0a07436f892afbaa40399d7833c9'),
  _hex(
      '00000067c7f76899e877a941722e91509396a929921831e2c6736efe5cf4a15589eef2c3f300d94ed3697326de77a529ff6cbdc0253e47368b037612fff76cfa'),
  _hex('00000068951f36e5c17469f95bf3a6528ee9f5c4f407de49d46e7421d99c405d'),
];
// Every whole frame in vStreamPackets, from the first one. The last one is held
// until a following header confirms it, so a flush sync is fed to release it.
final vStreamFrames = <List<int>>[
  _hex('fff16040037ffc1010101010101010101010101010101010101010'),
  _hex('fff16040041ffc11111111111111111111111111111111111111111111111111'),
  _hex('fff1604004bffc121212121212121212121212121212121212121212121212121212121212'),
  _hex('fff16040055ffc1313131313131313131313131313131313131313131313131313131313131313131313'),
  _hex('fff1604005fffc14141414141414141414141414141414141414141414141414141414141414141414141414141414'),
];

void main() {
  group('counter block', () {
    test('is nonce followed by the big-endian sequence', () {
      expect(beeCounterBlock(vNonce, vSeqA), vCounterA);
      expect(beeCounterBlock(vNonce, vSeqB), vCounterB);
      expect(beeCounterBlock(vNonce, vSeqWrap), vCounterWrap);
      expect(beeCounterBlock(vNonce, 0x01020304)!.sublist(12), [0x01, 0x02, 0x03, 0x04]);
    });

    test('rejects a nonce that is not 12 bytes', () {
      expect(beeCounterBlock(vNonce.sublist(0, 11), 1), isNull);
      expect(beeCounterBlock([...vNonce, 0], 1), isNull);
    });
  });

  group('packet framing', () {
    test('splits the 4-byte big-endian sequence from the ciphertext', () {
      final p = BeeAudioPacket.parse([0x00, 0xAB, 0xCD, 0xEF, 1, 2, 3])!;
      expect(p.sequence, 0x00ABCDEF);
      expect(p.ciphertext, [1, 2, 3]);
      expect(BeeAudioPacket.parse([1, 2, 3]), isNull);
    });
  });

  group('AES-128-CTR decryption', () {
    test('matches NIST SP 800-38A F.5.1', () {
      final d = BeeAudioDecryptor(_hex('2b7e151628aed2a6abf7158809cf4f3c'));
      final out = d.decrypt(_hex('874d6191b620e3261bef6864990db6ce'), _hex('f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff'));
      expect(out, _hex('6bc1bee22e409f96e93d7e117393172a'));
    });

    test('decrypts multi-block, partial-block and wrapping packets', () {
      final d = BeeAudioDecryptor(vKey);
      expect(d.decrypt(vCipherA, vCounterA), vPlainA);
      expect(d.decrypt(vCipherB, vCounterB), vPlainB);
      // Sequence 0xFFFFFFFF: the second block's counter carries into the nonce,
      // a 128-bit big-endian increment like CommonCrypto's CTR_BE.
      expect(d.decrypt(vCipherWrap, vCounterWrap), vPlainWrap);
    });

    test('decryptPacket reads the sequence and builds the counter', () {
      final d = BeeAudioDecryptor(vKey);
      final notification = [0x00, 0x00, 0x00, 0x01, ...vCipherA];
      expect(d.decryptPacket(notification, vNonce), vPlainA);
      expect(d.decryptPacket([1, 2], vNonce), isNull);
    });

    test('a wrong key does not give the plaintext', () {
      final d = BeeAudioDecryptor(List<int>.filled(16, 0));
      expect(d.decrypt(vCipherA, vCounterA), isNot(vPlainA));
    });
  });

  group('key material', () {
    test('a bare 16-byte key is its own CTR key and cannot be installed', () {
      final m = BeeKeyMaterial.fromBytes(vKey)!;
      expect(m.ctrKey, vKey);
      expect(m.isToken, isFalse);
      expect(m.isInstallable, isFalse);
    });

    test('a 108-byte token gives bytes 12 to 27 as the key and can be installed', () {
      final m = BeeKeyMaterial.fromBytes(vToken)!;
      expect(m.ctrKey, vKey);
      expect(m.isInstallable, isTrue);
      expect(m.bytes.length, beeTokenLength);
    });

    test('a pasted 0xC018 frame has its 18 C0 prefix dropped', () {
      final m = BeeKeyMaterial.fromBytes([0x18, 0xC0, ...vToken])!;
      expect(m.bytes, vToken);
    });

    test('hex with spacing, colons or 0x prefixes parses', () {
      final hex = beeHex(vKey);
      expect(BeeKeyMaterial.parse(hex)!.ctrKey, vKey);
      expect(BeeKeyMaterial.parse(hex.toUpperCase())!.ctrKey, vKey);
      final spaced = [for (var i = 0; i < hex.length; i += 2) hex.substring(i, i + 2)].join(' ');
      expect(BeeKeyMaterial.parse(spaced)!.ctrKey, vKey);
      final colons = [for (var i = 0; i < hex.length; i += 2) '0x${hex.substring(i, i + 2)}'].join(', ');
      expect(BeeKeyMaterial.parse(colons)!.ctrKey, vKey);
    });

    test('base64 parses', () {
      final b64 = base64Encode(vToken);
      expect(BeeKeyMaterial.parse(b64)!.bytes, vToken);
    });

    test('only 16-byte keys and 108-byte tokens are accepted', () {
      expect(BeeKeyMaterial.fromBytes(List<int>.filled(15, 1)), isNull);
      expect(BeeKeyMaterial.fromBytes(List<int>.filled(20, 1)), isNull);
      expect(BeeKeyMaterial.fromBytes(List<int>.filled(28, 1)), isNull);
      expect(BeeKeyMaterial.fromBytes(List<int>.filled(64, 1)), isNull);
      expect(BeeKeyMaterial.fromBytes(List<int>.filled(107, 1)), isNull);
      expect(BeeKeyMaterial.fromBytes(List<int>.filled(109, 1)), isNull);
      expect(BeeKeyMaterial.parse(''), isNull);
      expect(BeeKeyMaterial.parse('abc'), isNull);
    });
  });

  group('device match', () {
    test('a token is bound only to the bracelet it names', () {
      final m = BeeKeyMaterial.fromBytes(vToken)!;
      expect(m.deviceIdHex, '0102030405060708');
      expect(m.isBoundTo('0102030405060708'), isTrue);
      expect(m.isBoundTo('0102030405060708'.toUpperCase()), isTrue);
      expect(m.isBoundTo('0807060504030201'), isFalse);
      expect(m.isForAnotherBracelet('0807060504030201'), isTrue);
      expect(m.isForAnotherBracelet('0102030405060708'), isFalse);
    });

    test('a bare key is bound to no bracelet, and names no other one', () {
      final m = BeeKeyMaterial.fromBytes(vKey)!;
      expect(m.isBoundTo('0102030405060708'), isFalse);
      expect(m.isForAnotherBracelet('0102030405060708'), isFalse);
    });
  });

  group('control messages', () {
    test('OK reply carries the echoed command and its payload', () {
      final m = BeeControlMessage.parse([0x00, 0x80, 0x19, 0xC0, ...vNonce, 0xEE])!;
      expect(m.answers, beeCmdGetSessionNonce);
      expect(beeParseSessionNonce(m.payload), vNonce);
    });

    test('secure IDs reply gives device id and sealed flag', () {
      final m = BeeControlMessage.parse([0x00, 0x80, 0x1B, 0xC0, 1, 2, 3, 4, 5, 6, 7, 8, 1])!;
      final ids = BeeSecureIds.parse(m.payload)!;
      expect(ids.deviceIdHex, '0102030405060708');
      expect(ids.isSealed, isTrue);
      expect(BeeSecureIds.parse([1, 2, 3]), isNull);
    });

    test('0x8004 is key already set, 0x8002 is a failure', () {
      expect(BeeControlMessage.parse([0x04, 0x80])!.isKeyAlreadySet, isTrue);
      expect(BeeControlMessage.parse([0x02, 0x80])!.isFailure, isTrue);
      expect(BeeControlMessage.parse([0x18, 0xC0])!.answers, beeCmdSetEncryptionKey);
    });

    test('device state codec byte', () {
      expect(beeParseDeviceStateCodec([1, 1]), BeeCodec.aac);
      expect(beeParseDeviceStateCodec([1, 0]), BeeCodec.opus);
    });
  });

  group('ADTS reassembly', () {
    test('real audio loses no frames: every frame comes out once the next confirms it', () {
      final d = BeeAudioDecryptor(vKey);
      final asm = BeeAdtsAssembler();
      final frames = <List<int>>[];
      for (final p in vStreamPackets) {
        frames.addAll(asm.append(d.decryptPacket(p, vNonce)!));
      }
      // The last frame waits for the next frame's header. In a live stream the
      // next packet supplies it; here a bare sync flushes the held frame, and
      // the full stream comes out in order with none dropped.
      expect(frames, vStreamFrames.sublist(0, vStreamFrames.length - 1));
      frames.addAll(asm.append(const [0xFF, 0xF1]));
      expect(frames, vStreamFrames);
    });

    test('a frame at the buffer tail is held until the next header confirms it', () {
      final asm = BeeAdtsAssembler();
      // One whole, valid frame and nothing after it: the next sync is not here
      // yet, so the frame is held rather than emitted on faith.
      expect(asm.append(vStreamFrames[0]), isEmpty);
      expect(asm.framesFound, 0);
      // The next frame arrives; its sync confirms the held frame, which now
      // comes out while the new one waits its turn.
      expect(asm.append(vStreamFrames[1]), [vStreamFrames[0]]);
      expect(asm.framesFound, 1);
    });

    test('a long wrong-key stream never yields a trusted frame', () {
      final asm = BeeAdtsAssembler();
      // A wrong key decrypts to noise: headers that look valid on their own but
      // never chain into the next one. Each round lands a valid-looking frame at
      // the buffer tail (the old code emitted it on faith), then bytes that are
      // not the following sync. Hundreds of rounds must still trust nothing.
      for (var i = 0; i < 500; i++) {
        asm.append(vStreamFrames[0]);
        asm.append(const [0x00, 0x00, 0x00]);
      }
      expect(asm.framesFound, 0);
    });

    test('a false sync word does not stall the stream', () {
      // A header-like 0xFFF1 whose length field runs to the 8191-byte maximum,
      // then two real frames. The assembler skips the bad header at once
      // instead of buffering kilobytes waiting for it.
      final asm = BeeAdtsAssembler();
      final bogus = [0xFF, 0xF1, 0x60, 0x43, 0xFF, 0xFF, 0xFC, 0x00];
      final out = asm.append([...bogus, ...vStreamFrames[0], ...vStreamFrames[1], ...vStreamFrames[0]]);
      expect(out.take(2).toList(), [vStreamFrames[0], vStreamFrames[1]]);
    });

    test('a header with an impossible length is skipped', () {
      final asm = BeeAdtsAssembler();
      // Length 3, shorter than the header itself.
      final tiny = [0xFF, 0xF1, 0x60, 0x40, 0x00, 0x7F, 0xFC];
      final out = asm.append([...tiny, ...vStreamFrames[0], ...vStreamFrames[1]]);
      expect(out.first, vStreamFrames[0]);
    });
  });

  group('BeeDeviceConnection encrypted path', () {
    test('decrypts notifications into ADTS frames', () {
      final conn = BeeDeviceConnection(
        BtDevice(id: 'test-bee-device', name: 'Bee Test', type: DeviceType.bee, rssi: -40),
        _NullTransport(),
      );
      conn.debugSetEncryptedSession(vKey, vNonce);
      final frames = <List<int>>[];
      for (final p in vStreamPackets) {
        frames.addAll(conn.processAudioPackets(p));
      }
      // Each frame is released once the next one's header confirms it, so the
      // final frame of this fixed stream is still held; the whole-stream,
      // nothing-dropped case is covered in the ADTS reassembly group.
      expect(frames, vStreamFrames.sublist(0, vStreamFrames.length - 1));
    });

    BeeDeviceConnection nullConnection() => BeeDeviceConnection(
          BtDevice(id: 'test-bee-device', name: 'Bee Test', type: DeviceType.bee, rssi: -40),
          _NullTransport(),
        );
    BeeEncryptionStatus? nullStatus() => BeeDeviceConnection.encryptionStatus.value['test-bee-device'];

    test('a stream that starts mid-frame is not called a wrong key', () {
      BeeDeviceConnection.encryptionStatus.value = const {};
      final conn = nullConnection();
      conn.debugSetEncryptedSession(vKey, vNonce);
      // The second packet starts inside a frame, as a packet after a reconnect can.
      for (final p in vStreamPackets.skip(1)) {
        conn.processAudioPackets(p);
      }
      expect(nullStatus(), isNot(BeeEncryptionStatus.keyDoesNotDecrypt));
    });

    test('audio with no whole frame is called a wrong key', () {
      BeeDeviceConnection.encryptionStatus.value = const {};
      final conn = nullConnection();
      conn.debugSetEncryptedSession(vKey, vNonce);
      // Ciphertext that wasn't made with this key decrypts to noise.
      final packets = [
        for (var seq = 0; seq < 40; seq++) [0, 0, 0, seq, for (var j = 0; j < 200; j++) (seq * 31 + j * 7) & 0xFF],
      ];
      var bytes = 0;
      for (final p in packets) {
        expect(nullStatus(), isNull, reason: 'called wrong after only $bytes bytes');
        conn.processAudioPackets(p);
        bytes += p.length - 4;
        if (bytes >= BeeDeviceConnection.keyCheckBytes) break;
      }
      expect(nullStatus(), BeeEncryptionStatus.keyDoesNotDecrypt);
    });

    test('an invalid key gives no audio, then the right key recovers on its own', () {
      BeeDeviceConnection.encryptionStatus.value = const {};
      final conn = nullConnection();
      // Wrong key: the real stream's ciphertext decrypts to noise, so no whole
      // AAC frame comes out. The user hears nothing (decode no audio), and once
      // enough has passed the status says the key is invalid, which is what the
      // settings page then shows.
      conn.debugSetEncryptedSession(List<int>.filled(16, 0x99), vNonce);
      final wrongKeyFrames = <List<int>>[];
      var bytes = 0;
      for (final p in vStreamPackets) {
        wrongKeyFrames.addAll(conn.processAudioPackets(p));
        bytes += p.length - 4;
      }
      expect(wrongKeyFrames, isEmpty, reason: 'a wrong key must yield no audio');
      // Feed noise until the key-check threshold so the status settles.
      for (var seq = 0; bytes < BeeDeviceConnection.keyCheckBytes; seq++) {
        conn.processAudioPackets([0, 0, 0, seq, for (var j = 0; j < 200; j++) (seq * 31 + j * 7) & 0xFF]);
        bytes += 200;
      }
      expect(nullStatus(), BeeEncryptionStatus.keyDoesNotDecrypt);

      // Entering the right key recovers without a reconnect: frames flow again
      // and the status goes back to ready on the first whole frame.
      conn.debugSetEncryptedSession(vKey, vNonce);
      final rightKeyFrames = <List<int>>[];
      for (final p in vStreamPackets) {
        rightKeyFrames.addAll(conn.processAudioPackets(p));
      }
      // Frames flow again (the last awaits the next header, as above) and the
      // status returns to ready on the first whole frame.
      expect(rightKeyFrames, vStreamFrames.sublist(0, vStreamFrames.length - 1));
      expect(nullStatus(), BeeEncryptionStatus.ready);
    });

    test('a long wrong-key stream with a false frame at each packet end never goes ready', () {
      BeeDeviceConnection.encryptionStatus.value = const {};
      final conn = nullConnection();
      final wrongKey = List<int>.filled(16, 0x5A);
      conn.debugSetEncryptedSession(wrongKey, vNonce);
      // CTR is symmetric: encrypting a chosen plaintext with this same wrong key
      // makes a packet that decrypts, under the wrong key, back to that
      // plaintext. Each packet is filler that never carries a sync byte and ends
      // in a valid-looking ADTS frame sitting exactly at the packet tail, and no
      // packet starts on a sync. That is the worst case for the old tail hole:
      // the frame was taken as proof and flipped the status to ready.
      final enc = BeeAudioDecryptor(wrongKey);
      final frame = vStreamFrames[0];
      var bytes = 0;
      for (var seq = 0; bytes < BeeDeviceConnection.keyCheckBytes + frame.length; seq++) {
        final filler = [for (var j = 0; j < 120; j++) (seq * 37 + j * 13 + 1) & 0xFE]; // even, so never 0xFF
        final plain = [...filler, ...frame];
        final cipher = enc.decrypt(plain, beeCounterBlock(vNonce, seq)!);
        conn.processAudioPackets([(seq >> 24) & 0xFF, (seq >> 16) & 0xFF, (seq >> 8) & 0xFF, seq & 0xFF, ...cipher]);
        expect(nullStatus(), isNot(BeeEncryptionStatus.ready), reason: 'went ready on a false tail frame');
        bytes += plain.length;
      }
      expect(nullStatus(), BeeEncryptionStatus.keyDoesNotDecrypt);
    });

    test('late fetch cannot restore a forgotten key or report status', () async {
      const id = 'pending-bee';
      final backend = InMemoryBeeSecureBackend();
      BeeKeyStore.backendForTesting = backend;
      final pending = Completer<BeeKeyFetchResult>();
      final fetch = BeeDeviceConnection.storeFetchedKey(id, '0102030405060708', pending.future);
      await BeeDeviceConnection.forget(id);
      final before = BeeDeviceConnection.encryptionStatus.value;
      pending.complete(BeeKeyFetchResult(Uint8List.fromList(vToken), 'test'));
      try {
        await fetch;
      } on BeeCloudException catch (e) {
        expect(e.reason, BeeFetchFailure.notConnected);
      }
      expect(backend.values, isEmpty);
      expect(BeeKeyStore.hasKeyCached(id), isFalse);
      expect(BeeDeviceConnection.encryptionStatus.value, same(before));
    });

    test('forgetting a bracelet drops its key, status and secure id', () async {
      BeeKeyStore.backendForTesting = InMemoryBeeSecureBackend();
      const id = 'forget-bee';
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vToken)!);
      BeeDeviceConnection.encryptionStatus.value = {id: BeeEncryptionStatus.ready, 'other': BeeEncryptionStatus.ready};
      BeeDeviceConnection.secureDeviceIds.value = {id: '0102030405060708', 'other': '0807060504030201'};

      await BeeDeviceConnection.forget(id);

      expect(await BeeKeyStore.load(id), isNull);
      expect(BeeKeyStore.hasKeyCached(id), isFalse);
      expect(BeeDeviceConnection.encryptionStatus.value, {'other': BeeEncryptionStatus.ready});
      expect(BeeDeviceConnection.secureDeviceIds.value, {'other': '0807060504030201'});
    });

    test('forget clears the key even when it was never loaded this launch', () async {
      const coldId = 'cold-bee';
      // A key saved on a previous launch, with the in-memory cache cold: nothing
      // has called warmUp/load/save for it this launch, so hasKeyCached is false.
      final backend = InMemoryBeeSecureBackend();
      backend.values[BeeKeyStore.storageKeyFor(coldId)] = BeeKeyMaterial.fromBytes(vToken)!.hex;
      BeeKeyStore.backendForTesting = backend;
      expect(BeeKeyStore.hasKeyCached(coldId), isFalse);

      await BeeDeviceConnection.forget(coldId);

      expect(backend.values.containsKey(BeeKeyStore.storageKeyFor(coldId)), isFalse);
      expect(await BeeKeyStore.load(coldId), isNull);
    });
  });

  group('handshake', () {
    const id = 'hs-bee';
    late _FakeBeeTransport transport;
    late BeeDeviceConnection conn;

    Future<bool> run(String firmware) => conn.debugFinishSetup(firmware);
    BeeEncryptionStatus? status() => BeeDeviceConnection.encryptionStatus.value[id];
    List<List<int>> feed(Iterable<List<int>> packets) => [for (final p in packets) ...conn.processAudioPackets(p)];

    void connectTo(_FakeBeeTransport t) {
      transport = t;
      conn = BeeDeviceConnection(BtDevice(id: id, name: 'Bee', type: DeviceType.bee, rssi: -40), t);
      t.emit(DeviceTransportState.connected);
    }

    setUp(() {
      BeeKeyStore.backendForTesting = InMemoryBeeSecureBackend();
      BeeDeviceConnection.encryptionStatus.value = const {};
    });

    test('installs the token on an unsealed bracelet, then subscribes', () async {
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vToken)!);
      connectTo(_FakeBeeTransport(sealed: false));
      expect(await run('0.6.1'), isTrue);
      expect(transport.writes, _handshakeCommands);
      expect(transport.installedToken, vToken);
      // Not ready until audio has decoded.
      expect(status(), BeeEncryptionStatus.awaitingAudio);
      expect(conn.isEncryptedStream, isTrue);
      expect(transport.audioSubscriptions, 1);
      // The last frame is held until the next header confirms it, so a fixed
      // stream delivers all but it; the status still reaches ready on a frame.
      expect(feed(vStreamPackets), vStreamFrames.sublist(0, vStreamFrames.length - 1));
      expect(status(), BeeEncryptionStatus.ready);
    });

    test('reuses the key a sealed bracelet already has', () async {
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vToken)!);
      connectTo(_FakeBeeTransport(sealed: true));
      expect(await run('0.6.1'), isTrue);
      expect(transport.writes, [beeCmdGetSecureIds, beeCmdGetSessionNonce, beeCmdGetDeviceState]);
      expect(status(), BeeEncryptionStatus.awaitingAudio);
      // Last frame held until the next header, so a fixed stream ends one short.
      expect(feed(vStreamPackets), vStreamFrames.sublist(0, vStreamFrames.length - 1));
      expect(status(), BeeEncryptionStatus.ready);
    });

    test('a right bare key on a sealed bracelet is ready only once its audio decodes', () async {
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vKey)!);
      connectTo(_FakeBeeTransport(sealed: true));
      expect(await run('0.6.1'), isTrue);
      expect(transport.writes, [beeCmdGetSecureIds, beeCmdGetSessionNonce, beeCmdGetDeviceState]);
      expect(transport.installedToken, isNull);
      expect(status(), BeeEncryptionStatus.awaitingAudio);
      expect(transport.audioSubscriptions, 1);
      // Last frame held until the next header, so a fixed stream ends one short.
      expect(feed(vStreamPackets), vStreamFrames.sublist(0, vStreamFrames.length - 1));
      expect(status(), BeeEncryptionStatus.ready);
    });

    test('a wrong bare key on a sealed bracelet reaches keyDoesNotDecrypt, never ready', () async {
      final seen = <BeeEncryptionStatus>[];
      void record() {
        final s = BeeDeviceConnection.encryptionStatus.value[id];
        if (s != null) seen.add(s);
      }

      BeeDeviceConnection.encryptionStatus.addListener(record);
      addTearDown(() => BeeDeviceConnection.encryptionStatus.removeListener(record));
      final wrongKey = [for (var i = 0; i < 16; i++) 0xA0 + i];
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(wrongKey)!);
      connectTo(_FakeBeeTransport(sealed: true));
      expect(await run('0.6.1'), isTrue);
      expect(status(), BeeEncryptionStatus.awaitingAudio);
      // The bracelet's real audio (made with vKey), well past keyCheckBytes.
      final d = BeeAudioDecryptor(vKey);
      final plain = [for (var i = 0; i < 150; i++) ...vStreamFrames[i % vStreamFrames.length]];
      final packets = <List<int>>[];
      for (var seq = 0, off = 0; off < plain.length; seq++, off += 160) {
        final chunk = plain.sublist(off, off + 160 > plain.length ? plain.length : off + 160);
        final header = [0, 0, (seq >> 8) & 0xFF, seq & 0xFF];
        packets.add([...header, ...d.decrypt(chunk, beeCounterBlock(vNonce, seq)!)]);
      }
      expect(plain.length, greaterThan(BeeDeviceConnection.keyCheckBytes));
      expect(feed(packets), isEmpty);
      expect(status(), BeeEncryptionStatus.keyDoesNotDecrypt);
      expect(seen, isNot(contains(BeeEncryptionStatus.ready)));
    });

    test('never installs another bracelet\'s token', () async {
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vToken)!);
      connectTo(_FakeBeeTransport(sealed: false, secureId: const [9, 9, 9, 9, 9, 9, 9, 9]));
      expect(await run('0.6.1'), isTrue);
      expect(transport.writes, [beeCmdGetSecureIds]);
      expect(transport.installedToken, isNull);
      expect(status(), BeeEncryptionStatus.wrongDevice);
      expect(BeeDeviceConnection.secureDeviceIds.value[id], '0909090909090909');
      // Still subscribes, so the bracelet doesn't hold audio back.
      expect(transport.audioSubscriptions, 1);
    });

    test('a sealed bracelet with no key reports sealedNoKey', () async {
      connectTo(_FakeBeeTransport(sealed: true));
      expect(await run('0.6.1'), isTrue);
      expect(transport.writes, [beeCmdGetSecureIds]);
      expect(status(), BeeEncryptionStatus.sealedNoKey);
    });

    test('unknown firmware waits for a plain frame before verifying capture', () async {
      connectTo(_FakeBeeTransport(sealed: true, secureId: const []));
      expect(await run(''), isTrue);
      expect(transport.writes, [beeCmdGetSecureIds]);
      expect(BeeDeviceConnection.beeCaptureVerified(status()), isFalse);
      // One frame may be noise from an encrypted bracelet: the next header confirms it.
      expect(conn.processAudioPackets([0, 0, ...vStreamFrames.first]), isEmpty);
      expect(BeeDeviceConnection.beeCaptureVerified(status()), isFalse);
      expect(conn.processAudioPackets([0, 0, ...vStreamFrames[1]]), [vStreamFrames.first]);
      expect(BeeDeviceConnection.beeCaptureVerified(status()), isTrue);
      expect(conn.isEncryptedStream, isFalse);
      expect(transport.audioSubscriptions, 1);
    });

    test('a bare key cannot be installed on an unsealed bracelet', () async {
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vKey)!);
      connectTo(_FakeBeeTransport(sealed: false));
      expect(await run('0.6.1'), isTrue);
      expect(transport.writes, [beeCmdGetSecureIds]);
      expect(status(), BeeEncryptionStatus.needsFullToken);
    });

    test('a link that drops mid-handshake sends nothing more and does not subscribe', () async {
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vToken)!);
      connectTo(_FakeBeeTransport(sealed: false, dropOn: beeCmdGetSecureIds));
      expect(await run('0.6.1'), isFalse);
      expect(transport.writes, [beeCmdGetSecureIds]);
      expect(transport.installedToken, isNull);
      expect(transport.audioSubscriptions, 0);
    });

    test('a handshake past the overall deadline is called failed, subscribes audio and stops', () {
      fakeAsync((async) {
        BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vToken)!);
        async.flushMicrotasks();
        connectTo(_FakeBeeTransport(sealed: false, slowWrites: {beeCmdGetSecureIds: const Duration(seconds: 25)}));
        bool? subscribed;
        run('0.6.1').then((s) => subscribed = s);
        async.elapse(BeeDeviceConnection.setupDeadline - const Duration(seconds: 1));
        expect(subscribed, isNull, reason: 'gave up before the deadline');
        async.elapse(const Duration(seconds: 2));
        expect(subscribed, isTrue);
        expect(status(), BeeEncryptionStatus.setupFailed);
        expect(transport.audioSubscriptions, 1);
        // The stalled write finally lands and its reply comes back: the abandoned run stops there.
        async.elapse(const Duration(seconds: 30));
        expect(transport.writes, [beeCmdGetSecureIds]);
        expect(transport.installedToken, isNull);
        expect(status(), BeeEncryptionStatus.setupFailed);
        expect(conn.isEncryptedStream, isFalse);
      });
    });

    group('a connected Bee that sends nothing readable', () {
      // [firmware] '' is a bracelet that never reported its version and may send plain AAC.
      void waitingFor(String firmware, void Function(FakeAsync async) body) => fakeAsync((async) {
            BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vToken)!);
            async.flushMicrotasks();
            connectTo(_FakeBeeTransport(
                sealed: true, secureId: firmware.isEmpty ? const [] : const [1, 2, 3, 4, 5, 6, 7, 8]));
            run(firmware);
            async.flushMicrotasks();
            expect(status(), BeeEncryptionStatus.awaitingAudio);
            body(async);
          });
      const almost = Duration(seconds: 119);
      const past = Duration(seconds: 2);

      for (final firmware in ['0.6.1', '']) {
        final name = firmware.isEmpty ? 'unknown firmware' : 'a set key';
        test('reads as no audio after two minutes and stays so ($name)', () {
          waitingFor(firmware, (async) {
            async.elapse(almost);
            expect(BeeDeviceConnection.beeCaptureActionRequired(status()), isFalse);
            async.elapse(past);
            expect(status(), BeeEncryptionStatus.noAudio);
            expect(BeeDeviceConnection.beeCaptureActionRequired(status()), isTrue);
            expect(BeeDeviceConnection.beeCaptureVerified(status()), isFalse);
            async.elapse(const Duration(hours: 1));
            expect(status(), BeeEncryptionStatus.noAudio);
          });
        });

        test('the first readable frame ends it without a reconnect ($name)', () {
          waitingFor(firmware, (async) {
            async.elapse(almost + past);
            final frames = firmware.isEmpty
                ? conn.processAudioPackets([0, 0, ...vStreamFrames.first, ...vStreamFrames[1]])
                : feed(vStreamPackets);
            expect(frames.first, vStreamFrames.first);
            expect(BeeDeviceConnection.beeCaptureVerified(status()), isTrue);
          });
        });
      }

      test('one readable frame settles it: a quiet room after that is never called no audio', () {
        waitingFor('0.6.1', (async) {
          async.elapse(almost);
          feed(vStreamPackets);
          async.elapse(const Duration(hours: 1));
          expect(status(), BeeEncryptionStatus.ready);
        });
      });

      test('a lost link ends the wait, and the next link gets its own two minutes', () {
        waitingFor('0.6.1', (async) {
          async.elapse(almost);
          transport.emit(DeviceTransportState.disconnected);
          async.elapse(const Duration(minutes: 5));
          expect(status(), isNot(BeeEncryptionStatus.noAudio));
          transport.emit(DeviceTransportState.connected);
          async.elapse(almost);
          expect(status(), BeeEncryptionStatus.awaitingAudio);
          async.elapse(past);
          expect(status(), BeeEncryptionStatus.noAudio);
        });
      });
    });

    test('a reconnect during the handshake stops the old run and starts a new one', () async {
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vToken)!);
      final t = _FakeBeeTransport(sealed: false, dropOn: beeCmdGetSecureIds);
      connectTo(t);
      final result = run('0.6.1');
      // The link comes back before the old handshake's reply would have arrived.
      t.emit(DeviceTransportState.connected);
      expect(await result, isFalse);
      await pumpEventQueue();
      // The old run sent nothing more; the reconnect re-queried the firmware
      // version, then the new link got its own GetSecureIds.
      expect(t.writes, [beeCmdGetSecureIds, beeCmdGetFirmwareVersion, beeCmdGetSecureIds]);
      expect(t.installedToken, isNull);
      expect(t.audioSubscriptions, 0);
    });

    test('a link that drops and returns after the handshake runs it again with the new nonce', () async {
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vToken)!);
      connectTo(_FakeBeeTransport(sealed: false));
      expect(await run('0.6.1'), isTrue);
      expect(transport.writes, _handshakeCommands);
      expect(transport.audioSubscriptions, 1);

      // A native auto-reconnect: the bracelet hands out a new session nonce.
      const nonce2 = [0xb1, 0xb2, 0xb3, 0xb4, 0xb5, 0xb6, 0xb7, 0xb8, 0xb9, 0xba, 0xbb, 0xbc];
      transport.emit(DeviceTransportState.disconnected);
      // Audio that arrives while the link is down is dropped, not decrypted with the old nonce.
      expect(conn.processAudioPackets(vStreamPackets.first), isEmpty);
      transport.nonce = nonce2;
      transport.emit(DeviceTransportState.connected);
      await pumpEventQueue();

      // The reconnect re-queries the firmware version before the handshake, so a
      // firmware change between link-ups can flip the encrypted/plain path.
      expect(transport.writes, [..._handshakeCommands, beeCmdGetFirmwareVersion, ..._handshakeCommands]);
      expect(transport.audioSubscriptions, 1);
      // A new session: not ready again until its audio decodes.
      expect(status(), BeeEncryptionStatus.awaitingAudio);

      // The same audio, encrypted under the new nonce (CTR is symmetric, so
      // decrypting the plaintext with nonce2 gives nonce2's ciphertext).
      final d = BeeAudioDecryptor(vKey);
      final packets = [
        for (final p in vStreamPackets)
          [
            ...p.sublist(0, 4),
            ...d.decryptPacket([...p.sublist(0, 4), ...d.decryptPacket(p, vNonce)!], nonce2)!
          ],
      ];
      // Last frame held until the next header, so a fixed stream ends one short.
      expect(feed(packets), vStreamFrames.sublist(0, vStreamFrames.length - 1));
      expect(status(), BeeEncryptionStatus.ready);
    });

    test('a firmware downgrade between link-ups moves the bracelet to the plain path', () async {
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vToken)!);
      final t = _FakeBeeTransport(sealed: false);
      connectTo(t);
      expect(await run('0.6.1'), isTrue);
      expect(conn.isEncryptedStream, isTrue);
      expect(status(), BeeEncryptionStatus.awaitingAudio);

      // The bracelet comes back on pre-encryption firmware (a downgrade). The
      // reconnect re-queries the version, takes the plain path and clears the
      // encrypted flag, so plain AAC is not dropped waiting for a decryptor.
      t.firmware = const [0, 5, 0]; // 0.5.0
      t.emit(DeviceTransportState.disconnected);
      t.emit(DeviceTransportState.connected);
      await pumpEventQueue();

      expect(conn.isEncryptedStream, isFalse);
      expect(status(), isNull);
    });

    test('a forced reconnect through connect() runs one handshake, not two', () async {
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vKey)!);
      final t = _FakeBeeTransport(sealed: true, upOnConnect: true);
      transport = t;
      conn = BeeDeviceConnection(BtDevice(id: id, name: 'Bee', type: DeviceType.bee, rssi: -40), t);
      await conn.connect();
      expect(t.writes.where((c) => c == beeCmdGetSessionNonce), hasLength(1));

      // The link drops and a saved device's reconnect calls connect() again on
      // this object; the link comes up inside that call.
      t.emit(DeviceTransportState.disconnected);
      t.writes.clear();
      await conn.connect();
      await pumpEventQueue();
      expect(t.writes.where((c) => c == beeCmdGetSecureIds), hasLength(1));
      expect(t.writes.where((c) => c == beeCmdGetSessionNonce), hasLength(1));
      expect(status(), BeeEncryptionStatus.awaitingAudio);
      // Last frame held until the next header, so a fixed stream ends one short.
      expect(feed(vStreamPackets), vStreamFrames.sublist(0, vStreamFrames.length - 1));
      expect(status(), BeeEncryptionStatus.ready);
    }, timeout: const Timeout(Duration(seconds: 60)));

    test('firmware before 0.6.1 skips the handshake', () async {
      connectTo(_FakeBeeTransport(sealed: false));
      expect(await run('0.6.0'), isTrue);
      expect(transport.writes, isEmpty);
      expect(conn.isEncryptedStream, isFalse);
      expect(status(), isNull);
      expect(transport.audioSubscriptions, 1);
    });

    test('installKeyOnLiveLink installs a freshly saved key over the live link, no reconnect', () async {
      // Connect with no key: an unsealed bracelet installs nothing and waits.
      connectTo(_FakeBeeTransport(sealed: false));
      expect(await run('0.6.1'), isTrue);
      expect(transport.installedToken, isNull);
      expect(status(), BeeEncryptionStatus.needsFullToken);
      expect(transport.audioSubscriptions, 1);

      // The user fetches a key: it is saved, then installed on the live link.
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vToken)!);
      await conn.installKeyOnLiveLink();

      // Installed over the existing link: the token went in and audio is awaited.
      // The link was never dropped, so there is no second audio subscription.
      expect(transport.installedToken, vToken);
      expect(status(), BeeEncryptionStatus.awaitingAudio);
      expect(transport.audioSubscriptions, 1);
      // Last frame held until the next header, so a fixed stream ends one short.
      expect(feed(vStreamPackets), vStreamFrames.sublist(0, vStreamFrames.length - 1));
      expect(status(), BeeEncryptionStatus.ready);
    });

    test('installKeyOnLiveLink does nothing when the link is down, leaving the next connect to install', () async {
      await BeeKeyStore.save(id, BeeKeyMaterial.fromBytes(vToken)!);
      final t = _FakeBeeTransport(sealed: false);
      transport = t;
      conn = BeeDeviceConnection(BtDevice(id: id, name: 'Bee', type: DeviceType.bee, rssi: -40), t);
      t.emit(DeviceTransportState.disconnected);

      await conn.installKeyOnLiveLink();

      // No handshake ran and nothing was installed: a down link is left for the
      // next connect to install the saved key, so the band is never stranded.
      expect(t.writes, isEmpty);
      expect(t.installedToken, isNull);
      expect(status(), isNull);
      expect(t.audioSubscriptions, 0);
    });
  });

  group('firmware gate', () {
    test('0.6.1+ is unsupported only until that bracelet has a key', () async {
      final backend = InMemoryBeeSecureBackend();
      BeeKeyStore.backendForTesting = backend;
      final dev = BtDevice(id: 'x', name: 'Bee', type: DeviceType.bee, rssi: -40).copyWith(firmwareRevision: '0.6.19');
      final other =
          BtDevice(id: 'y', name: 'Bee', type: DeviceType.bee, rssi: -40).copyWith(firmwareRevision: '0.6.19');
      expect(dev.isBeeFirmwareUnsupported, isTrue);
      await BeeKeyStore.save('x', BeeKeyMaterial.fromBytes(vToken)!);
      expect(dev.isBeeFirmwareUnsupported, isFalse);
      // A key for one bracelet doesn't clear the warning for another.
      expect(other.isBeeFirmwareUnsupported, isTrue);
      expect((await BeeKeyStore.load('x'))!.bytes, vToken);
      expect(await BeeKeyStore.load('y'), isNull);
      await BeeKeyStore.clear('x');
      expect(dev.isBeeFirmwareUnsupported, isTrue);
    });

    test('version threshold', () {
      expect(beeFirmwareUsesEncryption('0.6.0'), isFalse);
      expect(beeFirmwareUsesEncryption('0.6.1'), isTrue);
      expect(beeFirmwareUsesEncryption('0.7.0'), isTrue);
      expect(beeFirmwareUsesEncryption(''), isNull);
    });
  });
}
