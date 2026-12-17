import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/devices/saved_pendant_reconnect.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('accessory_migrated is a registered trigger and records without throwing', () {
    expect(SavedPendantReconnectObservedTrigger.values.map((t) => t.wireName), contains('accessory_migrated'));
    expect(() => recordSavedReconnect('accessory_migrated', 1, 'attempted', 0), returnsNormally);
  });

  test('an unknown trigger never throws on the reconnect path', () {
    expect(() => recordSavedReconnect('not_a_trigger', 1, 'connected', 0), returnsNormally);
  });
}
