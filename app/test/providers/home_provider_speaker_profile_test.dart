import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// The analytics attribute write looks up keys.
class _NoKeys implements EnvFields {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() => Env.init(_NoKeys()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  for (final (name, read) in <(String, Future<bool?> Function())>[
    ('no answer', () async => null),
    ('a throw', () async => throw Exception('offline')),
  ]) {
    test('$name is not stored as an enrolment', () async {
      final provider = HomeProvider()..speakerProfileStatus = read;
      addTearDown(provider.dispose);

      await provider.setupHasSpeakerProfile();

      expect(provider.speakerProfileKnown, isFalse);
      expect(provider.isLoading, isFalse);
      expect(SharedPreferencesUtil().hasSpeakerProfile, isFalse);
    });

    test('$name preserves an existing enrolled value', () async {
      SharedPreferencesUtil().hasSpeakerProfile = true;
      final provider = HomeProvider()..speakerProfileStatus = read;
      addTearDown(provider.dispose);

      await provider.setupHasSpeakerProfile();

      expect(provider.speakerProfileKnown, isFalse);
      expect(provider.isLoading, isFalse);
      expect(SharedPreferencesUtil().hasSpeakerProfile, isTrue);
    });
  }

  for (final enrolled in [false, true]) {
    test('a server answer of $enrolled is stored', () async {
      SharedPreferencesUtil().hasSpeakerProfile = !enrolled;
      final provider = HomeProvider()..speakerProfileStatus = () async => enrolled;
      addTearDown(provider.dispose);

      await provider.setupHasSpeakerProfile();

      expect(provider.speakerProfileKnown, isTrue);
      expect(provider.hasSpeakerProfile, enrolled);
      expect(provider.isLoading, isFalse);
      expect(SharedPreferencesUtil().hasSpeakerProfile, enrolled);
    });
  }
}
