import 'package:fake_async/fake_async.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/providers/phone_call_provider.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const calls = MethodChannel('com.omi/phone_calls');
  const events = MethodChannel('com.omi/phone_calls/events');

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    messenger.setMockMethodCallHandler(calls, (_) async => null);
    messenger.setMockMethodCallHandler(events, (_) async => null);
  });

  for (final logout in [true, false]) {
    test('${logout ? "logout" : "dispose"} cancels the ended call reset and invalidates the session', () {
      fakeAsync((time) {
        final provider = PhoneCallProvider.forTesting();
        var notifications = 0;
        provider.addListener(() => notifications++);
        final generation = provider.sessionGenerationForTesting;
        provider.endCall();
        time.flushMicrotasks();
        expect(provider.callState, PhoneCallState.ended);
        final reset = time.pendingTimers.singleWhere((timer) => timer.duration == const Duration(seconds: 2));
        if (logout) {
          provider.clearUserData();
        } else {
          provider.dispose();
        }
        expect(reset.isActive, isFalse);
        expect(provider.sessionGenerationForTesting, generation + 1);
        final before = notifications;
        time.elapse(const Duration(seconds: 3));
        expect(provider.callState, PhoneCallState.idle);
        expect(notifications, before);
        if (logout) provider.dispose();
      });
    });
  }
}
