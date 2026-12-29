// The app hears an Apple Watch from its start, before any Watch is linked. In a file of its own, as the app listens
// only once per run.
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/transports/watch_transport.dart';

void main() {
  test('the app hears a recording begin before a Watch is linked', () async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({'uid': 'reader'});
    await SharedPreferencesUtil.init();
    Future<void> says(String method, [List<Object?>? args]) {
      ui.channelBuffers.push('dev.flutter.pigeon.omi_pigeon.WatchRecorderFlutterAPI.$method',
          WatchRecorderFlutterAPI.pigeonChannelCodec.encodeMessage(args), (_) {});
      return Future<void>.delayed(const Duration(milliseconds: 20));
    }

    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    try {
      DeviceService().start();
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
    await says('onRecordingStarted');
    SharedPreferencesUtil().uid = 'next';

    final heard = <List<int>>[];
    WatchTransport().getCharacteristicStream('watch-audio-service', 'watch-audio-data').listen(heard.add);
    await says('onAudioChunk', [Uint8List(8), 40, false, 16000.0]);
    expect(heard, isEmpty);

    await says('onRecordingStarted');
    await says('onAudioChunk', [Uint8List(8), 0, false, 16000.0]);
    expect(heard, hasLength(1), reason: 'the recording that began now');
  });
}
