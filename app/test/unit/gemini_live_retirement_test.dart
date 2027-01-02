import 'package:flutter_test/flutter_test.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';

/// gemini-2.5-flash-native-audio-preview-12-2025 shuts down on 2027-03-31; gemini-live-1 replaces it.
void main() {
  const retired = 'gemini-2.5-flash-native-audio-preview-12-2025';

  CustomSttConfig load(Map<String, dynamic> json) => CustomSttConfig.fromJson(json);

  test('offers and defaults to gemini-live-1', () {
    final config = SttProviderConfig.get(SttProvider.geminiLive);
    expect(config.defaultModel, 'gemini-live-1');
    expect(config.supportedModels, ['gemini-live-1']);
    expect(config.buildRequestConfig(apiKey: 'k', model: retired)['params']['model'], 'gemini-live-1');
  });

  test('a saved config on the retired model moves and keeps everything else', () {
    final saved = {
      ...const CustomSttConfig(
        provider: SttProvider.geminiLive,
        apiKey: 'own-key',
        language: 'es',
        model: retired,
        params: {'model': retired, 'language': 'es'},
        sendRawAudioToOmi: false,
      ).toJson(),
    };
    final config = load(saved);

    expect(config.toJson(), {
      ...saved,
      'model': 'gemini-live-1',
      'params': {'model': 'gemini-live-1', 'language': 'es'},
    });
    expect(load(config.toJson()).toJson(), config.toJson());
  });

  test('a saved config that names no model uses the new default', () {
    final config = load({'provider': 'geminiLive', 'api_key': 'own-key'});
    expect(config.model, isNull);
    expect(config.effectiveModel, 'gemini-live-1');
  });

  test('a model Google still serves, and other providers, are untouched', () {
    expect(load({'provider': 'geminiLive', 'model': 'gemini-4-live'}).effectiveModel, 'gemini-4-live');
    expect(load({'provider': 'customLive', 'model': retired}).model, retired);
  });
}
