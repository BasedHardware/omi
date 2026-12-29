import 'dart:async';
import 'dart:convert';
import 'dart:math' show max;

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/stt_response_schema.dart';
import 'package:omi/models/stt_result.dart';
import 'package:omi/services/custom_stt_log_service.dart';
import 'package:omi/services/sockets/pure_polling.dart';
import 'package:omi/utils/logger.dart';

enum SttRequestBodyType {
  multipartForm,
  rawBinary,
  jsonBase64;

  /// Convert from string request type (from SttRequestType constants)
  static SttRequestBodyType fromString(String? type) {
    switch (type) {
      case 'raw_binary':
        return SttRequestBodyType.rawBinary;
      case 'json_base64':
        return SttRequestBodyType.jsonBase64;
      case 'multipart_form':
      default:
        return SttRequestBodyType.multipartForm;
    }
  }
}

class SttFileUploadConfig {
  final String fileUploadUrl;
  final Map<String, String> fileUploadHeaders;
  final Map<String, dynamic> fileUploadBody;
  final String uploadUrlPath;
  final String fileUrlPath;
  final String uploadContentType;
  final String uploadMethod;

  const SttFileUploadConfig({
    required this.fileUploadUrl,
    required this.fileUploadHeaders,
    required this.fileUploadBody,
    this.uploadUrlPath = 'upload_url',
    this.fileUrlPath = 'file_url',
    this.uploadContentType = 'audio/wav',
    this.uploadMethod = 'PUT',
  });

  static SttFileUploadConfig falAI({required String apiKey}) {
    return SttFileUploadConfig(
      fileUploadUrl: 'https://rest.alpha.fal.ai/storage/upload/initiate',
      fileUploadHeaders: {'Authorization': 'Key $apiKey', 'Content-Type': 'application/json'},
      fileUploadBody: {'content_type': 'audio/wav', 'file_name': 'audio.wav'},
      uploadUrlPath: 'upload_url',
      fileUrlPath: 'file_url',
      uploadContentType: 'audio/wav',
      uploadMethod: 'PUT',
    );
  }

  factory SttFileUploadConfig.fromJson(Map<String, dynamic> json) {
    return SttFileUploadConfig(
      fileUploadUrl: json['file_upload_url'] as String,
      fileUploadHeaders: Map<String, String>.from(json['file_upload_headers'] ?? {}),
      fileUploadBody: Map<String, dynamic>.from(json['file_upload_body'] ?? {}),
      uploadUrlPath: json['upload_url_path'] as String? ?? 'upload_url',
      fileUrlPath: json['file_url_path'] as String? ?? 'file_url',
      uploadContentType: json['upload_content_type'] as String? ?? 'audio/wav',
      uploadMethod: json['upload_method'] as String? ?? 'PUT',
    );
  }

  Map<String, dynamic> toJson() => {
        'file_upload_url': fileUploadUrl,
        'file_upload_headers': fileUploadHeaders,
        'file_upload_body': fileUploadBody,
        'upload_url_path': uploadUrlPath,
        'file_url_path': fileUrlPath,
        'upload_content_type': uploadContentType,
        'upload_method': uploadMethod,
      };
}

class SchemaBasedSttProvider implements ISttProvider {
  final String apiUrl;
  final Map<String, String> defaultHeaders;
  final Map<String, String> defaultFields;
  final String audioFieldName;
  final SttResponseSchema schema;
  final SttRequestBodyType requestBodyType;
  final Map<String, dynamic> Function(String audioData)? jsonBodyBuilder;
  final SttFileUploadConfig? fileUploadConfig;
  final http.Client _client;

  // Allow time for a slow uplink as well as provider processing. One minute
  // of mono WAV is about 1.9 MB, far too much for a fixed ten-second deadline.
  static const _uploadBytesPerSecond = 32 * 1024;
  static const _maxTimeout = Duration(seconds: 120);
  static const _maxAttempts = 3;
  static const _retryBackoff = [Duration(seconds: 1), Duration(seconds: 2)];

  SchemaBasedSttProvider({
    required this.apiUrl,
    required this.schema,
    this.defaultHeaders = const {},
    this.defaultFields = const {},
    this.audioFieldName = 'audio',
    SttRequestBodyType? requestBodyType,
    String? requestType, // String version for unified config
    this.jsonBodyBuilder,
    this.fileUploadConfig,
    @visibleForTesting http.Client? client,
  })  : requestBodyType = requestBodyType ?? SttRequestBodyType.fromString(requestType),
        _client = client ?? http.Client();

