import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/sockets/transcription_service.dart';

void main() {
  setUpAll(() {
    Env.init(_TestEnvFields());
  });

  Uri uriFor({required bool customSttMode}) {
    final service = TranscriptSegmentSocketService.create(
      16000,
      BleAudioCodec.opus,
      'en',
      customSttMode: customSttMode,
    );
    final url = (service.socket as PureSocket).url;
    expect(url, isNot(contains('api.omi.me')));
    return Uri.parse(url);
  }

  test('customSttMode omits stt_service even when transcriptionModel is parakeet', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().transcriptionModel = 'parakeet';
    expect(SharedPreferencesUtil().transcriptionModel, 'parakeet');

    final direct = uriFor(customSttMode: true);
    expect(direct.queryParameters['custom_stt'], 'enabled');
    expect(direct.queryParameters.containsKey('stt_service'), isFalse);

    final secondary = CustomSttTranscriptSegmentSocketService.create(16000, BleAudioCodec.opus, 'en');
    final secondaryUri = Uri.parse((secondary.socket as PureSocket).url);
    expect(secondaryUri.queryParameters['custom_stt'], 'enabled');
    expect(secondaryUri.queryParameters.containsKey('stt_service'), isFalse);
  });

  test('non-custom socket still forwards configured stt_service', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().transcriptionModel = 'parakeet';

    final parakeetUri = uriFor(customSttMode: false);
    expect(parakeetUri.queryParameters['stt_service'], 'parakeet');
    expect(parakeetUri.queryParameters.containsKey('custom_stt'), isFalse);

    SharedPreferencesUtil().transcriptionModel = 'soniox';
    final sonioxUri = uriFor(customSttMode: false);
    expect(sonioxUri.queryParameters['stt_service'], 'soniox');
  });
}

class _TestEnvFields implements EnvFields {
  @override
  String? get apiBaseUrl => 'https://api.example.test/';

  @override
  String? get googleClientId => null;

  @override
  String? get googleClientSecret => null;

  @override
  String? get intercomAndroidApiKey => null;

  @override
  String? get intercomAppId => null;

  @override
  String? get intercomIOSApiKey => null;

  @override
  String? get posthogApiKey => null;

  @override
  bool? get useAuthCustomToken => false;

  @override
  bool? get useWebAuth => false;
}
