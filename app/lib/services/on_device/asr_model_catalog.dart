import 'package:flutter/foundation.dart';

/// Where Android on-device speech models are downloaded from: the sherpa-onnx maintainer's
/// Hugging Face model repositories, pinned per model to a commit below. Change this one constant to
/// move hosting (for example to an Omi CDN that mirrors `<repo>/resolve/<revision>/<file>`).
const String asrModelBaseUrl = 'https://huggingface.co/csukuangfj';

/// Phones reporting less total memory than this run only the small models. A phone sold as 6 GB
/// reports roughly 5.2–5.7 GiB in `ActivityManager.MemoryInfo.totalMem` (the kernel and modem keep
/// the rest); a 4 GB phone reports at most about 3.8 GiB. 4.5 GiB separates the two classes.
/// Parakeet's encoder alone is 622 MiB of int8 weights, and Whisper small's encoder plus decoder
/// is 358 MiB; both also need working memory while a 30-second window decodes.
const int asrLargeModelMinRamMiB = 4608;

/// The Android on-device speech models. Every one runs through sherpa-onnx (offline recognizer).
enum AsrModelId { parakeetV3, senseVoice, whisperSmall, whisperBase }

/// Stored in [OnDeviceSettings.asrModel] when the reader has not picked a model.
const String asrModelAuto = 'auto';

@immutable
class AsrModelFile {
  const AsrModelFile(this.name, this.sizeBytes, this.sha256);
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

  /// Base language codes this model is chosen for automatically. Empty means multilingual fallback.
  final Set<String> languages;

  /// Needs at least [asrLargeModelMinRamMiB] of reported memory.
  final bool needsLargeRam;

  int get sizeBytes => files.fold(0, (sum, f) => sum + f.sizeBytes);

  Uri urlFor(AsrModelFile file) => Uri.parse('$asrModelBaseUrl/$repo/resolve/$revision/${file.name}');

  AsrModelFile file(String suffix) => files.firstWhere((f) => f.name.endsWith(suffix));
}

/// The 25 languages NVIDIA lists for parakeet-tdt-0.6b-v3 (also listed in the sherpa-onnx docs).
const Set<String> parakeetV3Languages = {
  'bg', 'hr', 'cs', 'da', 'nl', 'en', 'et', 'fi', 'fr', 'de', 'el', 'hu', 'it', //
  'lv', 'lt', 'mt', 'pl', 'pt', 'ro', 'sk', 'sl', 'es', 'sv', 'ru', 'uk',
};

/// SenseVoice-small covers zh, yue, ja, ko and en; English is chosen for Parakeet.
const Set<String> senseVoiceLanguages = {'zh', 'yue', 'ja', 'ko'};
const Set<String> senseVoiceHints = {'zh', 'yue', 'ja', 'ko', 'en'};

