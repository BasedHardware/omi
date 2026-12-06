import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/env/env.dart';
import 'package:omi/utils/analytics/intercom.dart';

/// What `IntercomManager.updateUser` hands the Intercom SDK. The app sends the stored email and
/// name on every signed-in launch, so a returning user's support conversation says who they are.
/// The SDK writes "" as a real value, so a missing email or name must go as null, never as "".

class _Env implements EnvFields {
  @override
  String? get posthogApiKey => null;
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';
  @override
  String? get intercomAppId => 'test-app';
  @override
  String? get intercomIOSApiKey => null;
  @override
  String? get intercomAndroidApiKey => null;
  @override
  String? get googleClientId => null;
  @override
  String? get googleClientSecret => null;
  @override
  bool? get useWebAuth => false;
  @override
  bool? get useAuthCustomToken => false;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('maido.io/intercom');
  final calls = <MethodCall>[];

  setUpAll(() => Env.init(_Env()));

  setUp(() {
    calls.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return null;
    });
  });

  tearDown(() {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
  });

  Map<Object?, Object?> sent() => calls.singleWhere((c) => c.method == 'updateUser').arguments as Map;

  test('sends the email, name and uid it is given', () async {
    await IntercomManager.instance.updateUser('ada@example.com', 'Ada Lovelace', 'uid-1');

    expect(sent()['email'], 'ada@example.com');
    expect(sent()['name'], 'Ada Lovelace');
    expect(sent()['userId'], 'uid-1');
  });

  test('a missing email or name goes as null, so it cannot erase what Intercom already has', () async {
    await IntercomManager.instance.updateUser('', '', 'uid-1');

    expect(sent()['email'], isNull);
    expect(sent()['name'], isNull);
    expect(sent()['userId'], 'uid-1');
  });
}
