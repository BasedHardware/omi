import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/models/stt_response_schema.dart';

enum SttProvider {
  omi,
  omiParakeet,
  openai,
  openaiDiarize, // Legacy self-hosted configurations only.
  deepgram,
  deepgramLive,
  falai,
  gemini,
  geminiLive,
  localWhisper,
  custom,
  customLive,
  onDeviceWhisper;

  static SttProvider fromString(String value) {
    return SttProvider.values.firstWhere((e) => e.name == value, orElse: () => SttProvider.omi);
  }
}

/// OpenAI's transcription models for the file endpoint (`/v1/audio/transcriptions`).
///
/// `whisper-1`, `gpt-4o-transcribe` and `gpt-4o-mini-transcribe` shut down on 2027-02-26;
/// `gpt-transcribe` replaces them. It differs from whisper-1 in the request and the answer:
/// - `response_format` must be `json` (no `verbose_json`, so no segments or timestamps),
///   and `timestamp_granularities[]` does not apply;
/// - the language hint is `languages` (a list of ISO-639-1 codes), never `language`; sending
///   both is rejected. Multipart lists use bracketed names, so the field is `languages[]`.
/// ref: https://developers.openai.com/api/docs/deprecations
class OpenAiTranscribe {
  static const String model = 'gpt-transcribe';
  static const String diarizeModel = 'gpt-4o-transcribe-diarize';
  static const String endpointHost = 'api.openai.com';
  static const String languagesParam = 'languages[]';

  /// The diarize model also retires. Its replacement returns text without speaker labels.
  static bool isDiarizeModel(String? name) => name?.trim().toLowerCase() == diarizeModel;

  static bool isRetiredModel(String? name) {
    final m = (name ?? '').trim().toLowerCase();
    if (m == 'whisper-1' || isDiarizeModel(m)) return true;
    return m.startsWith('gpt-4o-') && m.contains('transcribe') && !m.contains('diarize');
  }

  /// Whether [url] is OpenAI's own transcription endpoint (self-hosted servers are not).
  static bool isOpenAiTranscriptionUrl(String? url) {
    if (url == null || url.trim().isEmpty) return false;
    final uri = Uri.tryParse(url.trim());
    if (uri == null || uri.host.toLowerCase() != endpointHost) return false;
    return uri.path.endsWith('/audio/transcriptions');
  }

  /// The ISO-639-1 code for [language], or null when it is not one (empty, `multi`, `auto`,
  /// anything that is not two letters), which means "detect the language". `en-US` becomes `en`.
  static String? languageCode(String? language) {
    final base = (language ?? '').trim().split(RegExp('[-_]')).first.toLowerCase();
    return RegExp(r'^[a-z]{2}$').hasMatch(base) ? base : null;
  }

  /// [params] of a request to OpenAI's endpoint, moved off the retired models and fitted to
  /// gpt-transcribe. Only call it for requests to api.openai.com; other servers keep their params.
  /// Params that already name another model are left alone.
  static Map<String, String> migrateParams(Map<String, String> params, {bool forStorage = false}) {
    final out = Map<String, String>.from(params);
    if (isRetiredModel(out['model'])) out['model'] = model;
    if (out['model'] != model) return out;
    out['response_format'] = 'json';
    out.removeWhere((key, _) =>
        key == 'chunking_strategy' ||
        key.startsWith('chunking_strategy[') ||
        key.split('[').first == 'known_speaker_names' ||
        key.split('[').first == 'known_speaker_references');
    out.remove('timestamp_granularities[]');
    out.remove('timestamp_granularities');
    final language = out.remove('language');
    if (!out.containsKey(languagesParam)) {
      final code = languageCode(language);
      if (code != null) {
        out[languagesParam] = code;
      } else if (forStorage && language != null) {
        // An explicit auto-detect setting must suppress the provider default after reload.
        // Keep it in storage only. On the wire, detection means omitting both fields.
        out['language'] = language;
      }
    }
    return out;
  }
}