  /// gpt-transcribe answers `{text, languages, usage}` with no segments, so the text arrives as one segment.
  factory SchemaBasedSttProvider.openAI({
    required String apiKey,
    String model = OpenAiTranscribe.model,
    String language = 'en',
  }) {
    final languageCode = OpenAiTranscribe.languageCode(language);
    return SchemaBasedSttProvider(
      apiUrl: 'https://api.openai.com/v1/audio/transcriptions',
      schema: SttResponseSchema.openAI,
      defaultHeaders: {'Authorization': 'Bearer $apiKey'},
      defaultFields: {
        'model': OpenAiTranscribe.isRetiredModel(model) ? OpenAiTranscribe.model : model,
        'response_format': 'json',
        if (languageCode != null) OpenAiTranscribe.languagesParam: languageCode,
      },
      audioFieldName: 'file',
    );
  }

  factory SchemaBasedSttProvider.deepgram({required String apiKey, String? language}) {
    final queryParams = <String, String>{'model': 'nova-3', 'smart_format': 'true'};
    if (language != null) queryParams['language'] = language;

    final queryString = queryParams.entries.map((e) => '${e.key}=${e.value}').join('&');

    return SchemaBasedSttProvider(
      apiUrl: 'https://api.deepgram.com/v1/listen?$queryString',
      schema: SttResponseSchema.deepgram,
      defaultHeaders: {'Authorization': 'Token $apiKey', 'Content-Type': 'audio/wav'},
      requestBodyType: SttRequestBodyType.rawBinary,
    );
  }

  factory SchemaBasedSttProvider.falAI({
    required String apiKey,
    String language = 'en',
    String task = 'transcribe',
    String chunkLevel = 'segment',
    @visibleForTesting http.Client? client,
  }) {
    return SchemaBasedSttProvider(
      apiUrl: 'https://fal.run/fal-ai/wizper',
      client: client,
      schema: SttResponseSchema.falAI,
      defaultHeaders: {'Authorization': 'Key $apiKey', 'Content-Type': 'application/json'},
      requestBodyType: SttRequestBodyType.jsonBase64,
      fileUploadConfig: SttFileUploadConfig.falAI(apiKey: apiKey),
      jsonBodyBuilder: (audioUrl) => {
        'audio_url': audioUrl,
        'task': task,
        'language': language,
        'chunk_level': chunkLevel,
      },
    );
  }

  factory SchemaBasedSttProvider.gemini({
    required String apiKey,
    String model = 'gemini-2.5-flash',
    String language = 'en',
  }) {
    return SchemaBasedSttProvider(
      apiUrl: 'https://generativelanguage.googleapis.com/v1beta/models/$model:generateContent?key=$apiKey',
      schema: SttResponseSchema.gemini,
      defaultHeaders: {'Content-Type': 'application/json'},
      requestBodyType: SttRequestBodyType.jsonBase64,
      jsonBodyBuilder: (base64Audio) => {
        'contents': [
          {
            'parts': [
              {
                'inline_data': {'mime_type': 'audio/wav', 'data': base64Audio},
              },
              {
                'text': 'Transcribe this audio to text in $language language. '
                    'Return only the transcription text, no explanations or formatting.',
              },
            ],
          },
        ],
        'generationConfig': {'temperature': 0.1, 'maxOutputTokens': 8192},
      },
    );
  }

  // ref: https://github.com/ggml-org/whisper.cpp
  factory SchemaBasedSttProvider.localWhisper({
    String host = '127.0.0.1',
    int port = 8080,
    String responseFormat = 'verbose_json',
    double temperature = 0.0,
    double temperatureInc = 0.2,
  }) {
    return SchemaBasedSttProvider(
      apiUrl: 'http://$host:$port/inference',
      schema: SttResponseSchema.openAI, // whisper.cpp uses same format as OpenAI
      defaultHeaders: {},
      defaultFields: {
        'temperature': temperature.toString(),
        'temperature_inc': temperatureInc.toString(),
        'response_format': responseFormat,
      },
      audioFieldName: 'file',
      requestBodyType: SttRequestBodyType.multipartForm,
    );
  }

