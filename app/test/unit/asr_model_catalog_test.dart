import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/on_device/asr_model_catalog.dart';

void main() {
  const big = AsrDevice(androidSdk: 36, arm64: true, ramMiB: 7600);
  const small = AsrDevice(androidSdk: 36, arm64: true, ramMiB: 3700);
  AsrChoice choose(String language, {String picked = asrModelAuto, AsrDevice device = big}) =>
      chooseAsrModel(language: normalizeAsrLanguage(language), picked: picked, device: device);

  test('an unknown SDK cannot select Sherpa, including an explicit model pick', () {
    const device = AsrDevice(androidSdk: null, arm64: true, ramMiB: 7600);
    expect(pickableAsrModels(device), isEmpty);
    for (final pick in [asrModelAuto, ...AsrModelId.values.map((id) => id.name)]) {
      expect(choose('en', device: device, picked: pick).spec, isNull);
    }
  });

  test('Android 17 picks the same models as Android 16', () {
    const android17 = AsrDevice(androidSdk: 37, arm64: true, ramMiB: 7600);
    expect(pickableAsrModels(android17), pickableAsrModels(big));
    for (final language in ['en', 'ja', 'hi']) {
      expect(choose(language, device: android17), choose(language));
    }
  });

  group('automatic choice by transcription language', () {
    test('the 25 Parakeet v3 languages use Parakeet', () {
      expect(parakeetV3Languages, hasLength(25));
      for (final code in parakeetV3Languages) {
        final choice = choose(code);
        expect(choice.spec!.id, AsrModelId.parakeetV3, reason: code);
        expect(choice.reason, AsrChoiceReason.auto);
      }
    });

    test('Chinese, Cantonese, Japanese and Korean use SenseVoice', () {
      for (final code in ['zh', 'zh-CN', 'zh-TW', 'zh-HK', 'yue', 'ja', 'ko']) {
        expect(choose(code).spec!.id, AsrModelId.senseVoice, reason: code);
      }
      expect(normalizeAsrLanguage('zh-HK'), 'yue');
    });

    test('every other language falls back to Whisper small', () {
      for (final code in ['hi', 'ar', 'tr', 'vi', 'th', 'id', 'he', 'sw']) {
        expect(choose(code).spec!.id, AsrModelId.whisperSmall, reason: code);
      }
    });

    test('multi or empty uses the phone locale', () {
      expect(normalizeAsrLanguage('multi', deviceLocale: 'de_DE'), 'de');
      expect(normalizeAsrLanguage('', deviceLocale: 'ja_JP'), 'ja');
      expect(normalizeAsrLanguage('multi'), '');
      expect(choose('').spec!.id, AsrModelId.whisperSmall);
    });

    test('legacy codes map to model codes', () {
      expect(normalizeAsrLanguage('iw'), 'he');
      expect(normalizeAsrLanguage('nb-NO'), 'no');
      expect(normalizeAsrLanguage('jv'), 'jw');
      expect(normalizeAsrLanguage('EN-us'), 'en');
    });
  });

  group('memory and ABI gate', () {
    test('a phone under the 6 GB class gets Whisper base instead of the large models', () {
      for (final code in ['en', 'de', 'hi']) {
        final choice = choose(code, device: small);
        expect(choice.spec!.id, AsrModelId.whisperBase, reason: code);
        expect(choice.reason, AsrChoiceReason.lowMemory);
      }
    });

    test('SenseVoice still runs on a small phone', () {
      final choice = choose('ja', device: small);
      expect(choice.spec!.id, AsrModelId.senseVoice);
      expect(choice.reason, AsrChoiceReason.auto);
    });

    test('unknown memory is treated as small', () {
      expect(choose('en', device: const AsrDevice(androidSdk: 36, arm64: true, ramMiB: null)).spec!.id,
          AsrModelId.whisperBase);
    });

    test('threshold sits between 4 GB and 6 GB phones', () {
      expect(const AsrDevice(androidSdk: 36, arm64: true, ramMiB: 3900).runsLargeModels, isFalse);
      expect(const AsrDevice(androidSdk: 36, arm64: true, ramMiB: 5300).runsLargeModels, isTrue);
    });

    test('non-arm64 has no model', () {
      final choice = choose('en', device: const AsrDevice(androidSdk: 36, arm64: false, ramMiB: 8000));
      expect(choice.spec, isNull);
      expect(choice.reason, AsrChoiceReason.unsupportedDevice);
      expect(pickableAsrModels(const AsrDevice(androidSdk: 36, arm64: false, ramMiB: 8000)), isEmpty);
    });
  });

  group('picked model', () {
    test('a picked model wins over the language', () {
      final choice = choose('en', picked: AsrModelId.whisperSmall.name);
      expect(choice.spec!.id, AsrModelId.whisperSmall);
      expect(choice.reason, AsrChoiceReason.picked);
    });

    test('a picked large model on a small phone falls back to Whisper base', () {
      final choice = choose('en', picked: AsrModelId.parakeetV3.name, device: small);
      expect(choice.spec!.id, AsrModelId.whisperBase);
      expect(choice.reason, AsrChoiceReason.lowMemory);
    });

    test('an unknown stored value is Auto', () {
      expect(choose('en', picked: 'gone').spec!.id, AsrModelId.parakeetV3);
    });

    test('small phones may pick only the small models', () {
      expect(pickableAsrModels(small).map((m) => m.id), [AsrModelId.senseVoice, AsrModelId.whisperBase]);
      expect(pickableAsrModels(big).map((m) => m.id), AsrModelId.values);
    });
  });

  group('catalog', () {
    test('downloads are pinned to a revision under the one base URL', () {
      for (final spec in asrModels) {
        expect(spec.revision, matches(RegExp(r'^[0-9a-f]{40}$')));
        for (final file in spec.files) {
          expect(file.sha256, matches(RegExp(r'^[0-9a-f]{64}$')));
          expect(spec.urlFor(file).toString(), '$asrModelBaseUrl/${spec.repo}/resolve/${spec.revision}/${file.name}');
        }
      }
    });

    test('sizes match the published files', () {
      int mib(AsrModelId id) => (asrModelSpec(id).sizeBytes / (1024 * 1024)).round();
      expect(mib(AsrModelId.parakeetV3), 640);
      expect(mib(AsrModelId.senseVoice), 226);
      expect(mib(AsrModelId.whisperSmall), 358);
      expect(mib(AsrModelId.whisperBase), 153);
    });

    test('language hints', () {
      expect(senseVoiceLanguageHint('yue'), 'yue');
      expect(senseVoiceLanguageHint('de'), 'auto');
      expect(whisperLanguageHint('hi'), 'hi');
      expect(whisperLanguageHint('yue'), '');
      expect(whisperLanguageHint(''), '');
    });
  });
}