/// Google's Live model for transcribing with a person's own key. The one this app used before
/// shuts down on 2027-03-31, and the two before it already have.
/// ref: https://ai.google.dev/gemini-api/docs/deprecations
class GeminiLiveTranscribe {
  static const String model = 'gemini-live-1';

  static const Set<String> _retiredModels = {
    'gemini-2.5-flash-native-audio-preview-12-2025',
    'gemini-live-2.5-flash-preview',
    'gemini-2.0-flash-live-001',
  };

  /// [name], or its replacement when it is empty or retired.
  static String current(String? name) {
    final m = (name ?? '').trim();
    return m.isEmpty || isRetiredModel(m) ? model : m;
  }

  static bool isRetiredModel(String? name) => _retiredModels.contains((name ?? '').trim().toLowerCase());

  static String url(String apiKey) =>
      'wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key=$apiKey';
}

/// Request types determine how audio is sent and whether it's streaming
class SttRequestType {
  static const String multipartForm = 'multipart_form';
  static const String rawBinary = 'raw_binary';
  static const String jsonBase64 = 'json_base64';
  static const String streaming = 'streaming';

  static bool isLive(String? type) => type == streaming;
  static bool isPolling(String? type) => !isLive(type);
}

/// Common languages supported by most STT providers
class SttLanguages {
  static const Map<String, String> common = {
    'en': 'English',
    'es': 'Spanish',
    'fr': 'French',
    'de': 'German',
    'it': 'Italian',
    'pt': 'Portuguese',
    'nl': 'Dutch',
    'ja': 'Japanese',
    'ko': 'Korean',
    'zh': 'Chinese',
    'ar': 'Arabic',
    'hi': 'Hindi',
    'ru': 'Russian',
    'pl': 'Polish',
    'tr': 'Turkish',
    'vi': 'Vietnamese',
    'th': 'Thai',
    'id': 'Indonesian',
    'bg': 'Bulgarian',
    'ca': 'Catalan',
    'cs': 'Czech',
    'da': 'Danish',
    'et': 'Estonian',
    'fi': 'Finnish',
    'el': 'Greek',
    'hu': 'Hungarian',
    'lv': 'Latvian',
    'lt': 'Lithuanian',
    'ms': 'Malay',
    'no': 'Norwegian',
    'ro': 'Romanian',
    'sk': 'Slovak',
    'sv': 'Swedish',
    'uk': 'Ukrainian',
    'be': 'Belarusian',
    'bn': 'Bengali',
    'bs': 'Bosnian',
    'hr': 'Croatian',
    'fa': 'Persian',
    'pa': 'Punjabi',
    'he': 'Hebrew',
    'kn': 'Kannada',
    'mk': 'Macedonian',
    'mr': 'Marathi',
    'sr': 'Serbian',
    'sl': 'Slovenian',
    'tl': 'Tagalog',
    'ta': 'Tamil',
    'te': 'Telugu',
    'ur': 'Urdu',
    'multi': 'Auto-detect',
  };

  static const List<String> whisperSupported = [
    'multi',
    'en',
    'es',
    'fr',
    'de',
    'it',
    'pt',
    'nl',
    'ja',
    'ko',
    'zh',
    'ar',
    'hi',
    'ru',
    'pl',
    'tr',
    'vi',
    'th',
    'id',
  ];

  static const List<String> deepgramSupported = [
    'multi',
    'en',
    'es',
    'fr',
    'de',
    'it',
    'pt',
    'nl',
    'ja',
    'ko',
    'zh',
    'ar',
    'hi',
    'ru',
    'pl',
    'tr',
    'vi',
    'th',
    'id',
    'bg',
    'ca',
    'cs',
    'da',
    'et',
    'fi',
    'el',
    'hu',
    'lv',
    'lt',
    'ms',
    'no',
    'ro',
    'sk',
    'sv',
    'uk',
    'be',
    'bn',
    'bs',
    'hr',
    'fa',
    'he',
    'kn',
    'mk',
    'mr',
    'sr',
    'sl',
    'tl',
    'ta',
    'te',
    'ur',
  ];