  /// OpenAI GPT-4o Transcribe with speaker diarization
  /// ref: https://platform.openai.com/docs/models/gpt-4o-transcribe-diarize
  factory SchemaBasedSttProvider.openAIDiarize({required String apiKey, String language = 'en'}) {
    return SchemaBasedSttProvider(
      apiUrl: 'https://api.openai.com/v1/audio/transcriptions',
      schema: SttResponseSchema.openAIDiarize,
      defaultHeaders: {'Authorization': 'Bearer $apiKey'},
      defaultFields: {
        'model': 'gpt-4o-transcribe-diarize',
        'language': language,
        'response_format': 'diarized_json',
        'chunking_strategy': 'auto',
      },
      audioFieldName: 'file',
    );
  }

  /// Uploads the audio for providers that take a file URL. A failed step throws so polling keeps
  /// the audio: nothing was transcribed yet, so nothing was billed.
  Future<String> _uploadAudio(Uint8List audioBytes) async {
    try {
      // Step 1: Upload to get presigned URL
      final initResponse = await _client
          .post(
            Uri.parse(fileUploadConfig!.fileUploadUrl),
            headers: fileUploadConfig!.fileUploadHeaders,
            body: jsonEncode(fileUploadConfig!.fileUploadBody),
          )
          .timeout(const Duration(seconds: 30));

      if (initResponse.statusCode != 200) {
        Logger.debug('[SchemaSTT] Upload init error: ${initResponse.statusCode} - ${initResponse.body}');
        throw SttProviderFailure.fromStatus(
          initResponse.statusCode,
          retryAfterHeader: initResponse.headers['retry-after'],
        );
      }

      final initData = jsonDecode(initResponse.body);
      final uploadUrl = JsonPathNavigator.getString(initData, fileUploadConfig!.uploadUrlPath);
      final fileUrl = JsonPathNavigator.getString(initData, fileUploadConfig!.fileUrlPath);

      if (uploadUrl == null || fileUrl == null) {
        Logger.debug('[SchemaSTT] Failed to parse upload URLs');
        throw const SttProviderFailure(SttFailureKind.retryable, 'upload_init_unreadable');
      }

      final method = fileUploadConfig!.uploadMethod.toUpperCase() == 'PUT' ? 'PUT' : 'POST';
      final uploadResponse = await _sendAudio(
        (abort) => http.AbortableRequest(method, Uri.parse(uploadUrl), abortTrigger: abort)
          ..headers['Content-Type'] = fileUploadConfig!.uploadContentType
          ..bodyBytes = audioBytes,
        minimum: const Duration(seconds: 60),
      );

      if (uploadResponse.statusCode != 200 && uploadResponse.statusCode != 201) {
        Logger.debug('[SchemaSTT] Upload error: ${uploadResponse.statusCode}');
        throw SttProviderFailure.fromStatus(
          uploadResponse.statusCode,
          retryAfterHeader: uploadResponse.headers['retry-after'],
        );
      }

      return fileUrl;
    } catch (e) {
      Logger.debug('[SchemaSTT] Upload exception: $e');
      rethrow;
    }
  }

  /// Cover both upload and response streaming with one deadline. A timeout
  /// alone would leave the previous request running alongside a later retry.
  Future<http.Response> _sendAudio(
    http.BaseRequest Function(Future<void>) build, {
    Duration minimum = const Duration(seconds: 10),
    int audioLength = 0,
  }) {
    final abort = Completer<void>();
    final request = build(abort.future);
    // A provider such as Fal fetches the audio from a URL in a tiny JSON body.
    final bytes = max(request.contentLength!, audioLength);
    final budget = Duration(seconds: 10, milliseconds: bytes * 1000 ~/ _uploadBytesPerSecond);
    final timeout = budget < minimum ? minimum : (budget > _maxTimeout ? _maxTimeout : budget);
    return _client.send(request).then(http.Response.fromStream).timeout(timeout, onTimeout: () {
      abort.complete();
      throw TimeoutException('Transcription request timed out', timeout);
    });
  }

