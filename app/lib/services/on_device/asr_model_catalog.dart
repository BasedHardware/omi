import 'package:flutter/foundation.dart';

part 'tiny_asr_packs.dart';

/// Parakeet's pinned sherpa-onnx repository owner.
const String asrModelBaseUrl = 'https://huggingface.co/csukuangfj';

/// Phones reporting less total memory than this run only the small models. A phone sold as 6 GB
/// reports roughly 5.2–5.7 GiB in `ActivityManager.MemoryInfo.totalMem` (the kernel and modem keep
/// the rest); a 4 GB phone reports at most about 3.8 GiB. 4.5 GiB separates the two classes.
/// Parakeet's encoder alone is 622 MiB.
const int asrLargeModelMinRamMiB = 4608;

enum AsrModelId { parakeetV3, tinyAsr, whisperTiny }

const retiredAsrModels = {'senseVoice', 'whisperSmall', 'whisperBase'};
String migrateAsrModel(String raw) => retiredAsrModels.contains(raw) ? AsrModelId.tinyAsr.name : raw;

/// Stored in [OnDeviceSettings.asrModel] when the reader has not picked a model.
const String asrModelAuto = 'auto';

@immutable
class AsrModelFile {
  const AsrModelFile(this.name, this.sizeBytes, this.sha256, {this.unpacked});
  final AsrModelFile? unpacked;
  final String name;
  final int sizeBytes;

  /// Lower-case hex SHA-256 of the file (the Hugging Face LFS object id for large files).
  final String sha256;
}

@immutable
class AsrModelSpec {
  const AsrModelSpec({
    required this.id,
    required this.engine,
    required this.displayName,
    required this.repo,
    required this.revision,
    required this.files,
    required this.languages,
    required this.needsLargeRam,
  });

  final AsrModelId id;

  /// Engine name recorded in `on_device:<engine>` and on-device provenance.
  final String engine;

  /// Product name; not translated.
  final String displayName;
  final String repo;

  /// Git commit of [repo]; downloads never follow a moving branch.
  final String revision;
  final List<AsrModelFile> files;

  /// Decoder codes this model is chosen for automatically.
  final Set<String> languages;

  /// Needs at least [asrLargeModelMinRamMiB] of reported memory.
  final bool needsLargeRam;

  int get sizeBytes => files.fold(0, (sum, f) => sum + f.sizeBytes);

  String get directoryName => files.first.unpacked == null ? id.name : '${id.name}-${files.single.unpacked!.name}';

  Uri urlFor(AsrModelFile file) => id == AsrModelId.tinyAsr
      ? Uri.parse('https://huggingface.co/$repo/resolve/$revision/models/${file.name}')
      : Uri.parse('$asrModelBaseUrl/$repo/resolve/$revision/${file.name}');

  AsrModelFile file(String suffix) => files.firstWhere((f) => f.name.endsWith(suffix));
}

/// The 25 languages NVIDIA lists for parakeet-tdt-0.6b-v3 (also listed in the sherpa-onnx docs).
const Set<String> parakeetV3Languages = {
  'bg', 'hr', 'cs', 'da', 'nl', 'en', 'et', 'fi', 'fr', 'de', 'el', 'hu', 'it', //
  'lv', 'lt', 'mt', 'pl', 'pt', 'ro', 'sk', 'sl', 'es', 'sv', 'ru', 'uk',
};

const _parakeetV3 = AsrModelSpec(
  id: AsrModelId.parakeetV3,
  engine: 'parakeet_tdt_v3',
  displayName: 'Parakeet v3',
  repo: 'sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8',
  revision: 'ed5d745623472f97cfc2e6c2916ee248798fc5a8',
  files: [
    AsrModelFile('encoder.int8.onnx', 652282294, '1afbe69c1ffdabee94755f42e4daf1d93549131a3da11356bda84fcef0f2c479'),
    AsrModelFile('decoder.int8.onnx', 11845274, '0222a86147299d4dee90edf95b6d13827edb42ad8b7c9cf0b2582f030937c0b5'),
    AsrModelFile('joiner.int8.onnx', 6355277, 'cbd02f3696e9944970111fb439d9c3fd365a80374565f13f2b9c7007d253fc98'),
    AsrModelFile('tokens.txt', 93939, 'd58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d'),
  ],
  languages: parakeetV3Languages,
  needsLargeRam: true,
);

// The pinned Telegram catalog has no pack for these previously supported
// languages, including Catalan and Tagalog in the bundled language picker.
// Keep local audio transcribable on ONNX-capable phones. Never use this for
// a failed TinyASR download or offer it in place of an available pack.
const _whisperTiny = AsrModelSpec(
  id: AsrModelId.whisperTiny,
  engine: 'whisper_tiny',
  displayName: 'Whisper tiny',
  repo: 'sherpa-onnx-whisper-tiny',
  revision: '65176e2deb88badc814a94058666cadccc29b61c',
  files: [
    AsrModelFile(
        'tiny-encoder.int8.onnx', 12937772, 'd24fb083ae3b1041fc24e97971d60e280c9342201fbb67b0ab428a8b4a51a434'),
    AsrModelFile(
        'tiny-decoder.int8.onnx', 89855401, 'd2fece8dd42771f1df975c6c0445770d0c292bf7547c2cae04a6c0cc57540925'),
    AsrModelFile('tiny-tokens.txt', 816730, 'b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126'),
  ],
  languages: {
    'bo', 'br', 'ca', 'cy', 'eu', 'fo', 'gl', 'ha', 'haw', 'ht', 'jw', 'la', 'lb', 'ln', 'mg', //
    'mi', 'mt', 'ne', 'oc', 'ps', 'sa', 'sd', 'sn', 'so', 'su', 'sw', 'tl', 'yi', 'yo',
  },
  needsLargeRam: false,
);

