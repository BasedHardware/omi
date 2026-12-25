import 'dart:typed_data';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/ble_device_source.dart';

void main() {
  late BleDeviceSource source;

  setUp(() {
    source = BleDeviceSource(
      codec: BleAudioCodec.opus,
      deviceId: 'test-device',
      deviceModel: 'Omi',
    );
  });

  test('a reused producer buffer keeps every burst frame (INV-CAP-1)', () {
    final producer = Uint8List(83);
    final kept = <List<int>>[];
    final keys = <FrameSyncKey>[];
    for (var i = 0; i < 100; i++) {
      producer[0] = i & 0xff;
      producer[1] = (i >> 8) & 0xff;
      producer[2] = i & 0xff;
      for (var b = 3; b < producer.length; b++) {
        producer[b] = (i + b) & 0xff;
      }
      final owned = BleDeviceSource.ownPacket(producer);
      final frame = BleDeviceSource.frameFor(owned);
      expect(frame, isNotNull);
      kept.add(frame!.payload);
      keys.add(frame.syncKey);
    }
    producer.fillRange(0, producer.length, 255);

    expect(kept, hasLength(100));
    for (var i = 0; i < 100; i++) {
      expect(kept[i], [for (var b = 3; b < 83; b++) (i + b) & 0xff]);
      expect(keys[i], FrameSyncKey([i & 0xff, (i >> 8) & 0xff, i & 0xff]));
      expect(kept[i], isA<Uint8List>());
    }
  });

  test('owned Uint8List payload is a view, not a second copy', () {
    final owned = BleDeviceSource.ownPacket([0x10, 0x20, 0x30, 0xAA, 0xBB, 0xCC]);
    final frame = BleDeviceSource.frameFor(owned)!;
    final payload = frame.payload as Uint8List;
    final socket = BleDeviceSource.headerless(owned) as Uint8List;

    // Dart 3.13's ByteBuffer wrapper is not identical across views of one
    // region. A write through the owned packet is the alias check.
    expect(payload.offsetInBytes, owned.offsetInBytes + BleDeviceSource.headerSize);
    expect(payload.lengthInBytes, 3);
    owned[BleDeviceSource.headerSize] = 0x11;
    expect(payload, [0x11, 0xBB, 0xCC]);
    expect(socket.offsetInBytes, payload.offsetInBytes);
    owned[BleDeviceSource.headerSize + 1] = 0x22;
    expect(socket, [0x11, 0x22, 0xCC]);
    expect(identical(payload, socket), isFalse);
  });

  test('a plain List is detached from the producer buffer', () {
    final raw = [0x01, 0x02, 0x03, 0x10, 0x20, 0x30];
    final frames = source.processBytes(raw);
    raw.fillRange(0, raw.length, 9);

    expect(frames.single.payload, [0x10, 0x20, 0x30]);
    expect(frames.single.syncKey, FrameSyncKey([0x01, 0x02, 0x03]));
    expect(source.getSocketPayload([0x01, 0x02, 0x03, 0x10, 0x20, 0x30]), [0x10, 0x20, 0x30]);
  });

  test('mutating the owned header does not change the sync key', () {
    final owned = BleDeviceSource.ownPacket([9, 8, 7, 1, 2]);
    final frame = BleDeviceSource.frameFor(owned)!;
    owned[0] = 0;
    owned[1] = 0;
    owned[2] = 0;

    expect(frame.syncKey.bytes, [9, 8, 7]);
    expect(frame.payload, [1, 2]);
  });

  test('header-only packets produce no frame and no audio bytes', () {
    expect(BleDeviceSource.frameFor(Uint8List.fromList([1, 2, 3])), isNull);
    expect(source.processBytes([1, 2, 3]), isEmpty);
    expect(source.getSocketPayload(Uint8List.fromList([1, 2, 3])), isEmpty);
    expect(BleDeviceSource.headerless(const [1, 2]), isEmpty);
  });

  test('a 100-packet burst creates no timers', () {
    fakeAsync((async) {
      final raw = Uint8List(40);
      for (var i = 0; i < 100; i++) {
        raw[0] = i & 0xff;
        raw[2] = 1;
        raw[3] = i & 0xff;
        final frame = source.processBytes(BleDeviceSource.ownPacket(raw)).single;
        expect(frame.payload.first, i & 0xff);
      }
      expect(async.pendingTimers, isEmpty);
    });
  });
}