  static const List<String> geminiSupported = ['en', 'es', 'fr', 'de', 'it', 'pt', 'ja', 'ko', 'zh', 'ar', 'hi', 'ru'];
}

class SttProviderConfig {
  final SttProvider provider;
  final String displayName;
  final String description;
  final FaIconData icon;
  final bool requiresApiKey;
  final String requestType;
  final SttResponseSchema responseSchema;
  final List<String> supportedLanguages;
  final List<String> supportedModels;
  final String defaultLanguage;
  final String defaultModel;
  final String? apiKeyUrl;
  final String? docsUrl;

  const SttProviderConfig({
    required this.provider,
    required this.displayName,
    required this.description,
    required this.icon,
    this.requiresApiKey = false,
    this.requestType = SttRequestType.multipartForm,
    required this.responseSchema,
    this.supportedLanguages = const ['en'],
    this.supportedModels = const [],
    this.defaultLanguage = 'en',
    this.defaultModel = '',
    this.apiKeyUrl,
    this.docsUrl,
  });

  bool get isLive => SttRequestType.isLive(requestType);
  bool get isPolling => SttRequestType.isPolling(requestType);

  static final _configs = <SttProvider, SttProviderConfig>{
    SttProvider.omi: const SttProviderConfig(
      provider: SttProvider.omi,
      displayName: 'Omi',
      description: 'Omi\'s optimized transcription service',
      icon: FontAwesomeIcons.robot,
      requestType: SttRequestType.streaming,
      responseSchema: SttResponseSchema(),
    ),
    SttProvider.omiParakeet: const SttProviderConfig(
      provider: SttProvider.omiParakeet,
      displayName: 'Omi Parakeet',
      description: 'Omi-hosted NVIDIA Parakeet — high-accuracy cloud transcription, no API key',
      icon: FontAwesomeIcons.feather,
      requiresApiKey: false,
      requestType: SttRequestType.multipartForm,
      supportedLanguages: SttLanguages.whisperSupported,
      defaultLanguage: 'multi',
      responseSchema: SttResponseSchema.openAI,
    ),
    SttProvider.openai: const SttProviderConfig(
      provider: SttProvider.openai,
      displayName: 'OpenAI Transcribe',
      description: 'OpenAI speech-to-text API - High accuracy',
      icon: FontAwesomeIcons.brain,
      requiresApiKey: true,
      requestType: SttRequestType.multipartForm,
      supportedLanguages: SttLanguages.whisperSupported,
      supportedModels: [OpenAiTranscribe.model],
      defaultLanguage: 'en',
      defaultModel: OpenAiTranscribe.model,
      responseSchema: SttResponseSchema.openAI,
      apiKeyUrl: 'https://platform.openai.com/api-keys',
      docsUrl: 'https://platform.openai.com/docs/guides/speech-to-text',
    ),
    SttProvider.openaiDiarize: const SttProviderConfig(
      provider: SttProvider.openaiDiarize,
      displayName: 'OpenAI GPT-4o Transcribe Diarize',
      description: 'GPT-4o Transcribe with speaker diarization',
      icon: FontAwesomeIcons.userGroup,
      requiresApiKey: true,
      requestType: SttRequestType.multipartForm,
      supportedLanguages: SttLanguages.whisperSupported,
      supportedModels: [OpenAiTranscribe.diarizeModel],
      defaultLanguage: 'en',
      defaultModel: OpenAiTranscribe.diarizeModel,
      responseSchema: SttResponseSchema.openAIDiarize,
      apiKeyUrl: 'https://platform.openai.com/api-keys',
      docsUrl: 'https://platform.openai.com/docs/models/gpt-4o-transcribe-diarize',
    ),
    SttProvider.deepgram: const SttProviderConfig(
      provider: SttProvider.deepgram,
      displayName: 'Deepgram',
      description: 'Deepgram Nova - Fast & accurate (polling)',
      icon: FontAwesomeIcons.waveSquare,
      requiresApiKey: true,
      requestType: SttRequestType.rawBinary,
      supportedLanguages: SttLanguages.deepgramSupported,
      supportedModels: ['nova-3'],
      defaultLanguage: 'multi',
      defaultModel: 'nova-3',
      responseSchema: SttResponseSchema.deepgram,
      apiKeyUrl: 'https://console.deepgram.com/',
      docsUrl: 'https://developers.deepgram.com/docs/models-languages-overview',
    ),
    SttProvider.deepgramLive: const SttProviderConfig(
      provider: SttProvider.deepgramLive,
      displayName: 'Deepgram',
      description: 'Deepgram Nova - Real-time streaming',
      icon: FontAwesomeIcons.boltLightning,
      requiresApiKey: true,
      requestType: SttRequestType.streaming,
      supportedLanguages: SttLanguages.deepgramSupported,
      supportedModels: ['nova-3'],
      defaultLanguage: 'multi',
      defaultModel: 'nova-3',
      responseSchema: SttResponseSchema.deepgramLive,
      apiKeyUrl: 'https://console.deepgram.com/',
      docsUrl: 'https://developers.deepgram.com/docs/models-languages-overview',
    ),
    SttProvider.falai: const SttProviderConfig(
      provider: SttProvider.falai,
      displayName: 'Fal.AI Wizper',
      description: 'Fal.AI Wizper - Cost effective',
      icon: FontAwesomeIcons.bolt,
      requiresApiKey: true,
      requestType: SttRequestType.jsonBase64,
      supportedLanguages: SttLanguages.whisperSupported,
      defaultLanguage: 'en',
      responseSchema: SttResponseSchema.falAI,
      apiKeyUrl: 'https://fal.ai/dashboard/keys',
      docsUrl: 'https://fal.ai/models/fal-ai/wizper',
    ),
    SttProvider.gemini: const SttProviderConfig(
      provider: SttProvider.gemini,
      displayName: 'Google Gemini',
      description: 'Google Gemini - Multimodal AI',
      icon: FontAwesomeIcons.google,
      requiresApiKey: true,
      requestType: SttRequestType.jsonBase64,
      supportedLanguages: SttLanguages.geminiSupported,
      supportedModels: ['gemini-2.5-flash', 'gemini-2.5-pro'],
      defaultLanguage: 'en',
      defaultModel: 'gemini-2.0-flash',
      responseSchema: SttResponseSchema.gemini,
      apiKeyUrl: 'https://aistudio.google.com/apikey',
      docsUrl: 'https://ai.google.dev/gemini-api/docs/models/gemini',
    ),
    SttProvider.geminiLive: const SttProviderConfig(
      provider: SttProvider.geminiLive,
      displayName: 'Google Gemini',
      description: 'Google Gemini - Real-time streaming',
      icon: FontAwesomeIcons.google,
      requiresApiKey: true,
      requestType: SttRequestType.streaming,
      supportedLanguages: SttLanguages.geminiSupported,
      supportedModels: [GeminiLiveTranscribe.model],
      defaultLanguage: 'en',
      defaultModel: GeminiLiveTranscribe.model,
      responseSchema: SttResponseSchema.geminiLive,
      apiKeyUrl: 'https://aistudio.google.com/apikey',
      docsUrl: 'https://ai.google.dev/gemini-api/docs/models/gemini',
    ),
    SttProvider.localWhisper: const SttProviderConfig(
      provider: SttProvider.localWhisper,
      displayName: 'Local Whisper',
      description: 'Self-hosted Whisper server',
      icon: FontAwesomeIcons.server,
      requestType: SttRequestType.multipartForm,
      supportedLanguages: SttLanguages.whisperSupported,
      defaultLanguage: 'en',
      responseSchema: SttResponseSchema.openAI,
      docsUrl: 'https://github.com/openai/whisper',
    ),
    SttProvider.custom: const SttProviderConfig(
      provider: SttProvider.custom,
      displayName: 'Custom',
      description: 'Define your own STT endpoint (polling)',
      icon: FontAwesomeIcons.code,
      requestType: SttRequestType.multipartForm,
      supportedLanguages: SttLanguages.whisperSupported,
      defaultLanguage: 'en',
      responseSchema: SttResponseSchema.openAI,
    ),
    SttProvider.customLive: const SttProviderConfig(
      provider: SttProvider.customLive,
      displayName: 'Custom',
      description: 'Define your own real-time STT endpoint',
      icon: FontAwesomeIcons.codeBranch,
      requestType: SttRequestType.streaming,
      supportedLanguages: SttLanguages.whisperSupported,
      defaultLanguage: 'en',
      responseSchema: SttResponseSchema.openAI,
    ),
    SttProvider.onDeviceWhisper: const SttProviderConfig(
      provider: SttProvider.onDeviceWhisper,
      displayName: 'On-Device',
      description: 'Run Whisper locally on your device (Offline)',
      icon: FontAwesomeIcons.microchip,
      requestType: SttRequestType.multipartForm, // Used for polling/file interface internally
      supportedLanguages: SttLanguages.whisperSupported,
      supportedModels: ['tiny', 'base', 'small', 'medium', 'large-v1', 'large-v2'],
      defaultLanguage: 'multi',
      defaultModel: 'tiny',
      responseSchema: SttResponseSchema.openAI,
    ),
  };

