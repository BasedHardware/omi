import 'dart:convert';

import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/stt_response_schema.dart';
import 'package:omi/utils/logger.dart';

class CustomSttConfig {
  final SttProvider provider;
  final String? apiKey;
  final String? language;
  final String? model;
  final String? url;
  final String? host;
  final int? port;
  final String? requestType;
  final Map<String, String>? headers;
  final Map<String, String>? params;
  final String? audioFieldName;
  final Map<String, dynamic>? schemaJson;
  final bool sendRawAudioToOmi;

  /// Overrides [sttConfigId] when set. Used for synthesized freemium configs so
  /// a plan change mid-session forces a reconnect (`freemium:on-device`).
  final String? identity;

  const CustomSttConfig({
    required this.provider,
    this.apiKey,
    this.language,
    this.model,
    this.url,
    this.host,
    this.port,
    this.requestType,
    this.headers,
    this.params,
    this.audioFieldName,
    this.schemaJson,
    this.sendRawAudioToOmi = true,
    this.identity,
  });

  /// Determine if live/streaming based on request_type
  String get effectiveRequestType => requestType ?? providerConfig.requestType;
  bool get isLive => SttRequestType.isLive(effectiveRequestType);
  bool get isPolling => SttRequestType.isPolling(effectiveRequestType);

  bool get isEnabled => provider != SttProvider.omi;

  SttProviderConfig get providerConfig => SttProviderConfig.get(provider);

  SttResponseSchema get schema {
    if (schemaJson != null) {
      return SttResponseSchema.fromJson(schemaJson!);
    }
    return providerConfig.responseSchema;
  }

  /// Get the effective language (user-selected or provider default)
  String get effectiveLanguage => language ?? providerConfig.defaultLanguage;

  /// Get the effective model (user-selected or provider default)
  String get effectiveModel => model ?? providerConfig.defaultModel;

  /// Get effective URL (custom or provider default)
  String get effectiveUrl {
    if (url != null && url!.isNotEmpty) return url!;
    final config = providerConfig.buildRequestConfig(
      apiKey: apiKey,
      language: language,
      model: model,
      host: host,
      port: port,
    );
    return config['url'] ?? '';
  }

  /// Build request config with all settings applied
  /// Merges user customizations with provider defaults (user values win)
  Map<String, dynamic> get requestConfig {
    // Get provider defaults (works for all providers including custom)
    final config = providerConfig.buildRequestConfig(
      apiKey: apiKey,
      language: language,
      model: model,
      host: host,
      port: port,
    );

    // The OpenAI provider pointed at some other server (a whisper-compatible self-hosted one) keeps
    // the request it always sent. gpt-transcribe's request only applies to api.openai.com.
    final savedUrl = url;
    if (provider == SttProvider.openai &&
        savedUrl != null &&
        savedUrl.trim().isNotEmpty &&
        !OpenAiTranscribe.isOpenAiTranscriptionUrl(savedUrl)) {
      final lang = language ?? providerConfig.defaultLanguage;
      config['params'] = {
        'model': model != null && model!.isNotEmpty ? model! : 'whisper-1',
        'language': lang,
        'response_format': 'verbose_json',
        'timestamp_granularities[]': 'segment',
      };
    }

    final defaultParams = Map<String, String>.from(config['params'] ?? {});
    final defaultHeaders = Map<String, String>.from(config['headers'] ?? {});

    // Merge user params with defaults (user values override defaults)
    if (params != null && params!.isNotEmpty) {
      // A saved legacy override (including automatic detection) takes precedence over the
      // provider's default hint. An explicit languages[] in params still wins over language.
      if (_targetsOpenAi && params!.containsKey('language')) {
        defaultParams.remove(OpenAiTranscribe.languagesParam);
      }
      config['params'] = {...defaultParams, ...params!};
    }

    // Merge user headers with defaults (user values override defaults)
    if (headers != null && headers!.isNotEmpty) {
      config['headers'] = {...defaultHeaders, ...headers!};
    }

    // Apply explicit overrides
    if (url != null && url!.isNotEmpty) config['url'] = url;
    if (requestType != null) config['request_type'] = requestType;
    if (audioFieldName != null) config['audio_field_name'] = audioFieldName;

    // The custom provider's default `language` param must not travel next to gpt-transcribe's
    // `languages[]` ("do not send both"), so the final params are fitted to the model they name.
    final finalParams = config['params'];
    if (finalParams is Map && OpenAiTranscribe.isOpenAiTranscriptionUrl(config['url']?.toString())) {
      config['params'] = OpenAiTranscribe.migrateParams(Map<String, String>.from(finalParams));
    }

    return config;
  }

  String get sttConfigId {
    if (identity != null && identity!.isNotEmpty) return identity!;
    if (!isEnabled) return 'omi:default';

    final configData = {
      'api_key': apiKey,
      'language': language,
      'model': model,
      'url': url,
      'host': host,
      'port': port,
      'request_type': requestType,
      'headers': headers,
      'params': params,
      if (audioFieldName != null) 'audio_field_name': audioFieldName,
      if (schemaJson != null) 'schema': schemaJson,
      'send_raw_audio_to_omi': sendRawAudioToOmi,
    };

    final jsonStr = jsonEncode(configData);
    final hashValue = jsonStr.hashCode.abs();
    final hash = hashValue.toRadixString(16).padLeft(8, '0').substring(0, 8);
    Logger.debug('${provider.name}:$hash');
    return '${provider.name}:$hash';
  }

  Map<String, dynamic> toJson() => {
        'provider': provider.name,
        'api_key': apiKey,
        'language': language,
        'model': model,
        'url': url,
        'host': host,
        'port': port,
        'request_type': requestType,
        'headers': headers,
        'params': params,
        'audio_field_name': audioFieldName,
        'schema': schemaJson,
        'send_raw_audio_to_omi': sendRawAudioToOmi,
      };