AsrModelSpec? tinyAsrPack(String language) => _packsByLanguage[language];

final _packsByLanguage = {
  for (final pack in tinyAsrPacks)
    for (final language in pack.languages) language: pack,
};

/// What the phone can run.
@immutable
class AsrDevice {
  const AsrDevice({required this.androidSdk, required this.arm64, required this.ramMiB, this.onnxCompatible = true});

  /// Unknown until the Android version can be read.
  final int? androidSdk;

  /// The phone lists arm64-v8a. The app ships sherpa-onnx for arm64 only.
  final bool arm64;

  /// `ActivityManager.MemoryInfo.totalMem` in MiB, or null when unknown (treated as small).
  final int? ramMiB;

  final bool onnxCompatible;
  bool get supportsTinyAsr => arm64 && androidSdk != null;
  bool get supportsSherpa => supportsTinyAsr && onnxCompatible;

  bool get runsLargeModels => ramMiB != null && ramMiB! >= asrLargeModelMinRamMiB;

  @override
  bool operator ==(Object other) =>
      other is AsrDevice &&
      other.androidSdk == androidSdk &&
      other.arm64 == arm64 &&
      other.ramMiB == ramMiB &&
      other.onnxCompatible == onnxCompatible;

  @override
  int get hashCode => Object.hash(androidSdk, arm64, ramMiB, onnxCompatible);
}

enum AsrChoiceReason {
  /// Chosen from the transcription language.
  auto,

  /// The reader picked this model.
  picked,

  /// The language's (or picked) model needs more memory; a compact model runs instead.
  lowMemory,

  /// The OS or process ABI cannot run the offline decoder.
  unsupportedDevice,
  unsupportedLanguage,
}

@immutable
class AsrChoice {
  const AsrChoice(this.spec, this.reason, {required this.language});

  /// Null when the device or language has no compatible model.
  final AsrModelSpec? spec;
  final AsrChoiceReason reason;

  /// Normalized base language code ('' when unknown).
  final String language;

  @override
  bool operator ==(Object other) =>
      other is AsrChoice && other.spec?.id == spec?.id && other.reason == reason && other.language == language;

  @override
  int get hashCode => Object.hash(spec?.id, reason, language);
}

/// The decoder code for model choice. `multi` or empty falls back to the phone's locale.
/// Cantonese variants (`zh-HK`, `zh-yue`, `yue`) become `yue`; a few legacy aliases are mapped to
/// the codes the models use.
String normalizeAsrLanguage(String raw, {String deviceLocale = ''}) {
  var code = raw.trim().toLowerCase();
  if (code.isEmpty || code == 'multi') code = deviceLocale.trim().toLowerCase();
  final parts = code.split(RegExp('[-_]'));
  final base = parts.first;
  if (base == 'zh') {
    if (parts.contains('hk') || parts.contains('yue')) return 'yue';
    if (parts.contains('tw') || parts.contains('hant') || parts.contains('mo')) return 'zh-Hant';
    return 'zh-Hans';
  }
  if (base == 'uz') return parts.contains('cyrl') ? 'uz-Cyrl' : 'uz-Latn';
  if (base == 'ku') return parts.contains('sorani') || parts.contains('arab') ? 'ku-Sorani' : 'ku-Kurmanji';
  if (base == 'sr' && parts.contains('latn')) return 'sr_latn';
  if (base == 'no' && parts.contains('nynorsk')) return 'no-Nynorsk';
  const aliases = {
    'fil': 'tl',
    'iw': 'he',
    'in': 'id',
    'nb': 'no-Bokmål',
    'no': 'no-Bokmål',
    'nn': 'no-Nynorsk',
    'ckb': 'ku-Sorani',
    'kmr': 'ku-Kurmanji'
  };
  return aliases[base] ?? base;
}

/// A pick cannot force the wrong language, architecture, instruction set or memory tier.
AsrChoice chooseAsrModel({required String language, required String picked, required AsrDevice device}) {
  if (!device.supportsTinyAsr) return AsrChoice(null, AsrChoiceReason.unsupportedDevice, language: language);
  final tiny = tinyAsrPack(language);
  final parakeet = parakeetV3Languages.contains(language) && device.supportsSherpa;
  final preferTiny = migrateAsrModel(picked) == AsrModelId.tinyAsr.name && tiny != null;
  final compact = tiny ?? (device.supportsSherpa && _whisperTiny.languages.contains(language) ? _whisperTiny : null);
  final spec = parakeet && device.runsLargeModels && !preferTiny ? _parakeetV3 : compact;
  final reason = spec == null
      ? AsrChoiceReason.unsupportedLanguage
      : migrateAsrModel(picked) == spec.id.name
          ? AsrChoiceReason.picked
          : parakeet && !device.runsLargeModels
              ? AsrChoiceReason.lowMemory
              : AsrChoiceReason.auto;
  return AsrChoice(spec, reason, language: language);
}

List<AsrModelSpec> pickableAsrModels(AsrDevice device, String language) => [
      if (device.supportsSherpa && device.runsLargeModels && parakeetV3Languages.contains(language)) _parakeetV3,
      if (device.supportsTinyAsr)
        if (tinyAsrPack(language) case final pack?) pack,
      if (chooseAsrModel(language: language, picked: asrModelAuto, device: device).spec == _whisperTiny) _whisperTiny,
    ];
