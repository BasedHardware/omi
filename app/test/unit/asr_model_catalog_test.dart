import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/on_device/asr_model_catalog.dart';

void main() {
  const big = AsrDevice(androidSdk: 36, arm64: true, ramMiB: 7600);
  const small = AsrDevice(androidSdk: 36, arm64: true, ramMiB: 3700);
  AsrChoice choose(String language, {String picked = asrModelAuto, AsrDevice device = big}) =>
      chooseAsrModel(language: normalizeAsrLanguage(language), picked: picked, device: device);

  test('Parakeet on compatible large phones including Android 17', () {
    const threshold = AsrDevice(androidSdk: 37, arm64: true, ramMiB: 4608);
    expect(parakeetV3Languages, hasLength(25));
    for (final code in parakeetV3Languages) {
      final spec = choose(code, device: threshold).spec!;
      expect(spec.id, AsrModelId.parakeetV3);
      expect((spec.sizeBytes / 1048576).round(), 640);
      expect(spec.urlFor(spec.files.first).path, contains('/csukuangfj/'));
    }
    expect(pickableAsrModels(big, 'en').map((s) => s.id), [AsrModelId.parakeetV3, AsrModelId.tinyAsr]);
    expect(choose('ja', picked: 'parakeetV3').spec!.id, AsrModelId.tinyAsr);
    expect(choose('en', picked: 'gone').spec!.id, AsrModelId.parakeetV3);
  });

  test('TinyASR covers small, unknown RAM and ONNX-incompatible arm64 phones', () {
    for (final device in [
      const AsrDevice(androidSdk: 36, arm64: true, ramMiB: 4607),
      const AsrDevice(androidSdk: 36, arm64: true, ramMiB: null),
      const AsrDevice(androidSdk: 37, arm64: true, ramMiB: 8192, onnxCompatible: false),
    ]) {
      for (final code in ['en', 'de', 'ja', 'ar', 'hi', 'vi', 'ko', 'he', 'zh', 'yue']) {
        expect(choose(code, device: device, picked: 'parakeetV3').spec!.id, AsrModelId.tinyAsr);
      }
      expect(pickableAsrModels(device, 'en').single.id, AsrModelId.tinyAsr);
    }
    expect(choose('xx').reason, AsrChoiceReason.unsupportedLanguage);
    expect(choose('').spec, isNull);
    expect(choose('en', device: small).reason, AsrChoiceReason.lowMemory);
  });

  test('previously supported languages without Telegram packs keep a local decoder', () {
    const unsafe = AsrDevice(androidSdk: 37, arm64: true, ramMiB: 8192, onnxCompatible: false);
    for (final code in ['ca', 'tl', 'fil-PH', 'sw', 'mt']) {
      final spec = choose(code, device: small, picked: 'whisperSmall').spec!;
      expect(spec.id, AsrModelId.whisperTiny);
      expect(spec.files, hasLength(3));
      expect(spec.urlFor(spec.files.first).path, contains('/sherpa-onnx-whisper-tiny/resolve/'));
      expect(choose(code, device: unsafe).spec, isNull);
      expect(pickableAsrModels(unsafe, code), isEmpty);
      expect(pickableAsrModels(small, normalizeAsrLanguage(code)).single, same(spec));
      for (final language in spec.languages) {
        expect(tinyAsrPack(language), isNull);
      }
    }
    expect(choose('mt').spec!.id, AsrModelId.parakeetV3);
    expect(choose('ja', picked: 'whisperTiny').spec!.id, AsrModelId.tinyAsr);
  });

  test('no ABI or SDK bypass even with a pick', () {
    for (final device in [
      const AsrDevice(androidSdk: 36, arm64: false, ramMiB: 8000),
      const AsrDevice(androidSdk: null, arm64: true, ramMiB: 8000),
    ]) {
      expect(pickableAsrModels(device, 'en'), isEmpty);
      for (final id in AsrModelId.values) {
        expect(choose('en', picked: id.name, device: device).spec, isNull);
      }
    }
  });

  test('one pinned pack for each decoder code, distinct storage across packs', () {
    expect(tinyAsrPacks, hasLength(37));
    final codes = <String>{};
    final dirs = <String>{};
    for (final spec in tinyAsrPacks) {
      expect(dirs.add(spec.directoryName), isTrue);
      final file = spec.files.single;
      expect(
          spec.urlFor(file).toString(),
          matches(RegExp(
              r'^https://huggingface\.co/TelegramMessenger/TinyASR/resolve/[a-f0-9]{40}/models/[a-z-]+\.tzf\.gz$')));
      for (final f in [file, file.unpacked!]) {
        expect(f.sha256, matches(RegExp(r'^[a-f0-9]{64}$')));
        expect(f.sizeBytes, greaterThan(0));
      }
      for (final code in spec.languages) {
        expect(codes.add(code), isTrue, reason: code);
        expect(choose(code, device: small).spec, same(spec), reason: code);
      }
    }
    expect(codes, isNot(contains('multi')));
    expect(codes, isNot(contains('')));
  });

  test('aliases, scripts and multi use an explicit decoder language', () {
    expect(normalizeAsrLanguage('multi', deviceLocale: 'de_DE'), 'de');
    expect(normalizeAsrLanguage('', deviceLocale: 'ja_JP'), 'ja');
    expect(normalizeAsrLanguage('multi'), '');
    for (final pair in {
      'zh-TW': 'zh-Hant',
      'zh-HK': 'yue',
      'zh-CN': 'zh-Hans',
      'iw': 'he',
      'nb-NO': 'no-Bokmål',
      'nn': 'no-Nynorsk',
      'ckb': 'ku-Sorani',
      'ku': 'ku-Kurmanji',
      'sr-Latn': 'sr_latn',
      'uz-Cyrl': 'uz-Cyrl',
      'EN-us': 'en'
    }.entries) {
      expect(normalizeAsrLanguage(pair.key), pair.value);
    }
  });

  test('legacy picks migrate to TinyASR even where Auto prefers Parakeet', () {
    for (final pick in ['whisperBase', 'whisperSmall', 'senseVoice', 'tinyAsr']) {
      expect(choose('en', picked: pick).spec!.id, AsrModelId.tinyAsr);
      expect(choose('en', picked: pick).reason, AsrChoiceReason.picked);
    }
  });
}
