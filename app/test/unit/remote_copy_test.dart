import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/remote_copy/remote_copy.dart';

const _catalog = RemoteCopyCatalog(
  plain: {'homeTitle', 'homeBody'},
  placeholders: {
    'greeting': ['name'],
    'progress': ['done', 'total'],
  },
  excluded: {'itemCount'},
);

RemoteCopy _parse(Object? payload, {String uid = 'user-a'}) => RemoteCopy.parse(payload, uid: uid, catalog: _catalog);

/// The documented rule, computed without the code under test.
({bool enrolled, int arm}) _expected(String seed, String uid, num percent, int arms) {
  final hex = sha256.convert(utf8.encode('$seed:$uid')).toString();
  return (
    enrolled: int.parse(hex.substring(0, 8), radix: 16) % 10000 < (percent * 100).round(),
    arm: int.parse(hex.substring(8, 16), radix: 16) % arms,
  );
}

void main() {
  tearDown(() => RemoteCopy.onExposure = null);

  group('parsing', () {
    test('a plain entry serves its text and reports nothing refused', () {
      final copy = _parse({
        'homeTitle': {'en': 'Welcome back', 'es': 'Bienvenido'},
      });
      expect(copy.text('homeTitle', 'en'), 'Welcome back');
      expect(copy.text('homeTitle', 'es'), 'Bienvenido');
      expect(copy.rejections, isEmpty);
      expect(copy.owner, 'user-a');
    });

    test('a JSON string payload is decoded', () {
      expect(_parse('{"homeTitle":{"en":"Hi"}}').text('homeTitle', 'en'), 'Hi');
    });

    test('a payload that is not a JSON object is refused whole', () {
      for (final payload in <Object?>['not json', '[1]', 7, null, const <Object?>[]]) {
        final copy = _parse(payload);
        expect(copy.isEmpty, isTrue, reason: '$payload');
        expect(copy.rejections, {RemoteCopyRejection.parseError: 1}, reason: '$payload');
      }
    });

    test('more entries than the cap, or no account, is refused whole', () {
      final many = {
        for (var i = 0; i <= RemoteCopy.maxEntries; i++) 'k$i': {'en': 'x'}
      };
      expect(_parse(many).rejections, {RemoteCopyRejection.parseError: 1});
      expect(
          _parse({
            'homeTitle': {'en': 'Hi'}
          }, uid: '')
              .isEmpty,
          isTrue);
    });

    test('an unknown key and a plural or formatted message keep the built-in text', () {
      final copy = _parse({
        'noSuchKey': {'en': 'x'},
        'itemCount': {'en': '{count} items'},
        'homeTitle': {'en': 'Kept'},
      });
      expect(copy.text('noSuchKey', 'en'), isNull);
      expect(copy.text('itemCount', 'en'), isNull);
      expect(copy.text('homeTitle', 'en'), 'Kept');
      expect(copy.rejections, {RemoteCopyRejection.unknownKey: 1, RemoteCopyRejection.notOverridable: 1});
    });

    test('a wrong type, an empty text and an over-long text each fall back', () {
      final copy = _parse({
        'homeTitle': 'a bare string',
        'homeBody': {'en': 5, 'es': '  ', 'fr': 'x' * (RemoteCopy.defaultMaxChars + 1), 'de': 'Gut'},
      });
      expect(copy.text('homeTitle', 'en'), isNull);
      expect(copy.text('homeBody', 'de'), 'Gut');
      expect(copy.text('homeBody', 'es'), isNull, reason: 'no en text to fall back to');
      expect(copy.rejections, {
        RemoteCopyRejection.wrongType: 2,
        RemoteCopyRejection.empty: 1,
        RemoteCopyRejection.tooLong: 1,
      });
    });

    test('the cap is 200 characters unless the entry sets max_chars', () {
      final long = 'x' * 300;
      expect(
          _parse({
            'homeBody': {'en': long}
          }).rejections,
          {RemoteCopyRejection.tooLong: 1});
      expect(
          _parse({
            'homeBody': {'en': long, 'max_chars': 300}
          }).text('homeBody', 'en'),
          long);
      expect(
        _parse({
          'homeBody': {'en': 'x', 'max_chars': RemoteCopy.maxCharsCeiling + 1}
        }).rejections,
        {RemoteCopyRejection.wrongType: 1},
      );
    });

    test('a misspelt field voids the entry instead of widening it', () {
      final copy = _parse({
        'homeTitle': {'en': 'Hi', 'pecent': 10},
        'homeBody': {'en': 'Hi', 'percent': 10},
      });
      expect(copy.isEmpty, isTrue);
      expect(copy.rejections, {RemoteCopyRejection.wrongType: 2});
    });
  });

  group('placeholders', () {
    test('an override takes the same placeholders in any order', () {
      final copy = _parse({
        'greeting': {'en': 'Hey {name}!'},
        'progress': {'en': '{total} total, {done} done, {done} to go'},
      });
      expect(copy.format('greeting', 'en', ['Ana']), 'Hey Ana!');
      expect(copy.format('progress', 'en', [2, 5]), '5 total, 2 done, 2 to go');
    });

    test('a differing placeholder set is refused', () {
      final copy = _parse({
        'greeting': {
          'en': 'Hey there',
          'es': 'Hola {name} {extra}',
          'fr': 'Salut {nom}',
          'de': 'Hallo {name} {',
          'it': '{name, select, other{x}}',
        },
        'homeTitle': {'en': 'Hi {name}'},
      });
      expect(copy.isEmpty, isTrue);
      expect(copy.rejections, {RemoteCopyRejection.placeholderMismatch: 6});
    });
  });

  group('locale', () {
    test('current locale, then en, then the built-in text', () {
      final copy = _parse({
        'homeTitle': {'en': 'English', 'pt': 'Português'},
        'homeBody': {'es': 'Solo español'},
      });
      expect(copy.text('homeTitle', 'pt'), 'Português');
      expect(copy.text('homeTitle', 'pt_BR'), 'Português');
      expect(copy.text('homeTitle', 'ja'), 'English');
      expect(copy.text('homeBody', 'ja'), isNull);
      expect(copy.text('homeBody', 'en'), isNull);
    });

    test('en_fallback false keeps other languages on their built-in text', () {
      final copy = _parse({
        'homeTitle': {'en': 'English', 'en_fallback': false},
      });
      expect(copy.text('homeTitle', 'en'), 'English');
      expect(copy.text('homeTitle', 'ja'), isNull);
    });

    test('a hyphenated locale key is read as the underscore form', () {
      expect(
          _parse({
            'homeTitle': {'pt-BR': 'Oi'}
          }).text('homeTitle', 'pt_BR'),
          'Oi');
    });
  });

  group('tests', () {
    Map<String, Object?> split({num? percent, String? test}) => {
          'homeTitle': {
            'variants': {
              'short': {'en': 'Short'},
            },
            if (percent != null) 'percent': percent,
            if (test != null) 'test': test,
          },
        };

    test('bucketing follows the documented sha256 rule', () {
      for (var i = 0; i < 300; i++) {
        final uid = 'uid-$i';
        for (final percent in [0, 12.5, 50, 100]) {
          expect(RemoteCopy.bucket('seed', uid, percent, 3), _expected('seed', uid, percent, 3));
        }
      }
    });

    test('enrolled accounts split evenly between control and each variant', () {
      final seen = <String?, int>{};
      for (var i = 0; i < 4000; i++) {
        final uid = 'uid-$i';
        final text = _parse(split(), uid: uid).text('homeTitle', 'en');
        seen[text] = (seen[text] ?? 0) + 1;
        final draw = _expected('homeTitle', uid, 100, 2);
        expect(text, draw.arm == 1 ? 'Short' : null, reason: 'the l10n key seeds a test that names none');
      }
      expect(seen[null], inInclusiveRange(1850, 2150));
      expect(seen['Short'], inInclusiveRange(1850, 2150));
    });

    test('percent enrolls that share and the rest keep the plain text', () {
      var enrolled = 0;
      for (var i = 0; i < 4000; i++) {
        final uid = 'uid-$i';
        final exposures = <String>[];
        RemoteCopy.onExposure = (test, arm) {
          exposures.add(arm);
          return true;
        };
        _parse(split(percent: 20), uid: uid).text('homeTitle', 'en');
        enrolled += exposures.length;
        expect(exposures.length, _expected('homeTitle', uid, 20, 2).enrolled ? 1 : 0);
      }
      expect(enrolled, inInclusiveRange(700, 900));
      expect(_parse(split(percent: 0)).isEmpty, isTrue);
    });

    test('entries naming the same test put an account in the same arm', () {
      for (var i = 0; i < 200; i++) {
        final copy = _parse({
          for (final key in ['homeTitle', 'homeBody'])
            key: {
              'test': 'mobile-copy-home-v1',
              'variants': {
                'b': {'en': 'B'},
              },
            },
        }, uid: 'uid-$i');
        expect(copy.text('homeTitle', 'en'), copy.text('homeBody', 'en'));
      }
    });

    test('an exposure is recorded once, for control too, and never for a plain override', () {
      final calls = <String>[];
      RemoteCopy.onExposure = (test, arm) {
        calls.add('$test=$arm');
        return true;
      };
      final arms = <String>{};
      for (var i = 0; i < 40; i++) {
        calls.clear();
        final copy = _parse({
          ...split(test: 'mobile-copy-home-v1'),
          'homeBody': {'en': 'Plain'},
        }, uid: 'uid-$i');
        expect(calls, isEmpty, reason: 'nothing is recorded before the text is read');
        copy.text('homeBody', 'en');
        expect(calls, isEmpty);
        final shown = copy.text('homeTitle', 'en');
        copy.text('homeTitle', 'en');
        expect(calls, [shown == null ? 'mobile-copy-home-v1=control' : 'mobile-copy-home-v1=short']);
        arms.add(calls.single);
      }
      expect(arms, hasLength(2));
    });

    test('a test without a name reports under the flag and the l10n key', () {
      final calls = <String>[];
      RemoteCopy.onExposure = (test, arm) {
        calls.add(test);
        return true;
      };
      _parse(split()).text('homeTitle', 'en');
      expect(calls, ['mobile-remote-copy.homeTitle']);
    });

    test('an exposure the recorder cannot take yet is offered again', () {
      var ready = false;
      var calls = 0;
      RemoteCopy.onExposure = (test, arm) {
        calls++;
        return ready;
      };
      final copy = _parse(split());
      copy.text('homeTitle', 'en');
      copy.text('homeTitle', 'en');
      expect(calls, 2);
      ready = true;
      copy.text('homeTitle', 'en');
      copy.text('homeTitle', 'en');
      expect(calls, 3);
    });

    test('a reader whose language no arm covers is not in the test', () {
      var calls = 0;
      RemoteCopy.onExposure = (test, arm) {
        calls++;
        return true;
      };
      final copy = _parse({
        'homeTitle': {
          'ja': 'Plain Japanese',
          'en_fallback': false,
          'variants': {
            'short': {'en': 'Short'},
          },
        },
      });
      expect(copy.text('homeTitle', 'ja'), 'Plain Japanese');
      expect(calls, 0);
    });

    test('control shows the plain text, or its own when the payload gives one', () {
      String? control;
      for (var i = 0; control == null; i++) {
        if (_expected('homeTitle', 'uid-$i', 100, 2).arm == 0) control = 'uid-$i';
      }
      Object entry(Object? own) => {
            'homeTitle': {
              'en': 'Plain',
              'variants': {
                'short': {'en': 'Short'},
                if (own != null) 'control': own,
              },
            },
          };
      expect(_parse(entry(null), uid: control).text('homeTitle', 'en'), 'Plain');
      expect(_parse(entry({'en': 'Baseline'}), uid: control).text('homeTitle', 'en'), 'Baseline');
    });

    test('a refused text or a bad arm voids the whole test', () {
      final copy = _parse({
        'greeting': {
          'en': 'Hi {name}',
          'variants': {
            'b': {'en': 'Hi there'},
          },
        },
        'homeTitle': {
          'variants': {'Bad Arm': <String, Object?>{}},
        },
        'homeBody': {'variants': <String, Object?>{}},
      });
      expect(copy.isEmpty, isTrue);
      expect(copy.rejections, {RemoteCopyRejection.placeholderMismatch: 1, RemoteCopyRejection.wrongType: 2});
    });
  });
}
