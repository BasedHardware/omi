import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/stt_response_schema.dart';
import 'package:omi/models/stt_result.dart';
import 'package:omi/services/sockets/transcription_polling_service.dart';

/// whisper-1 and the gpt-4o transcribe models shut down on 2027-02-26; gpt-transcribe replaces them.
void main() {
  const openAiUrl = 'https://api.openai.com/v1/audio/transcriptions';

  Map<String, String> paramsOf(CustomSttConfig config) => Map<String, String>.from(config.requestConfig['params']);

  Uint8List wav(double seconds) {
    const byteRate = 32000; // 16 kHz, 16-bit, mono
    final data = (seconds * byteRate).round();
    final bytes = ByteData(44 + data);
    void tag(int at, String s) {
      for (var i = 0; i < 4; i++) {
        bytes.setUint8(at + i, s.codeUnitAt(i));
      }
    }

    tag(0, 'RIFF');
    bytes.setUint32(4, 36 + data, Endian.little);
    tag(8, 'WAVE');
    tag(12, 'fmt ');
    bytes.setUint32(16, 16, Endian.little);
    bytes.setUint16(20, 1, Endian.little);
    bytes.setUint16(22, 1, Endian.little);
    bytes.setUint32(24, 16000, Endian.little);
    bytes.setUint32(28, byteRate, Endian.little);
    bytes.setUint16(32, 2, Endian.little);
    bytes.setUint16(34, 16, Endian.little);
    tag(36, 'data');
    bytes.setUint32(40, data, Endian.little);
    return bytes.buffer.asUint8List();
  }

  group('OpenAI provider request', () {
    test('defaults to gpt-transcribe with json output and a languages[] list', () {
      final config = SttProviderConfig.get(SttProvider.openai);
      expect(config.defaultModel, 'gpt-transcribe');
      expect(config.supportedModels, ['gpt-transcribe']);

      final params = config.buildRequestConfig(apiKey: 'k', language: 'en')['params'] as Map;
      expect(params, {'model': 'gpt-transcribe', 'response_format': 'json', 'languages[]': 'en'});
    });

    test('never sends language, verbose_json or timestamp_granularities', () {
      final params = SttProviderConfig.get(SttProvider.openai).buildRequestConfig(language: 'fr')['params'] as Map;
      expect(params.containsKey('language'), isFalse);
      expect(params.containsKey('timestamp_granularities[]'), isFalse);
      expect(params['response_format'], 'json');
    });

    test('auto-detect, empty and region codes map to a valid ISO-639-1 list or none', () {
      List<String> languagesFor(String language) {
        final params =
            SttProviderConfig.get(SttProvider.openai).buildRequestConfig(language: language)['params'] as Map;
        return params.containsKey('languages[]') ? [params['languages[]'] as String] : [];
      }

      expect(languagesFor('multi'), isEmpty);
      expect(languagesFor('auto'), isEmpty);
      expect(languagesFor(''), isEmpty);
      expect(languagesFor('ko-KR'), ['ko']);
      expect(languagesFor('ZH'), ['zh']);
    });

    test('a retired model name passed in is replaced', () {
      final params = SttProviderConfig.get(SttProvider.openai)
          .buildRequestConfig(language: 'en', model: 'whisper-1')['params'] as Map;
      expect(params['model'], 'gpt-transcribe');
    });

    test('the OpenAI template for custom configs uses gpt-transcribe', () {
      final template = SttProviderConfig.requestTemplates['OpenAI']!;
      expect((template['params'] as Map)['model'], 'gpt-transcribe');
    });

    test('the factory sends the same multipart fields and parses a text-only answer', () async {
      http.BaseRequest? seen;
      String? body;
      final client = MockClient((request) async {
        seen = request;
        body = utf8.decode(request.bodyBytes, allowMalformed: true);
        return http.Response(
          '{"text":" hello there ","languages":[{"code":"en"}],"usage":{"type":"duration","seconds":2}}',
          200,
        );
      });
      final provider = SchemaBasedSttProvider(
        apiUrl: openAiUrl,
        schema: SttResponseSchema.openAI,
        defaultHeaders: const {'Authorization': 'Bearer k'},
        defaultFields: SttProviderConfig.get(SttProvider.openai)
            .buildRequestConfig(language: 'en')['params']
            .cast<String, String>(),
        audioFieldName: 'file',
        client: client,
      );

      final result = await provider.transcribe(wav(2), audioOffsetSeconds: 10);

      expect(seen!.url.toString(), openAiUrl);
      expect(body, contains('name="model"\r\n\r\ngpt-transcribe'));
      expect(body, contains('name="languages[]"\r\n\r\nen'));
      expect(body, contains('name="response_format"\r\n\r\njson'));
      expect(body, isNot(contains('name="language"')));
      expect(body, isNot(contains('timestamp_granularities')));
      expect(result!.segments, hasLength(1));
      expect(result.segments.single.text, 'hello there');
      expect(result.segments.single.start, 10);
      expect(result.segments.single.end, closeTo(12, 0.001), reason: 'one segment spanning the 2 s sent');
    });

    test('SchemaBasedSttProvider.openAI builds gpt-transcribe fields', () {
      final provider = SchemaBasedSttProvider.openAI(apiKey: 'k', language: 'multi');
      expect(provider.defaultFields, {'model': 'gpt-transcribe', 'response_format': 'json'});
      expect(SchemaBasedSttProvider.openAI(apiKey: 'k', model: 'whisper-1', language: 'de').defaultFields, {
        'model': 'gpt-transcribe',
        'response_format': 'json',
        'languages[]': 'de',
      });
    });
  });

  group('text-only responses', () {
    const json = {'text': ' hi '};

    test('the text becomes one segment ending where the sent audio ends', () {
      final result = SttTranscriptionResult.fromJsonWithSchema(
        json,
        SttResponseSchema.openAI,
        audioOffsetSeconds: 3,
        audioDurationSeconds: 4.5,
      );
      expect(result.segments.single.text, 'hi');
      expect(result.segments.single.start, 3);
      expect(result.segments.single.end, 7.5);
    });

    test('without a known length it keeps the schema default', () {
      final result = SttTranscriptionResult.fromJsonWithSchema(json, SttResponseSchema.openAI, audioOffsetSeconds: 3);
      expect(result.segments.single.end, 8);
    });

    test('a non-WAV body keeps the schema default end', () async {
      final client = MockClient((request) async => http.Response('{"text":"x"}', 200));
      final provider = SchemaBasedSttProvider(
        apiUrl: openAiUrl,
        schema: SttResponseSchema.openAI,
        audioFieldName: 'file',
        client: client,
      );
      final result = await provider.transcribe(Uint8List.fromList([1, 2, 3]), audioOffsetSeconds: 1);
      expect(result!.segments.single.end, 6);
    });
  });

  group('saved configs', () {
    CustomSttConfig load(Map<String, dynamic> json) => CustomSttConfig.fromJson(json);

    test('a saved OpenAI config on whisper-1 moves to gpt-transcribe', () {
      final config = load({'provider': 'openai', 'api_key': 'k', 'language': 'es', 'model': 'whisper-1'});
      expect(config.model, 'gpt-transcribe');
      expect(config.requestConfig['url'], openAiUrl);
      expect(paramsOf(config), {'model': 'gpt-transcribe', 'response_format': 'json', 'languages[]': 'es'});
    });

    test('a saved OpenAI config on auto-detect sends no languages', () {
      final config = load({'provider': 'openai', 'language': 'multi', 'model': 'whisper-1'});
      expect(paramsOf(config), {'model': 'gpt-transcribe', 'response_format': 'json'});
    });

    for (final withModel in [false, true]) {
      for (final hint in ['fr-CA', 'auto', 'multi', '']) {
        test('saved language override "$hint" beats the provider default (params.model: $withModel)', () {
          final saved = load({
            'provider': 'openai',
            'model': 'whisper-1',
            'language': 'en',
            'params': {'language': hint, if (withModel) 'model': 'whisper-1'},
          });
          final reloaded = load(saved.toJson());
          expect(reloaded.toJson(), saved.toJson());
          for (final config in [saved, reloaded]) {
            expect(paramsOf(config), {
              'model': 'gpt-transcribe',
              'response_format': 'json',
              if (hint == 'fr-CA') 'languages[]': 'fr',
            });
          }
        });
      }
    }

    test('an explicit new language hint wins over a legacy field and the default', () {
      final config = load({
        'provider': 'openai',
        'language': 'en',
        'model': 'whisper-1',
        'params': {'language': 'fr', 'languages[]': 'es'},
      });
      expect(paramsOf(config), {'model': 'gpt-transcribe', 'response_format': 'json', 'languages[]': 'es'});
    });

    test('custom requests retain explicit auto-detection across migration and reload', () {
      final saved = load({
        'provider': 'custom',
        'language': 'en',
        'url': openAiUrl,
        'params': {'language': 'auto', 'model': 'whisper-1'},
      });
      expect(paramsOf(load(saved.toJson())), {'model': 'gpt-transcribe', 'response_format': 'json'});
    });

    test('auto-detection survives a reload through to the multipart request', () async {
      final saved = load({
        'provider': 'openai',
        'language': 'en',
        'params': {'model': 'whisper-1', 'language': 'auto'},
      });
      final provider = SchemaBasedSttProvider(
        apiUrl: openAiUrl,
        schema: SttResponseSchema.openAI,
        defaultHeaders: const {},
        defaultFields: paramsOf(load(saved.toJson())),
        audioFieldName: 'file',
        client: MockClient((request) async {
          final body = utf8.decode(request.bodyBytes, allowMalformed: true);
          expect(body, contains('name="model"\r\n\r\ngpt-transcribe'));
          expect(body, isNot(contains('name="language"')));
          expect(body, isNot(contains('name="languages[]"')));
          return http.Response('{"text":"bonjour"}', 200);
        }),
      );
      final result = await provider.transcribe(wav(1), audioOffsetSeconds: 0);
      expect(result!.segments.single.text, 'bonjour');
    });

    test('hand-edited request params are moved too', () {
      final config = load({
        'provider': 'openai',
        'model': 'whisper-1',
        'language': 'fr',
        'params': {
          'model': 'whisper-1',
          'language': 'fr',
          'response_format': 'verbose_json',
          'timestamp_granularities[]': 'segment',
          'temperature': '0.2',
        },
      });
      expect(config.params, {
        'model': 'gpt-transcribe',
        'response_format': 'json',
        'temperature': '0.2',
        'languages[]': 'fr',
      });
      expect(paramsOf(config), config.params);
    });

    test('gpt-4o transcribe models are retired as well', () {
      for (final name in ['gpt-4o-transcribe', 'gpt-4o-mini-transcribe', 'gpt-4o-mini-transcribe-2025-12-15']) {
        final config = load({
          'provider': 'custom',
          'url': openAiUrl,
          'params': {'model': name, 'language': 'en', 'response_format': 'json'},
        });
        expect(paramsOf(config)['model'], 'gpt-transcribe', reason: name);
      }
    });

    test('the custom provider default language never travels next to languages[]', () {
      final config = load({
        'provider': 'custom',
        'language': 'en',
        'url': openAiUrl,
        'params': {'model': 'whisper-1', 'response_format': 'verbose_json', 'timestamp_granularities[]': 'segment'},
      });
      final params = paramsOf(config);
      expect(params.containsKey('language'), isFalse);
      expect(params['languages[]'], 'en');
      expect(params['model'], 'gpt-transcribe');
      expect(params['response_format'], 'json');
    });

    test('migration is idempotent and keeps the config identity stable', () {
      final once = load({'provider': 'openai', 'model': 'whisper-1', 'language': 'en'});
      final twice = load(once.toJson());
      expect(twice.toJson(), once.toJson());
      expect(twice.sttConfigId, once.sttConfigId);
    });

    group('self-hosted servers are untouched', () {
      test('a custom endpoint that names whisper-1', () {
        final saved = {
          'provider': 'custom',
          'language': 'en',
          'model': 'whisper-1',
          'url': 'http://192.168.1.20:9000/v1/audio/transcriptions',
          'params': {
            'model': 'whisper-1',
            'language': 'en',
            'response_format': 'verbose_json',
            'timestamp_granularities[]': 'segment',
          },
        };
        final config = load(saved);
        expect(config.model, 'whisper-1');
        expect(config.params, saved['params']);
        expect(paramsOf(config), saved['params']);
        expect(config.requestConfig['url'], saved['url']);
      });

      test('a proxy on another host with the OpenAI path', () {
        final config = load({
          'provider': 'custom',
          'url': 'https://openai.example.com/v1/audio/transcriptions',
          'params': {'model': 'whisper-1', 'language': 'de', 'response_format': 'verbose_json'},
        });
        expect(config.params, {'model': 'whisper-1', 'language': 'de', 'response_format': 'verbose_json'});
        expect(paramsOf(config)['model'], 'whisper-1');
      });

      test('the OpenAI provider pointed at a self-hosted URL', () {
        final config = load({
          'provider': 'openai',
          'model': 'whisper-1',
          'language': 'en',
          'url': 'http://localhost:8000/v1/audio/transcriptions',
        });
        expect(config.model, 'whisper-1');
        expect(paramsOf(config)['model'], 'whisper-1');
        expect(paramsOf(config), {
          'model': 'whisper-1',
          'language': 'en',
          'response_format': 'verbose_json',
          'timestamp_granularities[]': 'segment',
        });
      });

      test('local whisper keeps its whisper.cpp params', () {
        final config = load({'provider': 'localWhisper', 'language': 'en', 'host': '10.0.0.5', 'port': 8080});
        expect(config.model, isNull);
        expect(paramsOf(config)['response_format'], 'verbose_json');
        expect(paramsOf(config)['language'], 'en');
      });

      test('the custom provider defaults keep sending language', () {
        final config = load({'provider': 'custom', 'language': 'en'});
        expect(paramsOf(config), {'language': 'en'});
      });
    });
  });

  group('OpenAI diarization retirement', () {
    const retired = 'gpt-4o-transcribe-diarize';

    test('only standard OpenAI is offered in the picker and templates', () {
      final providers = SttProviderConfig.allProviders.map((p) => p.provider);
      expect(providers, contains(SttProvider.openai));
      expect(providers, isNot(contains(SttProvider.openaiDiarize)));
      expect(SttResponseSchema.templates, isNot(contains('OpenAI Diarize')));
    });

    test('provider alone migrates without changing credentials or audio sharing', () {
      final config = load({
        'provider': 'openaiDiarize',
        'api_key': 'key',
        'language': 'fr-CA',
        'send_raw_audio_to_omi': false,
      });
      expect(config.provider, SttProvider.openai);
      expect(config.requestConfig['headers'], {'Authorization': 'Bearer key'});
      expect(config.sendRawAudioToOmi, isFalse);
      expect(paramsOf(config), {'model': 'gpt-transcribe', 'languages[]': 'fr', 'response_format': 'json'});
      expect(load(config.toJson()).toJson(), config.toJson());
    });

    for (final provider in ['openaiDiarize', 'openai', 'custom']) {
      for (final nested in [true, false]) {
        test('$provider migrates a retired model in ${nested ? 'params' : 'the top level'}', () {
          final config = load({
            'provider': provider,
            'url': openAiUrl,
            if (!nested) 'model': retired,
            'schema': SttResponseSchema.openAIDiarize.toJson(),
            'params': {
              if (nested) 'model': retired,
              'response_format': 'diarized_json',
              'language': 'auto',
              'chunking_strategy': 'auto',
              'known_speaker_names[]': 'A',
              'known_speaker_references[]': 'ref',
            },
          });
          expect(config.model, 'gpt-transcribe');
          expect(config.schema, SttResponseSchema.openAI);
          expect(paramsOf(load(config.toJson())), {'model': 'gpt-transcribe', 'response_format': 'json'});
        });
      }
    }

    test('a legacy provider pointed at another host keeps its request and speaker schema', () {
      final config = load({'provider': 'openaiDiarize', 'url': 'https://example.org/v1/audio/transcriptions'});
      expect(config.provider, SttProvider.openaiDiarize);
      expect(config.schema, SttResponseSchema.openAIDiarize);
      final selected =
          SttProviderConfig.forSelection(config.provider).singleWhere((p) => p.provider == config.provider);
      final template = CustomSttConfig.getFullTemplateJson(selected.provider);
      final saved = load({...config.toJson(), 'schema': template['response_schema']});
      expect(saved.schema.segmentsSpeakerField, 'speaker');
      expect(saved.schema.textPath, 'text');
      expect(saved.requestConfig, config.requestConfig);
      expect(
          SttProviderConfig.forSelection(SttProvider.openai).map((p) => p.provider), isNot(contains(config.provider)));
      expect(paramsOf(config), {
        'model': retired,
        'language': 'en',
        'response_format': 'diarized_json',
        'chunking_strategy': 'auto',
      });
    });
  });
}

CustomSttConfig load(Map<String, dynamic> json) => CustomSttConfig.fromJson(json);
