import 'package:flutter/services.dart';
import 'package:omi/utils/logger.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/utils/debugging/crashlytics_manager.dart';

import '../support/crashlytics_recorder.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('the Talker observer reports the provider code without exception text', () async {
    final recorder = await installCrashlyticsRecorder();
    Logger.instance.talker
        .handle(PlatformException(code: 'unavailable', message: 'private phrase'), StackTrace.current);
    await Future<void>.delayed(Duration.zero);

    final payload = recorder.recordErrors.single.arguments as Map;
    expect(payload['exception'], 'PlatformException: unavailable');
    expect(payload.toString(), isNot(contains('private phrase')));
  });

  test('crash reports identify an account without profile fields', () async {
    final recorder = await installCrashlyticsRecorder();
    CrashlyticsManager.instance.identifyUser('fixture-uid');
    await Future<void>.delayed(Duration.zero);

    expect(recorder.calls.map((call) => call.method), ['Crashlytics#setUserIdentifier']);
    expect(recorder.calls.single.arguments, {'identifier': 'fixture-uid'});
  });

  test('startup clears the profile fields an earlier version stored before anything can be reported', () async {
    final recorder = await installCrashlyticsRecorder();
    await CrashlyticsManager.init();

    expect(recorder.calls.take(2).map((call) => (call.method, call.arguments['key'], call.arguments['value'])), [
      ('Crashlytics#setCustomKey', 'user_email', ''),
      ('Crashlytics#setCustomKey', 'user_name', ''),
    ]);
  });

  test('an error written to the on-device log is not reported a second time', () async {
    final recorder = await installCrashlyticsRecorder();
    Logger.instance.talker.error('StateError', null, StackTrace.current);
    await Future<void>.delayed(Duration.zero);

    expect(recorder.recordErrors, isEmpty);
  });
}
