// Whose transcription choice and keys are stored, from the end of one account's sign-in to the next.
import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/pages/settings/transcription/stt_language.dart';
import 'package:omi/services/capture/phone_transcription_choice.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'package:omi/services/freemium_transcription_service.dart';
import 'package:omi/services/on_device/on_device_settings.dart';

final _phone = CustomSttConfig.fromJson(const CustomSttConfig(
  provider: SttProvider.onDeviceWhisper,
  language: 'en',
  model: 'tiny',
  url: '/models/ggml-tiny.bin',
  identity: SttModeResolver.freemiumOnDeviceId,
  sendRawAudioToOmi: false,
).toJson());
const _own = CustomSttConfig(
  provider: SttProvider.deepgramLive,
  apiKey: 'first-key',
  url: 'wss://first.example/listen',
  headers: {'Authorization': 'first-key'},
  sendRawAudioToOmi: false,
);
const _choiceKeys = [
  'customSttConfig',
  'sttConfig_deepgramLive',
  'sttLanguageOverride_deepgramLive',
  'paywallOnDeviceSttConfigId',
  'phoneModelOnWifiPending',
  'transcriptionModel3',
  OnDeviceSettingsStore.enabledKey,
  OnDeviceSettingsStore.saveLiveHoursKey,
];

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late _Store store;
  SharedPreferencesUtil prefs() => SharedPreferencesUtil();
  Future<void> settle() => pumpEventQueue();

  /// What a relaunch finds: only what reached storage.
  Future<void> relaunch() async {
    SharedPreferences.resetStatic();
    await SharedPreferencesUtil.init();
  }

  Future<void> signIn(String uid, {CustomSttConfig? choice}) async {
    final config = choice ?? _phone;
    prefs().uid = uid;
    await prefs().saveCustomSttConfig(config);
    await prefs().saveConfigForProvider(SttProvider.deepgramLive, _own);
    prefs().paywallOnDeviceSttConfigId = config.sttConfigId;
    await prefs().saveBool('phoneModelOnWifiPending', true);
    await prefs().saveString('transcriptionModel3', 'parakeet');
    await SttLanguage.setOverridden(SttProvider.deepgramLive, true);
    await OnDeviceSettingsStore().save(const OnDeviceSettings(enabled: true, saveLiveHours: true));
  }

  Future<void> expire() async {
    prefs().clearUserDisplayCache();
    await settle();
  }

  SttModeDecision firstRecording() => SttModeResolver(onDeviceConfigBuilder: () => _phone).resolve(
        flagEnabled: true,
        persistedCustomStt: prefs().customSttConfig,
        allowance: null,
        readiness: FreemiumReadiness.ready,
        codec: BleAudioCodec.opus,
      );

  Iterable<String> storedChoice() =>
      store.data.keys.map((key) => key.replaceFirst('flutter.', '')).where(_choiceKeys.contains);

  setUp(() async {
    store = _Store();
    SharedPreferences.resetStatic();
    SharedPreferencesStorePlatform.instance = store;
    await SharedPreferencesUtil.init();
  });

  test('after the session expires nobody reads the keys, and an own provider has nothing to connect with', () async {
    await signIn('first', choice: _own);
    await expire();
    for (final restarted in [false, true]) {
      if (restarted) await relaunch();
      final config = prefs().customSttConfig;
      expect(config.provider, SttProvider.deepgramLive);
      expect(config.sendRawAudioToOmi, isFalse);
      expect([config.apiKey, config.url, config.headers], everyElement(isNull), reason: 'relaunched: $restarted');
      expect(config.toJson().toString(), isNot(contains('first')));
      expect(prefs().getConfigForProvider(SttProvider.deepgramLive), isNull);
    }
  });

  test('a recording still being closed when the session expires stays on this phone', () async {
    await signIn('first');
    final revision = prefs().sttRevision;
    await expire();
    expect(prefs().customSttConfig.toJson(), _phone.toJson());
    expect(prefs().onDeviceSttSelected, isTrue);
    expect(prefs().sttRevision, revision);
  });

  test('nobody can change the choice while its owner is signed out', () async {
    await signIn('first');
    await expire();
    await expectLater(prefs().saveCustomSttConfig(CustomSttConfig.defaultConfig), throwsStateError);
    prefs().uid = 'first';
    expect(prefs().customSttConfig.sttConfigId, _phone.sttConfigId);
  });

  test('a saved uid opens nothing while nobody is signed in, until the same person is back', () async {
    await signIn('first', choice: _own);
    prefs().closeTranscriptionChoice();
    expect(prefs().ownsTranscriptionChoice, isFalse);
    expect(prefs().uid, 'first');
    final config = prefs().customSttConfig;
    expect(config.provider, SttProvider.deepgramLive);
    expect([config.apiKey, config.url, config.headers], everyElement(isNull));
    expect(prefs().getConfigForProvider(SttProvider.deepgramLive), isNull);
    expect(await prefs().saveConfigForProvider(SttProvider.deepgramLive, _phone), isFalse);
    await expectLater(prefs().saveCustomSttConfig(_phone), throwsStateError);

    expect(prefs().admitTranscriptionOwner('first'), isNull);
    expect(prefs().ownsTranscriptionChoice, isTrue);
    expect(prefs().customSttConfig.apiKey, 'first-key');
    expect(prefs().getConfigForProvider(SttProvider.deepgramLive)?.apiKey, 'first-key');
  });

  test('a phone choice closed with its uid still saved is there for its owner and gone for another account', () async {
    await signIn('first');
    prefs().closeTranscriptionChoice();
    expect(prefs().customSttConfig.toJson(), _phone.toJson());
    prefs().uid = 'first';
    expect(firstRecording().transcribesOnPhone, isTrue);
    expect(PhoneTranscriptionChoice.isPinned(prefs()), isTrue);

    prefs().closeTranscriptionChoice();
    expect(await prefs().admitTranscriptionOwner('second'), isTrue);
    prefs().uid = 'second';
    expect(firstRecording().transcribesOnPhone, isFalse);
    expect(storedChoice(), isEmpty);
  });

  test('an account signed out because the erasing failed does not pass the choice on either', () async {
    await signIn('first', choice: _own);
    await expire();
    store.kept = {'customSttConfig'};
    prefs().uid = 'second';
    await settle();
    prefs().closeTranscriptionChoice();
    expect(prefs().customSttConfig.sttConfigId, CustomSttConfig.defaultConfig.sttConfigId);
    store.kept = {};
    expect(await prefs().admitTranscriptionOwner('second'), isTrue);
  });

  group('a choice saved without an account', () {
    /// What a phone holds that does not know whose choice it is.
    Future<void> leave(CustomSttConfig choice) async {
      await signIn('first', choice: choice);
      store.data.remove('flutter.uid');
      await relaunch();
      prefs().closeTranscriptionChoice();
      expect(prefs().getConfigForProvider(SttProvider.deepgramLive), isNull);
      expect(prefs().customSttConfig.apiKey, isNull);
    }

    test('loses its keys and own provider before anybody starts', () async {
      await leave(_own);
      store.kept = {'customSttConfig'};
      expect(await prefs().admitTranscriptionOwner('second'), isFalse);
      await relaunch();
      store.kept = {};
      expect(await prefs().admitTranscriptionOwner('second'), isTrue);
      prefs().uid = 'second';
      expect(prefs().customSttConfig.sttConfigId, CustomSttConfig.defaultConfig.sttConfigId);
      expect(prefs().getConfigForProvider(SttProvider.deepgramLive), isNull);
      expect(prefs().ownsTranscriptionChoice, isTrue);
    });

    test('stays on this phone when that was chosen, without the keys', () async {
      await leave(_phone);
      expect(await prefs().admitTranscriptionOwner('first'), isTrue);
      prefs().uid = 'first';
      expect(firstRecording().transcribesOnPhone, isTrue);
      expect(PhoneTranscriptionChoice.isPinned(prefs()), isTrue);
      expect(OnDeviceSettingsStore().load().saveLiveHours, isTrue);
      expect(prefs().getConfigForProvider(SttProvider.deepgramLive), isNull);
    });
  });

  for (final restarted in [false, true]) {
    test('the same person returns to their choice for the first recording, relaunched: $restarted', () async {
      await signIn('first');
      await expire();
      if (restarted) await relaunch();
      expect(prefs().admitTranscriptionOwner('first'), isNull);
      prefs().uid = 'first';
      expect(firstRecording().transcribesOnPhone, isTrue);
      expect(PhoneTranscriptionChoice.isPinned(prefs()), isTrue);
      expect(prefs().getConfigForProvider(SttProvider.deepgramLive)?.apiKey, 'first-key');
      expect(OnDeviceSettingsStore().load().saveLiveHours, isTrue);
      await settle();
      expect(await prefs().saveCustomSttConfig(CustomSttConfig.defaultConfig), isTrue);
    });
  }

  for (final (name, before) in [
    ('after the session expired', expire),
    ('straight from one account to the other', () async {}),
    (
      'after a relaunch',
      () async {
        await expire();
        await relaunch();
      }
    ),
  ]) {
    test('another account finds nothing, $name', () async {
      await signIn('first');
      await before();
      store.hold = Completer<void>();
      final revision = prefs().sttRevision;
      prefs().uid = 'second';
      expect(prefs().sttRevision, greaterThan(revision));
      // Storage has not answered yet, and there is already nothing to read.
      expect(firstRecording().transcribesOnPhone, isFalse);
      expect(prefs().customSttConfig.sttConfigId, CustomSttConfig.defaultConfig.sttConfigId);
      expect(prefs().getConfigForProvider(SttProvider.deepgramLive), isNull);
      expect(prefs().paywallOnDeviceSttConfigId, isEmpty);
      expect(OnDeviceSettingsStore().load(), const OnDeviceSettings());
      final erased = prefs().admitTranscriptionOwner('second');
      expect(erased, isNotNull);
      store.hold!.complete();
      expect(await erased, isTrue);
      expect(storedChoice(), isEmpty);
      expect(prefs().admitTranscriptionOwner('second'), isNull);
      expect(await prefs().saveCustomSttConfig(_own), isTrue);
      expect(prefs().customSttConfig.apiKey, 'first-key');
    });
  }

  for (final throws in [false, true]) {
    test('what storage would not erase stays closed to the next account, storage throws: $throws', () async {
      await signIn('first', choice: _own);
      await expire();
      store
        ..kept = {'customSttConfig', 'sttConfig_deepgramLive'}
        ..throws = throws;
      final revision = prefs().sttRevision;
      expect(await prefs().admitTranscriptionOwner('second'), isFalse);
      expect(prefs().sttRevision, revision + 2, reason: 'emptied, then read back');
      prefs().uid = 'second';
      await settle();
      for (final restarted in [false, true]) {
        if (restarted) await relaunch();
        expect(prefs().customSttConfig.sttConfigId, CustomSttConfig.defaultConfig.sttConfigId);
        expect(prefs().getConfigForProvider(SttProvider.deepgramLive), isNull, reason: 'relaunched: $restarted');
        await expectLater(prefs().saveCustomSttConfig(_phone), throwsStateError);
        expect(await prefs().admitTranscriptionOwner('second'), isFalse);
      }
      store.kept = {};
      expect(await prefs().admitTranscriptionOwner('second'), isTrue);
      expect(storedChoice(), isEmpty);
    });
  }

  test('a second caller waits for the same erasing and hears that it failed', () async {
    await signIn('first');
    await expire();
    store
      ..kept = {'customSttConfig'}
      ..hold = Completer<void>();
    prefs().uid = 'second';
    final answers = Future.wait([
      prefs().admitTranscriptionOwner('second')!,
      prefs().admitTranscriptionOwner('second')!,
    ]);
    store.hold!.complete();
    expect(await answers, [false, false]);
  });

  test('signing out wipes the choice, and a refused wipe still stops the next account', () async {
    await signIn('first');
    await clearPreferencesForSignOut();
    expect(storedChoice(), isEmpty);
    expect(prefs().admitTranscriptionOwner('second'), isNull);

    await signIn('first', choice: _own);
    store.kept = {'customSttConfig'};
    await clearPreferencesForSignOut();
    await relaunch();
    expect(prefs().uid, isEmpty);
    expect(prefs().customSttConfig.apiKey, isNull);
    expect(await prefs().admitTranscriptionOwner('second'), isFalse);
    store.kept = {};
    expect(await prefs().admitTranscriptionOwner('second'), isTrue);
    expect(storedChoice(), isEmpty);
  });

  test('a first sign-in keeps what was chosen before it', () async {
    await prefs().saveCustomSttConfig(_phone);
    expect(prefs().admitTranscriptionOwner('first'), isNull);
    prefs().uid = 'first';
    expect(firstRecording().transcribesOnPhone, isTrue);
  });
}

/// Storage that can wait, refuse to remove a key, or fail while removing it.
class _Store extends SharedPreferencesStorePlatform {
  final Map<String, Object> data = {};
  Set<String> kept = {};
  bool throws = false;
  Completer<void>? hold;

  @override
  Future<Map<String, Object>> getAll() async => Map.of(data);

  @override
  Future<bool> setValue(String valueType, String key, Object value) async {
    data[key] = value;
    return true;
  }

  @override
  Future<bool> remove(String key) async {
    await hold?.future;
    if (kept.contains(key.replaceFirst('flutter.', ''))) {
      if (throws) throw StateError('storage unavailable');
      return false;
    }
    data.remove(key);
    return true;
  }

  @override
  Future<bool> clear() async {
    data.clear();
    return true;
  }
}
