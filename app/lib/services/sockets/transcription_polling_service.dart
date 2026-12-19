import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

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

  // A single custom-STT request used to hang for a full 60s
  // before failing, which made every buffered chunk feel like a freeze
  // during an outage. Fail fast and retry a couple of times with backoff
  // instead — most transient blips (a dropped LAN packet, a slow cold
  // start) resolve within a retry or two, and a real outage now surfaces in
  // well under 60s per chunk instead of after it.
  static const _requestTimeout = Duration(seconds: 10);
  static const _maxAttempts = 3;
  static const _retryBackoff = [Duration(seconds: 1), Duration(seconds: 2)];

  // A fixed 10s deadline cannot carry a minute of WAV (about 1.9 MB) over a weak uplink: every
  // attempt timed out mid-upload and was sent again, so a backlog went out over and over (#28560).
  // The deadline now grows with the body at a slow-cellular rate, up to a ceiling.
  static const _minUploadBytesPerSecond = 32 * 1024;
  static const _maxRequestTimeout = Duration(seconds: 120);

  @visibleForTesting
  static Duration timeoutForBody(int bodyBytes) {
    final timeout = _requestTimeout + Duration(milliseconds: bodyBytes * 1000 ~/ _minUploadBytesPerSecond);
    return timeout > _maxRequestTimeout ? _maxRequestTimeout : timeout;
  }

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

  factory SchemaBasedSttProvider.openAI({required String apiKey, String model = 'whisper-1', String language = 'en'}) {
    return SchemaBasedSttProvider(
      apiUrl: 'https://api.openai.com/v1/audio/transcriptions',
      schema: SttResponseSchema.openAI,
      defaultHeaders: {'Authorization': 'Bearer $apiKey'},
      defaultFields: {
        'model': model,
        'language': language,
        'response_format': 'verbose_json',
        'timestamp_granularities[]': 'segment',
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
  }) {
    return SchemaBasedSttProvider(
      apiUrl: 'https://fal.run/fal-ai/wizper',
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

      final uploadMethod = fileUploadConfig!.uploadMethod.toUpperCase() == 'PUT' ? 'PUT' : 'POST';
      final uploadResponse = await _sendAbortable(
        (abortTrigger) => http.AbortableRequest(uploadMethod, Uri.parse(uploadUrl), abortTrigger: abortTrigger)
          ..headers['Content-Type'] = fileUploadConfig!.uploadContentType
          ..bodyBytes = audioBytes,
        timeoutForBody(audioBytes.length),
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

  /// Retries [attempt] on network exceptions (including the 10s timeout
  /// above) and 5xx responses, with a short backoff between tries. 4xx
  /// responses are returned immediately — retrying a bad request/auth error
  /// would not help. Rethrows/returns the last outcome once attempts run out.
  ///
  /// A timeout is not retried here: the body did not get through in time, and sending it again at
  /// once only spends the same upload again. Polling keeps the audio and retries with backoff.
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
      } on TimeoutException catch (e) {
        CustomSttLogService.instance.warning('SchemaSTT', 'Request timed out ($e), not retrying in this call');
        rethrow;
      } catch (e) {
        if (isLastAttempt) rethrow;
        CustomSttLogService.instance.warning('SchemaSTT', 'Request failed ($e), retrying (${i + 1}/$_maxAttempts)');
      }
      await Future.delayed(_retryBackoff[i]);
    }
    throw StateError('unreachable');
  }

  /// Sends [build]'s request and reads the whole response within [timeout]. When the deadline
  /// passes the request is aborted, not just abandoned: `Future.timeout` alone leaves the upload
  /// running, so the next attempt would upload the same body alongside it.
  Future<http.Response> _sendAbortable(
    http.BaseRequest Function(Future<void> abortTrigger) build,
    Duration timeout,
  ) async {
    final abort = Completer<void>();
    final timer = Timer(timeout, () {
      if (!abort.isCompleted) abort.complete();
    });
    try {
      final response = _client.send(build(abort.future)).then(http.Response.fromStream);
      return await response.timeout(timeout, onTimeout: () {
        // Clients that ignore the abort trigger still must not hold the caller past its deadline.
        response.ignore();
        throw TimeoutException('STT request exceeded its deadline', timeout);
      });
    } on http.RequestAbortedException {
      throw TimeoutException('STT request exceeded its deadline', timeout);
    } finally {
      timer.cancel();
    }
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
            () => _sendAbortable(
              (abortTrigger) => http.AbortableRequest('POST', uri, abortTrigger: abortTrigger)
                ..headers.addAll(defaultHeaders)
                ..bodyBytes = audioBytes,
              timeoutForBody(audioBytes.length),
            ),
          );
          break;

        case SttRequestBodyType.jsonBase64:
          if (jsonBodyBuilder == null) {
            throw Exception('jsonBodyBuilder required for jsonBase64 request type');
          }
          final audioInput = audioUrlFromUpload ?? base64Encode(audioBytes);
          final jsonBody = utf8.encode(jsonEncode(jsonBodyBuilder!(audioInput)));
          response = await _sendWithRetry(
            () => _sendAbortable(
              (abortTrigger) => http.AbortableRequest('POST', uri, abortTrigger: abortTrigger)
                ..headers.addAll(defaultHeaders)
                ..headers.putIfAbsent('content-type', () => 'text/plain; charset=utf-8')
                ..bodyBytes = jsonBody,
              timeoutForBody(jsonBody.length),
            ),
          );
          break;

        case SttRequestBodyType.multipartForm:
          // BaseRequest.send() (no receiver) spins up its own throwaway http.Client() instead of
          // using this provider's _client, bypassing both the injected test client and (in
          // practice) any client-level config. _sendAbortable routes it through _client.
          response = await _sendWithRetry(
            () => _sendAbortable(
              (abortTrigger) => http.AbortableMultipartRequest('POST', uri, abortTrigger: abortTrigger)
                ..headers.addAll(defaultHeaders)
                ..fields.addAll(defaultFields)
                ..files.add(http.MultipartFile.fromBytes(audioFieldName, audioBytes, filename: 'audio.wav')),
              timeoutForBody(audioBytes.length),
            ),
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
