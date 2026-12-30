import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/on_device/on_device_model.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(AppleOnDeviceModel.channel, null);
  });

  test('overlapping downloads start one native download and leave no status poll running', () async {
    final download = Completer<void>();
    var downloads = 0;
    var statusCalls = 0;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(AppleOnDeviceModel.channel, (call) async {
      switch (call.method) {
        case 'download':
          downloads++;
          await download.future;
          return null;
        case 'status':
          statusCalls++;
          return {'engine': 'parakeet_v2', 'phase': 'notDownloaded', 'progress': 0, 'sizeBytes': 100};
      }
      return null;
    });

    final model = AppleOnDeviceModel();
    // The phase is still notDownloaded for both taps: only a later status poll reports downloading.
    final first = model.download(wifiOnly: false);
    final second = model.download(wifiOnly: false);
    await second;
    await Future<void>.delayed(const Duration(milliseconds: 50));
    expect(downloads, 1, reason: 'a second tap must not start a second native download');

    download.complete();
    await first;

    final settled = statusCalls;
    await Future<void>.delayed(const Duration(milliseconds: 1200));
    expect(statusCalls, settled, reason: 'no 500 ms poll may outlive the download');

    // A finished download releases the guard, so a later download runs again.
    final again = model.download(wifiOnly: false);
    await again;
    expect(downloads, 2);
    model.dispose();
  });
}