  static SttProviderConfig get(SttProvider provider) => _configs[provider]!;

  /// Safely get display name with fallback to raw string if provider not found
  static String getDisplayName(String? providerString) {
    if (providerString == null || providerString.isEmpty) {
      return 'Unknown';
    }
    try {
      final provider = SttProvider.fromString(providerString);
      return _configs[provider]?.displayName ?? providerString;
    } catch (e) {
      return providerString;
    }
  }

  static const _visibleProviders = [
    SttProvider.openai,
    SttProvider.deepgramLive,
    SttProvider.geminiLive,
    SttProvider.localWhisper,
    SttProvider.onDeviceWhisper,
    SttProvider.customLive,
  ];

  static List<SttProviderConfig> get allProviders => _visibleProviders.map((p) => get(p)).toList();

  /// A saved self-hosted preset still needs a matching dropdown item and schema.
  /// Once the user switches away it is no longer offered.
  static List<SttProviderConfig> forSelection(SttProvider selected) => [
        ...allProviders,
        if (selected == SttProvider.openaiDiarize) get(selected),
      ];

  /// Template names that are live/streaming
  static const Set<String> liveRequestTemplates = {'Deepgram', 'Google Gemini'};

  /// Available request config templates for custom STT configuration
  static Map<String, Map<String, dynamic>> get requestTemplates => {
        'OpenAI': get(SttProvider.openai)
            .buildRequestConfig(apiKey: 'YOUR_API_KEY', language: 'en', model: OpenAiTranscribe.model),
        'Deepgram': get(
          SttProvider.deepgramLive,
        ).buildRequestConfig(apiKey: 'YOUR_API_KEY', language: 'multi', model: 'nova-3'),
        'Fal.AI': get(SttProvider.falai).buildRequestConfig(apiKey: 'YOUR_API_KEY', language: 'en'),
        'Google Gemini': get(
          SttProvider.geminiLive,
        ).buildRequestConfig(apiKey: 'YOUR_API_KEY', language: 'en', model: 'gemini-2.5-flash'),
        'Whisper': get(SttProvider.localWhisper).buildRequestConfig(language: 'en'),
      };