  factory CustomSttConfig.fromJson(Map<String, dynamic> json) {
    // Safely cast maps to Map<String, String> by converting all values to strings
    Map<String, String>? safeStringMap(dynamic value) {
      if (value == null) return null;
      if (value is Map) {
        return value.map((k, v) => MapEntry(k.toString(), v?.toString() ?? ''));
      }
      return null;
    }

    return _movedOffRetiredGeminiModel(_movedOffRetiredOpenAiModels(CustomSttConfig(
      provider: SttProvider.fromString(json['provider'] ?? 'omi'),
      apiKey: json['api_key'],
      language: json['language'],
      model: json['model'],
      url: json['url'],
      host: json['host'],
      port: json['port'],
      requestType: json['request_type'],
      headers: safeStringMap(json['headers']),
      params: safeStringMap(json['params']),
      audioFieldName: json['audio_field_name'],
      schemaJson: json['schema'] != null ? Map<String, dynamic>.from(json['schema']) : null,
      sendRawAudioToOmi: json['send_raw_audio_to_omi'] != false,
    )));
  }

  /// Whether this config sends its audio to OpenAI's own transcription endpoint. A saved URL
  /// decides; without one only the OpenAI providers go there (the others default to other hosts).
  bool get _targetsOpenAi {
    final saved = url;
    if (saved != null && saved.trim().isNotEmpty) return OpenAiTranscribe.isOpenAiTranscriptionUrl(saved);
    return provider == SttProvider.openai || provider == SttProvider.openaiDiarize;
  }

  /// A config saved while `whisper-1` (or a gpt-4o transcribe model) was current names a model that
  /// OpenAI shuts down on 2027-02-26. Moves it to gpt-transcribe, with the request fitted to it,
  /// but only for api.openai.com: a self-hosted server that takes the same schema, or happens to
  /// call its model `whisper-1`, is untouched.
  static CustomSttConfig _movedOffRetiredOpenAiModels(CustomSttConfig saved) {
    if (!saved._targetsOpenAi) return saved;
    final modelRetired = OpenAiTranscribe.isRetiredModel(saved.model);
    final params = saved.params;
    final paramsRetired = params != null && OpenAiTranscribe.isRetiredModel(params['model']);
    final legacyProvider = saved.provider == SttProvider.openaiDiarize;
    final diarize = legacyProvider ||
        OpenAiTranscribe.isDiarizeModel(saved.model) ||
        OpenAiTranscribe.isDiarizeModel(params?['model']);
    if (!legacyProvider && !modelRetired && !paramsRetired) return saved;
    // A custom request may name the model only at the top level. Its provider
    // doesn't add a model to the multipart fields, so supply it explicitly.
    final fields = diarize ? {...?params, 'model': OpenAiTranscribe.model} : params;
    return CustomSttConfig(
      provider: legacyProvider ? SttProvider.openai : saved.provider,
      apiKey: saved.apiKey,
      language: saved.language,
      model: diarize || modelRetired ? OpenAiTranscribe.model : saved.model,
      url: saved.url,
      host: saved.host,
      port: saved.port,
      requestType: saved.requestType,
      headers: saved.headers,
      params: fields == null ? null : OpenAiTranscribe.migrateParams(fields, forStorage: true),
      audioFieldName: saved.audioFieldName,
      schemaJson: diarize ? null : saved.schemaJson,
      sendRawAudioToOmi: saved.sendRawAudioToOmi,
      identity: saved.identity,
    );
  }

  /// A Google Live config saved with a model Google has retired moves to the current one.
  static CustomSttConfig _movedOffRetiredGeminiModel(CustomSttConfig saved) {
    if (saved.provider != SttProvider.geminiLive) return saved;
    final params = saved.params;
    final modelRetired = GeminiLiveTranscribe.isRetiredModel(saved.model);
    final paramsRetired = GeminiLiveTranscribe.isRetiredModel(params?['model']);
    if (!modelRetired && !paramsRetired) return saved;
    return saved.copyWith(
      model: modelRetired ? GeminiLiveTranscribe.model : null,
      params: paramsRetired ? {...params!, 'model': GeminiLiveTranscribe.model} : null,
    );
  }

  static const defaultConfig = CustomSttConfig(provider: SttProvider.omi);

  /// Copy with new values
  CustomSttConfig copyWith({
    SttProvider? provider,
    String? apiKey,
    String? language,
    String? model,
    String? url,
    String? host,
    int? port,
    String? requestType,
    Map<String, String>? headers,
    Map<String, String>? params,
    String? audioFieldName,
    Map<String, dynamic>? schemaJson,
    bool? sendRawAudioToOmi,
    String? identity,
  }) {
    return CustomSttConfig(
      provider: provider ?? this.provider,
      apiKey: apiKey ?? this.apiKey,
      language: language ?? this.language,
      model: model ?? this.model,
      url: url ?? this.url,
      host: host ?? this.host,
      port: port ?? this.port,
      requestType: requestType ?? this.requestType,
      headers: headers ?? this.headers,
      params: params ?? this.params,
      audioFieldName: audioFieldName ?? this.audioFieldName,
      schemaJson: schemaJson ?? this.schemaJson,
      sendRawAudioToOmi: sendRawAudioToOmi ?? this.sendRawAudioToOmi,
      identity: identity ?? this.identity,
    );
  }

  static Map<String, dynamic> getFullTemplateJson(SttProvider provider) {
    return SttProviderConfig.get(provider).getFullTemplateJson();
  }
}