  /// Retry transient network errors and 5xx responses with short backoff.
  /// On timeout, polling keeps the audio and schedules its own spaced retry.
  Future<http.Response> _sendWithRetry(Future<http.Response> Function() attempt) async {
    for (var i = 0; i < _maxAttempts; i++) {
      final isLastAttempt = i == _maxAttempts - 1;
      try {
        final response = await attempt();
        if (response.statusCode < 500 || isLastAttempt) {
          return response;
        }
        CustomSttLogService.instance.warning(
          'SchemaSTT',
          'HTTP ${response.statusCode}, retrying (${i + 1}/$_maxAttempts)',
        );
      } on TimeoutException {
        rethrow;
      } catch (e) {
        if (isLastAttempt) rethrow;
        CustomSttLogService.instance.warning('SchemaSTT', 'Request failed ($e), retrying (${i + 1}/$_maxAttempts)');
      }
      await Future.delayed(_retryBackoff[i]);
    }
    throw StateError('unreachable');
  }

  /// Length of a 44-byte-header PCM WAV (what the polling transcoders produce), or null when
  /// [bytes] is not one.
  static double? _wavSeconds(Uint8List bytes) {
    if (bytes.length <= 44) return null;
    String tag(int at) => String.fromCharCodes(bytes.sublist(at, at + 4));
    if (tag(0) != 'RIFF' || tag(8) != 'WAVE' || tag(36) != 'data') return null;
    final byteRate = ByteData.sublistView(bytes).getUint32(28, Endian.little);
    if (byteRate == 0) return null;
    return (bytes.length - 44) / byteRate;
  }

  @override
  Future<SttTranscriptionResult?> transcribe(dynamic audioData, {double audioOffsetSeconds = 0}) async {
    final Uint8List audioBytes = audioData is Uint8List ? audioData : Uint8List.fromList(audioData);
    try {
      final uri = Uri.parse(apiUrl);
      http.Response response;

      String? audioUrlFromUpload;
      if (fileUploadConfig != null) {
        audioUrlFromUpload = await _uploadAudio(audioBytes);
      }

      switch (requestBodyType) {
        case SttRequestBodyType.rawBinary:
          response = await _sendWithRetry(
            () => _sendAudio((abort) => http.AbortableRequest('POST', uri, abortTrigger: abort)
              ..headers.addAll(defaultHeaders)
              ..bodyBytes = audioBytes),
          );
          break;

        case SttRequestBodyType.jsonBase64:
          if (jsonBodyBuilder == null) {
            throw Exception('jsonBodyBuilder required for jsonBase64 request type');
          }
          final audioInput = audioUrlFromUpload ?? base64Encode(audioBytes);
          final body = jsonEncode(jsonBodyBuilder!(audioInput));
          response = await _sendWithRetry(
            () => _sendAudio(
              (abort) => http.AbortableRequest('POST', uri, abortTrigger: abort)
                ..headers.addAll(defaultHeaders)
                ..body = body,
              audioLength: audioBytes.length,
            ),
          );
          break;

        case SttRequestBodyType.multipartForm:
          response = await _sendWithRetry(
            () => _sendAudio((abort) => http.AbortableMultipartRequest('POST', uri, abortTrigger: abort)
              ..headers.addAll(defaultHeaders)
              ..fields.addAll(defaultFields)
              ..files.add(http.MultipartFile.fromBytes(audioFieldName, audioBytes, filename: 'audio.wav'))),
          );
          break;
      }

      if (response.statusCode == 200) {
        final SttTranscriptionResult result;
        try {
          result = SttTranscriptionResult.fromJsonWithSchema(
            jsonDecode(response.body),
            schema,
            audioOffsetSeconds: audioOffsetSeconds,
            audioDurationSeconds: _wavSeconds(audioBytes),
          );
        } catch (_) {
          // The provider answered and may have billed this request. Sending the same audio again
          // every flush would bill it again for the same unreadable answer.
          throw const SttProviderFailure(SttFailureKind.rejected, 'unreadable_response', statusCode: 200);
        }
        CustomSttLogService.instance.info('SchemaSTT', 'Transcription successful');
        return result;
      }

      // Never return null here: polling reads null as "no speech" and discards the audio.
      final errorMsg = 'HTTP ${response.statusCode} - ${response.body}';
      CustomSttLogService.instance.error('SchemaSTT', errorMsg);
      throw SttProviderFailure.fromStatus(response.statusCode, retryAfterHeader: response.headers['retry-after']);
    } catch (e) {
      CustomSttLogService.instance.error('SchemaSTT', 'Exception: $e');
      rethrow;
    }
  }

  @override
  void dispose() {
    _client.close();
  }
}
