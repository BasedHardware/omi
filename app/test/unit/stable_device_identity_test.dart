import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/client_device_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/home_fixture_env.dart';

Future<String> launch(String identifier) =>
    PlatformManager.loadDeviceIdHash(readIdentifier: () => Future.value(identifier));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() => SharedPreferences.setMockInitialValues({}));

  // First: main.dart starts platform services before SharedPreferencesUtil.init, which no earlier
  // test may have run. Without it the saved identity used to read empty on every launch.
  test('boot reads the saved identity before SharedPreferencesUtil.init', () async {
    Env.init(HomeFixtureEnv());
    SharedPreferences.setMockInitialValues({'deviceIdHash': 'aaaa1111', 'deviceIdHashPinned': true});
    PackageInfo.setMockInitialValues(
        appName: 'Omi', packageName: 'omi', version: '1', buildNumber: '1', buildSignature: '');
    expect(SharedPreferencesUtil.rawPreferences, isNull);

    await PlatformManager.initializeServices();

    expect(PlatformManager.instance.deviceIdHash, 'aaaa1111');
    expect(ClientDeviceService.instance.deviceIdHash, 'aaaa1111');
  });

  test('an identifier that changes under the installed app keeps the identity', () async {
    final first = await launch('app-store-vendor-id');
    expect(await launch('side-loaded-vendor-id'), first);
    await SharedPreferencesUtil.init();
    expect(SharedPreferencesUtil().deviceIdHash, first, reason: 'native uploaders read this key');
  });

  test('the first launch of a pinning build keeps what the previous build sent, not an older saved value', () async {
    SharedPreferences.setMockInitialValues({'deviceIdHash': 'aaaa1111'});
    final sent = await launch('current-vendor-id');
    expect(sent, isNot('aaaa1111'));
    expect(await launch('later-vendor-id'), sent);
  });

  for (final (name, reset) in [
    ('Sign Out', clearPreferencesForSignOut),
    ('Use a Different Account', () => SharedPreferencesUtil().clear()),
  ]) {
    test('$name keeps the identity its waiting recordings began with', () async {
      final before = await launch('vendor-id');
      await SharedPreferencesUtil.init();
      await SharedPreferencesUtil().saveString('uid', 'user-a');
      await reset();
      expect(SharedPreferencesUtil().uid, isEmpty);
      expect(await launch('changed-vendor-id'), before);
    });
  }

  test('a missing or failing identifier is never pinned', () async {
    await launch('');
    await PlatformManager.loadDeviceIdHash(readIdentifier: () => Future.error(StateError('no plugin')));
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getKeys(), isEmpty);

    final real = await launch('vendor-id');
    expect(await launch(''), real);
  });
}
