import 'package:flutter_test/flutter_test.dart';
import 'package:omi/utils/debugging/crashlytics_manager.dart';

import '../support/crashlytics_recorder.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('crash reports identify an account without profile fields', () async {
    final recorder = await installCrashlyticsRecorder();
    CrashlyticsManager.instance.identifyUser('fixture-uid');
    await Future<void>.delayed(Duration.zero);

    expect(recorder.calls.map((call) => call.method), ['Crashlytics#setUserIdentifier']);
    expect(recorder.calls.single.arguments, {'identifier': 'fixture-uid'});
  });
}