  Map<String, dynamic> getFullTemplateJson() => {
        'request_type': requestType,
        'response_schema': responseSchema.toJson(),
      };

  /// Build complete request config with API key, language, and model
  /// Returns unified structure: url, request_type, headers, params, audio_field_name
  Map<String, dynamic> buildRequestConfig({String? apiKey, String? language, String? model, String? host, int? port}) {
    final config = <String, dynamic>{};
    final lang = language ?? defaultLanguage;
    final mdl = model ?? defaultModel;

    config['request_type'] = requestType;

    switch (provider) {
      case SttProvider.openai:
        config['url'] = 'https://api.openai.com/v1/audio/transcriptions';
        config['audio_field_name'] = 'file';
        config['headers'] = {'Authorization': 'Bearer ${apiKey ?? ''}'};
        // A model saved before whisper-1 was retired is moved to gpt-transcribe. No language code
        // (auto-detect) means no `languages[]` at all: an empty or "multi" value is rejected.
        final languageCode = OpenAiTranscribe.languageCode(lang);
        config['params'] = {
          'model': mdl.isEmpty || OpenAiTranscribe.isRetiredModel(mdl) ? OpenAiTranscribe.model : mdl,
          'response_format': 'json',
          if (languageCode != null) OpenAiTranscribe.languagesParam: languageCode,
        };
        break;

      case SttProvider.openaiDiarize:
        config['url'] = 'https://api.openai.com/v1/audio/transcriptions';
        config['audio_field_name'] = 'file';
        config['headers'] = {'Authorization': 'Bearer ${apiKey ?? ''}'};
        config['params'] = {
          'model': mdl.isNotEmpty ? mdl : OpenAiTranscribe.diarizeModel,
          'language': lang,
          'response_format': 'diarized_json',
          'chunking_strategy': 'auto',
        };
        break;

      case SttProvider.deepgram:
        config['url'] = 'https://api.deepgram.com/v1/listen';
        config['headers'] = {'Authorization': 'Token ${apiKey ?? ''}', 'Content-Type': 'audio/wav'};
        config['params'] = {
          'model': mdl.isNotEmpty ? mdl : 'nova-3',
          'language': lang,
          'smart_format': 'true',
          'diarize': 'true',
        };
        break;

      case SttProvider.deepgramLive:
        config['url'] = 'wss://api.deepgram.com/v1/listen';
        config['headers'] = {'Authorization': 'Token ${apiKey ?? ''}'};
        config['params'] = {
          'model': mdl.isNotEmpty ? mdl : 'nova-3',
          'language': lang,
          'smart_format': 'true',
          'punctuate': 'true',
          'diarize': 'true',
          'interim_results': 'false',
          'no_delay': 'true',
          'endpointing': '300',
          'encoding': 'linear16',
          'sample_rate': '16000',
          'channels': '1',
        };
        break;

      case SttProvider.falai:
        config['url'] = 'https://fal.run/fal-ai/wizper';
        config['headers'] = {'Authorization': 'Key ${apiKey ?? ''}', 'Content-Type': 'application/json'};
        config['params'] = {'language': lang};
        break;

      case SttProvider.gemini:
        final modelName = mdl.isNotEmpty ? mdl : 'gemini-2.0-flash';
        config['url'] =
            'https://generativelanguage.googleapis.com/v1beta/models/$modelName:generateContent?key=${apiKey ?? ''}';
        config['headers'] = {'Content-Type': 'application/json'};
        config['params'] = {'language': lang};
        break;

      case SttProvider.geminiLive:
        config['url'] = GeminiLiveTranscribe.url(apiKey ?? '');
        config['params'] = {
          'model': GeminiLiveTranscribe.current(mdl),
          'language': lang,
        };
        break;

      case SttProvider.localWhisper:
        final h = host ?? '127.0.0.1';
        final p = port ?? 8080;
        config['url'] = 'http://$h:$p/inference';
        config['audio_field_name'] = 'file';
        config['params'] = {
          'language': lang,
          'temperature': '0.0',
          'temperature_inc': '0.2',
          'response_format': 'verbose_json',
        };
        break;

      case SttProvider.custom:
        config['url'] = 'http://127.0.0.1:8080/inference';
        config['audio_field_name'] = 'file';
        config['params'] = {'language': lang};
        break;

      case SttProvider.customLive:
        config['url'] = 'wss://your-stt-api.com/stream';
        config['params'] = {'language': lang};
        break;

      case SttProvider.omiParakeet:
        config['url'] = 'https://parakeet.omiapi.com/v1/transcribe';
        config['audio_field_name'] = 'file';
        config['params'] = {'language': lang};
        break;

      default:
        return {};
    }

    return config;
  }
}