/// Whisper small/base language codes (openai/whisper tokenizer.py LANGUAGES, without `yue`,
/// which only large-v3 knows).
const Set<String> whisperLanguages = {
  'en', 'zh', 'de', 'es', 'ru', 'ko', 'fr', 'ja', 'pt', 'tr', 'pl', 'ca', 'nl', 'ar', 'sv', 'it', 'id', //
  'hi', 'fi', 'vi', 'he', 'uk', 'el', 'ms', 'cs', 'ro', 'da', 'hu', 'ta', 'no', 'th', 'ur', 'hr', 'bg',
  'lt', 'la', 'mi', 'ml', 'cy', 'sk', 'te', 'fa', 'lv', 'bn', 'sr', 'az', 'sl', 'kn', 'et', 'mk', 'br',
  'eu', 'is', 'hy', 'ne', 'mn', 'bs', 'kk', 'sq', 'sw', 'gl', 'mr', 'pa', 'si', 'km', 'sn', 'yo', 'so',
  'af', 'oc', 'ka', 'be', 'tg', 'sd', 'gu', 'am', 'yi', 'lo', 'uz', 'fo', 'ht', 'ps', 'tk', 'nn', 'mt',
  'sa', 'lb', 'my', 'bo', 'tl', 'mg', 'as', 'tt', 'haw', 'ln', 'ha', 'ba', 'jw', 'su',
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

const _senseVoice = AsrModelSpec(
  id: AsrModelId.senseVoice,
  engine: 'sense_voice',
  displayName: 'SenseVoice',
  repo: 'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09',
  revision: '355f4d4884d8afd08aef04b9007a8556d7b463b2',
  files: [
    AsrModelFile('model.int8.onnx', 237115547, '12ca1a2ae7ecf3e0019ef2822307ee0b5cadc9196569e379b4c4026f8205276d'),
    AsrModelFile('tokens.txt', 315894, 'f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc'),
  ],
  languages: senseVoiceLanguages,
  needsLargeRam: false,
);

const _whisperSmall = AsrModelSpec(
  id: AsrModelId.whisperSmall,
  engine: 'whisper_small',
  displayName: 'Whisper small',
  repo: 'sherpa-onnx-whisper-small',
  revision: '8f3c18b358db4d1f2fc1eae49d75cd20989e4309',
  files: [
    AsrModelFile(
        'small-encoder.int8.onnx', 112442483, '4cbe7b22fa9026b843b60a68640c747de05bafb1a11b57edc0e66c232d9f33a9'),
    AsrModelFile(
        'small-decoder.int8.onnx', 262226114, 'acad50b5c782696e91b55914cc5ab4f756f1532f76e22aa6fc615f39fb69a8ee'),
    AsrModelFile('small-tokens.txt', 816730, 'b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126'),
  ],
  languages: {},
  needsLargeRam: true,
);

const _whisperBase = AsrModelSpec(
  id: AsrModelId.whisperBase,
  engine: 'whisper_base',
  displayName: 'Whisper base',
  repo: 'sherpa-onnx-whisper-base',
  revision: 'bb53ee204431c90d314c1cc08d28d23e5b7927cc',
  files: [
    AsrModelFile(
        'base-encoder.int8.onnx', 29120534, '0b8fb1304b6109976038efff5ace81720e00386f3ff6b54ee8c75291ca0a1e11'),
    AsrModelFile(
        'base-decoder.int8.onnx', 130672026, '9759d217388a01b3a4c7c15533201067b48ae819c4daafc8624e64b9409dc02d'),
    AsrModelFile('base-tokens.txt', 816730, 'b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126'),
  ],
  languages: {},
  needsLargeRam: false,
);

/// Every model, in the order the chooser lists them.
const List<AsrModelSpec> asrModels = [_parakeetV3, _senseVoice, _whisperSmall, _whisperBase];

AsrModelSpec asrModelSpec(AsrModelId id) => asrModels.firstWhere((m) => m.id == id);

AsrModelId? asrModelIdFromStorage(String? raw) {
  for (final id in AsrModelId.values) {
    if (id.name == raw) return id;
  }
  return null;
}

/// What the phone can run.
@immutable
class AsrDevice {
  const AsrDevice({required this.androidSdk, required this.arm64, required this.ramMiB});

  /// Unknown until the Android version can be read.
  final int? androidSdk;

  /// The phone lists arm64-v8a. The app ships sherpa-onnx for arm64 only.
  final bool arm64;

  /// `ActivityManager.MemoryInfo.totalMem` in MiB, or null when unknown (treated as small).
  final int? ramMiB;

  // On Android 17 the native offline decoder can abort the process before Dart can recover.
  // All four models share that entry point. Do not guess the OS from cached hardware data.
  bool get supportsSherpa => arm64 && androidSdk != null && androidSdk != 37;

  bool get runsLargeModels => ramMiB != null && ramMiB! >= asrLargeModelMinRamMiB;

  @override
  bool operator ==(Object other) =>
      other is AsrDevice && other.androidSdk == androidSdk && other.arm64 == arm64 && other.ramMiB == ramMiB;

  @override
  int get hashCode => Object.hash(androidSdk, arm64, ramMiB);
}

enum AsrChoiceReason {
  /// Chosen from the transcription language.
  auto,

  /// The reader picked this model.
  picked,

  /// The language's (or picked) model needs more memory; Whisper base runs instead.
  lowMemory,

  /// The OS or process ABI cannot run the offline decoder.
  unsupportedDevice,
}

@immutable
class AsrChoice {
  const AsrChoice(this.spec, this.reason, {required this.language});

  /// Null only for [AsrChoiceReason.unsupportedDevice].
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

/// The base language code for model choice. `multi` or empty falls back to the phone's locale.
/// Cantonese variants (`zh-HK`, `zh-yue`, `yue`) become `yue`; a few legacy aliases are mapped to
/// the codes the models use.
String normalizeAsrLanguage(String raw, {String deviceLocale = ''}) {
  var code = raw.trim().toLowerCase();
  if (code.isEmpty || code == 'multi') code = deviceLocale.trim().toLowerCase();
  final parts = code.split(RegExp('[-_]'));
  final base = parts.first;
  if (base == 'yue' || (base == 'zh' && parts.length > 1 && (parts[1] == 'hk' || parts[1] == 'yue'))) return 'yue';
  const aliases = {'iw': 'he', 'nb': 'no', 'jv': 'jw', 'fil': 'tl', 'in': 'id'};
  return aliases[base] ?? base;
}

/// The model this phone uses for [language] (a normalized base code), honouring a picked model
/// ([picked] is [asrModelAuto] or an [AsrModelId] name).
AsrChoice chooseAsrModel({required String language, required String picked, required AsrDevice device}) {
  if (!device.supportsSherpa) return AsrChoice(null, AsrChoiceReason.unsupportedDevice, language: language);
  final pickedId = asrModelIdFromStorage(picked);
  final AsrModelSpec preferred;
  if (pickedId != null) {
    preferred = asrModelSpec(pickedId);
  } else if (parakeetV3Languages.contains(language)) {
    preferred = _parakeetV3;
  } else if (senseVoiceLanguages.contains(language)) {
    preferred = _senseVoice;
  } else {
    preferred = _whisperSmall;
  }
  if (preferred.needsLargeRam && !device.runsLargeModels) {
    return AsrChoice(_whisperBase, AsrChoiceReason.lowMemory, language: language);
  }
  return AsrChoice(preferred, pickedId != null ? AsrChoiceReason.picked : AsrChoiceReason.auto, language: language);
}

/// The models a reader may pick on [device] (large ones are hidden on small phones).
List<AsrModelSpec> pickableAsrModels(AsrDevice device) =>
    device.supportsSherpa ? asrModels.where((m) => !m.needsLargeRam || device.runsLargeModels).toList() : const [];

/// Language hint for SenseVoice: its own codes, otherwise auto-detect.
String senseVoiceLanguageHint(String language) => senseVoiceHints.contains(language) ? language : 'auto';

/// Language for Whisper: a Whisper code, otherwise '' (Whisper detects the language).
String whisperLanguageHint(String language) => whisperLanguages.contains(language) ? language : '';
