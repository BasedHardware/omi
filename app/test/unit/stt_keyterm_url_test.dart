import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/sockets/transcription_service.dart';

const _deepgramLive = 'wss://api.deepgram.com/v1/listen';

void main() {
  group('buildUrlWithParams keyterm', () {
    test('a single keyterm produces the same URL as a plain query param', () {
      final params = {'model': 'nova-3', 'keyterm': 'Omi pendant'};
      final url = TranscriptSocketServiceFactory.buildUrlWithParams(_deepgramLive, params);

      expect(url, Uri.parse(_deepgramLive).replace(queryParameters: params).toString());
      expect(Uri.parse(url).queryParametersAll['keyterm'], ['Omi pendant']);
    });

    test('a | separated keyterm becomes one keyterm param per term', () {
      final url = TranscriptSocketServiceFactory.buildUrlWithParams(
        _deepgramLive,
        {'model': 'nova-3', 'keyterm': 'Edith|Jarvis|living room lights'},
      );

      expect(Uri.parse(url).queryParametersAll['keyterm'], ['Edith', 'Jarvis', 'living room lights']);
      expect(url, contains('keyterm=Edith&keyterm=Jarvis&keyterm=living+room+lights'));
    });

    test('terms are trimmed, empties dropped and each term URL-encoded', () {
      final url = TranscriptSocketServiceFactory.buildUrlWithParams(
        _deepgramLive,
        {'keyterm': ' Edith | |Acme, Inc.&Co || '},
      );

      expect(Uri.parse(url).queryParametersAll['keyterm'], ['Edith', 'Acme, Inc.&Co']);
      expect(url, contains('keyterm=Acme%2C+Inc.%26Co'));
    });

    test('other params, including ones holding |, stay untouched', () {
      final url = TranscriptSocketServiceFactory.buildUrlWithParams(
        '$_deepgramLive?encoding=linear16',
        {'model': 'nova-3', 'search': 'a|b', 'keyterm': 'Edith|Jarvis'},
      );
      final query = Uri.parse(url).queryParametersAll;

      expect(query['encoding'], ['linear16']);
      expect(query['model'], ['nova-3']);
      expect(query['search'], ['a|b']);
      expect(query['keyterm'], ['Edith', 'Jarvis']);
    });
  });
}
