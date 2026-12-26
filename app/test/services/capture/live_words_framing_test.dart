import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/live_preview/vendor_live_words.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

class _Device extends BtDevice {
  _Device(DeviceType type) : super(id: 'test', name: type.name, type: type, rssi: -40);

  @override
  Future<BtDevice> getDeviceInfo(DeviceConnection? conn) async => this;
}

void main() {
  for (final type in [
    DeviceType.omi,
    DeviceType.fieldy,
    DeviceType.plaud,
    DeviceType.limitless,
    DeviceType.appleWatch,
    DeviceType.raybanMeta,
  ]) {
    test('live words sends one intact audio packet from ${type.name} across End and reconnect', () async {
      final directory = await Directory.systemTemp.createTemp('live_words_framing_');
      final watch = type == DeviceType.appleWatch;
      final codec = watch || type == DeviceType.raybanMeta ? BleAudioCodec.pcm16 : BleAudioCodec.opusFS320;
      final world = await CaptureReplayWorld.boot(tempDir: directory, pendantCodec: codec);
      addTearDown(() async {
        await world.dispose();
        directory.deleteSync(recursive: true);
      });
      final link = world.deviceConnection = ScriptedDeviceConnection();
      final device = _Device(type);
      await world.controller.streamDeviceRecording(device: device);
      await world.settle();

      final sockets = <ScriptedPureSocket>[];
      var clock = DateTime.utc(2026);
      final vendor = VendorLiveWords(
        now: () => clock,
        onLines: (_) {},
        baseUrl: () => 'ws://local/',
        uid: () => 'test',
        connect: (_) {
          sockets.add(ScriptedPureSocket());
          return sockets.last;
        },
      )..setState(capturing: true, inFront: true);
      addTearDown(vendor.dispose);
      world.controller
          .addCaptureFrameListener((frame) => vendor.onCaptureFrame(frame, world.controller.pendantTapCodec));
      final packet = codec == BleAudioCodec.pcm16
          ? List<int>.generate(640, (i) => i & 0xff)
          : [0xb8, 2, 3, ...List<int>.filled(type == DeviceType.plaud ? 77 : 37, 7)];
      final raw = [
        if (type == DeviceType.omi) ...[42, 0, 0],
        if (watch) ...[0, 0, 0],
        ...packet,
      ];
      link.emitRawAudio(raw);
      await pumpEventQueue();
      vendor.markEnd(clock);
      clock = clock.add(const Duration(milliseconds: 20));
      sockets.single.emitClose(VendorLiveWords.closeIdle);
      link.emitRawAudio(raw);
      await pumpEventQueue();

      expect(sockets, hasLength(2));
      expect(sockets.first.wire, ['<binary>', '{"type":"end"}']);
      expect(sockets.first.sentBinary.single, packet);
      expect(sockets.last.sentBinary.single, packet);
    });
  }
}
