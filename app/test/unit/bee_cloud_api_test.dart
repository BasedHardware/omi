import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:omi/services/devices/connectors/bee_cloud_api.dart';

// Vectors generated with Python's `cryptography` package, reproducing
// the Bee app's derivation byte-for-byte:
//   PBKDF2-HMAC-SHA512(normalized passphrase, "bee-mnemonic-seed-v2", 210000, 64)
//     -> HKDF-SHA256(salt "bee-hkdf-salt-v2", info "bee-aes-key-v2", 32)
//     -> AES-256-GCM open of [IV(12)][ciphertext][tag(16)].
// The GCM blob encrypts {"x-bee-proof":"PROOF-abc123","x-bee-secret":"SECRET-xyz789",...}.

const vPassphrase = '  Abandon  Ability\nABLE able ';
const vNormalized = 'abandon ability able able';
const vAesKeyHex = '552875c7c5a4545607d15b226867ed7f8cc109a3946647bdd131ac7c13229785';
const vBlobB64 =
    'AAECAwQFBgcICQoLT/EDwR8VfuucDdTpTgpke5I60cp+DTgzR1ZtVI3yKI3WUqifhClc30Dgxi++GsoeoZBD0HyjPEJBZYR5a4tkVGIG3YEjY35HT88lulUU1Chekf40eb3E/cs+eN+aMC+n23fU7A==';
// Legacy derivation vector, also from Python's `cryptography` package:
//   PBKDF2-HMAC-SHA256("abandon ability able able", "bee-mnemonic-seed-v1", 120000, 32)
// and a GCM blob of {"x-bee-proof":"PROOF-legacy1","x-bee-secret":"SECRET-legacy2"}.
const vLegacyKeyHex = '99d5ac5481ccaedd7bb845d58d10ac2cd3f1258678f89220325f52ef9510c4a3';
const vLegacyBlobB64 =
    'AAECAwQFBgcICQoLILI7epmQTxL/SqcOdW+tW4G34JenyB7xLZQbnBiMjmYJzoYAKwt9jTx0TR+vIZe+sT5c7fOGedkgI3PgBVjVMMhgB8NETHFFnd20fsQ1IA==';
const vProof = 'PROOF-abc123';
const vSecret = 'SECRET-xyz789';

List<int> _hex(String s) => [for (var i = 0; i < s.length; i += 2) int.parse(s.substring(i, i + 2), radix: 16)];

void main() {
  group('passphrase normalization', () {
    test('trims, lowercases and collapses whitespace', () {
      expect(beeNormalizePassphrase(vPassphrase), vNormalized);
      expect(beeNormalizePassphrase('  ONE\t two   three\n'), 'one two three');
      expect(beeNormalizePassphrase('one\r\ntwo'), 'one two');
    });
  });

  group('mnemonic key derivation', () {
    test('PBKDF2-SHA512 then HKDF-SHA256 matches the Python vector', () async {
      final key = await beeMnemonicAesKey(vPassphrase);
      expect(key, _hex(vAesKeyHex));
    }, timeout: const Timeout(Duration(minutes: 2)));

    test('an unnormalized but equivalent passphrase derives the same key', () async {
      final key = await beeMnemonicAesKey('abandon ability able able');
      expect(key, _hex(vAesKeyHex));
    }, timeout: const Timeout(Duration(minutes: 2)));
  });

  group('recovery blob decrypt and proof/secret', () {
    test('GCM open yields the JSON plaintext', () async {
      final clear = await beeGcmOpen(base64.decode(vBlobB64), _hex(vAesKeyHex));
      final obj = jsonDecode(utf8.decode(clear)) as Map;
      expect(obj['x-bee-proof'], vProof);
      expect(obj['x-bee-secret'], vSecret);
    });

    test('deriveProofSecret returns the account proof and secret', () async {
      final ps = await beeDeriveProofSecret(passphrase: vPassphrase, recoveryBlob: base64.decode(vBlobB64));
      expect(ps.proof, vProof);
      expect(ps.secret, vSecret);
    }, timeout: const Timeout(Duration(minutes: 2)));

    test('the legacy key matches the Python vector', () async {
      expect(await beeLegacyMnemonicAesKey(vPassphrase), _hex(vLegacyKeyHex));
    }, timeout: const Timeout(Duration(minutes: 2)));

    test('recovery data sealed with the legacy key still opens', () async {
      final ps = await beeDeriveProofSecret(passphrase: vPassphrase, recoveryBlob: base64.decode(vLegacyBlobB64));
      expect(ps.proof, 'PROOF-legacy1');
      expect(ps.secret, 'SECRET-legacy2');
    }, timeout: const Timeout(Duration(minutes: 2)));

    test('a wrong passphrase throws rather than returning garbage', () async {
      expect(
        () => beeDeriveProofSecret(passphrase: 'wrong words entirely', recoveryBlob: base64.decode(vBlobB64)),
        throwsA(isA<BeeCloudException>()),
      );
    }, timeout: const Timeout(Duration(minutes: 2)));
  });

  group('secure-key token parsing', () {
    final token = List<int>.filled(108, 0xaa);
    final chain = List<int>.filled(200, 0xbb);
    final signature = List<int>.filled(64, 0xcc);

    test('takes the 108-byte token from a JSON body (hex), not the chain', () {
      final body = utf8.encode(jsonEncode({'token': beeHexOf(token), 'chain': beeHexOf(chain)}));
      expect(beeBraceletTokenFromResponse(body), token);
    });

    test('prefers the 108-byte token over a 64-byte signature', () {
      final body = utf8.encode(jsonEncode({'signature': beeHexOf(signature), 'token': beeHexOf(token)}));
      expect(beeBraceletTokenFromResponse(body), token);
    });

    test('never returns a signature or other non-token size as the key', () {
      expect(beeBraceletTokenFromResponse(utf8.encode(jsonEncode({'signature': beeHexOf(signature)}))), isNull);
      expect(beeBraceletTokenFromResponse(signature), isNull);
      expect(beeBraceletTokenFromResponse(List<int>.filled(28, 1)), isNull);
    });

    test('reads a base64 token field', () {
      final body = utf8.encode(jsonEncode({'secureKey': base64.encode(token)}));
      expect(beeBraceletTokenFromResponse(body), token);
    });

    test('reads a raw octet-stream body', () {
      expect(beeBraceletTokenFromResponse(token), token);
    });

    test('rejects a body with nothing token-sized', () {
      expect(beeBraceletTokenFromResponse(utf8.encode(jsonEncode({'ok': true}))), isNull);
      expect(beeBraceletTokenFromResponse([1, 2, 3]), isNull);
    });
  });

  group('requests', () {
    test('only Bee hosts are allowed', () {
      expect(BeeAccountAuth.beeUri('auth.beeai-services.com', '/x').host, 'auth.beeai-services.com');
      expect(() => BeeAccountAuth.beeUri('example.com', '/x'), throwsArgumentError);
      expect(() => BeeAccountAuth.beeUri('auth.beeai-services.com.example.com', '/x'), throwsArgumentError);
      expect(BeeAccountAuth.beeUri('api-7.ce-beeai-services.com', '/x').host, 'api-7.ce-beeai-services.com');
      expect(() => BeeAccountAuth.beeUri('ce-beeai-services.com.example.com', '/x'), throwsArgumentError);
      expect(() => BeeAccountAuth.beeUri('evil-ce-beeai-services.com', '/x'), throwsArgumentError);
    });

    test('an endpoint URL is used only when it is an https Bee host', () {
      expect(BeeAccountAuth.apiHostFromEndpointUrl('https://api-5.ce-beeai-services.com/v1'),
          'api-5.ce-beeai-services.com');
      expect(BeeAccountAuth.apiHostFromEndpointUrl('api-5.ce-beeai-services.com'), 'api-5.ce-beeai-services.com');
      expect(BeeAccountAuth.apiHostFromEndpointUrl('http://api-5.ce-beeai-services.com'), isNull);
      expect(BeeAccountAuth.apiHostFromEndpointUrl('https://api-5.ce-beeai-services.com:8443'), isNull);
      expect(BeeAccountAuth.apiHostFromEndpointUrl('https://example.com'), isNull);
    });

    test('Bee CA certificates load into a security context', () {
      expect(beeCaCertificatesPem, hasLength(2));
      final client = beeHttpClient();
      client.close();
    });

    test('the key is fetched from the API host that /endpoints names, with a device_id body', () async {
      final token = List<int>.generate(108, (i) => i);
      final calls = <String>[];
      String? keyBody;
      final client = MockClient((request) async {
        calls.add('${request.method} ${request.url.host}${request.url.path}');
        if (request.url.path == '/users/sessions/token') return http.Response(jsonEncode({'token': 'eph'}), 200);
        if (request.url.path == '/endpoints') {
          return http.Response(
              jsonEncode({
                'endpoints': [
                  {'type': 'auth', 'url': 'https://auth.beeai-services.com'},
                  {'type': 'api', 'url': 'https://api-9.ce-beeai-services.com'},
                ]
              }),
              200);
        }
        if (request.url.path == '/encryption/verify') return http.Response('', 200);
        if (request.url.path == '/ble/secure-key' && request.url.host == 'api-9.ce-beeai-services.com') {
          expect(request.headers['x-bee-ephemeral-token'], 'eph');
          keyBody = request.body;
          return http.Response(jsonEncode({'token': base64.encode(token)}), 200);
        }
        return http.Response('', 404);
      });
      final result = await BeeAccountAuth.fetchBraceletKeyWithProofSecret(
          sessionToken: 't', proof: 'p', secret: 's', deviceIdHex: '0405060708090A0B', client: client);
      expect(result.apiHost, 'api-9.ce-beeai-services.com');
      expect(result.keyToken, token);
      expect(jsonDecode(keyBody!), {'device_id': '0405060708090a0b'});
      expect(calls.first, 'POST auth.beeai-services.com/users/sessions/token');
      expect(calls[1], 'GET auth.beeai-services.com/endpoints');
    });

    test('an /endpoints entry that is not a Bee host is ignored', () async {
      final hosts = <String>{};
      final client = MockClient((request) async {
        hosts.add(request.url.host);
        if (request.url.path == '/users/sessions/token') return http.Response(jsonEncode({'token': 'eph'}), 200);
        if (request.url.path == '/endpoints') {
          return http.Response(
              jsonEncode({
                'endpoints': [
                  {'type': 'api', 'url': 'https://example.com'}
                ]
              }),
              200);
        }
        return http.Response('', 500);
      });
      await expectLater(
        BeeAccountAuth.fetchBraceletKeyWithProofSecret(
            sessionToken: 't', proof: 'p', secret: 's', deviceIdHex: '0102030405060708', client: client),
        throwsA(isA<BeeCloudException>()),
      );
      expect(hosts, {'auth.beeai-services.com', 'api-3.ce-beeai-services.com'});
    });

    test('recovery data on one host and the key on another', () async {
      final token = List<int>.generate(108, (i) => i);
      final client = MockClient((request) async {
        final host = request.url.host;
        final path = request.url.path;
        if (path == '/users/sessions/token') return http.Response(jsonEncode({'token': 'eph'}), 200);
        if (path == '/endpoints') return http.Response('', 404);
        if (path == '/encryption/recovery' && host == 'auth.beeai-services.com') {
          return http.Response(jsonEncode({'cipherText': vBlobB64, 'version': 2}), 200);
        }
        if (path == '/encryption/verify') return http.Response('', 401);
        if (path == '/ble/secure-key' && host == 'api-3.ce-beeai-services.com') {
          expect(request.headers['x-bee-proof'], vProof);
          expect(request.headers['x-bee-secret'], vSecret);
          return http.Response(jsonEncode({'token': base64.encode(token)}), 200);
        }
        return http.Response('', 404);
      });
      final result = await BeeAccountAuth.fetchBraceletKeyWithPassphrase(
          sessionToken: 't', passphrase: vPassphrase, deviceIdHex: '0405060708090a0b', client: client);
      expect(result.apiHost, 'api-3.ce-beeai-services.com');
      expect(result.keyToken, token);
    }, timeout: const Timeout(Duration(minutes: 2)));

    test('a rejected session token is reported as such', () async {
      final client = MockClient((request) async {
        expect(request.url.host, 'auth.beeai-services.com');
        return http.Response('', 401);
      });
      await expectLater(
        BeeAccountAuth.fetchBraceletKeyWithProofSecret(
            sessionToken: 't', proof: 'p', secret: 's', deviceIdHex: '0102030405060708', client: client),
        throwsA(isA<BeeCloudException>().having((e) => e.reason, 'reason', BeeFetchFailure.sessionRejected)),
      );
    });

    test('a network failure is reported as network', () async {
      final client = MockClient((_) async => throw http.ClientException('offline'));
      await expectLater(
        BeeAccountAuth.fetchBraceletKeyWithProofSecret(
            sessionToken: 't', proof: 'p', secret: 's', deviceIdHex: '0102030405060708', client: client),
        throwsA(isA<BeeCloudException>().having((e) => e.reason, 'reason', BeeFetchFailure.network)),
      );
    });

    test('redirects are not followed', () async {
      final seen = <http.BaseRequest>[];
      final client = MockClient((request) async {
        seen.add(request);
        return http.Response('', 302, headers: {'location': 'https://example.com/steal'});
      });
      await expectLater(
        BeeAccountAuth.fetchBraceletKeyWithProofSecret(
            sessionToken: 't', proof: 'p', secret: 's', deviceIdHex: '0102030405060708', client: client),
        throwsA(isA<BeeCloudException>()),
      );
      expect(seen, isNotEmpty);
      for (final request in seen) {
        expect(request.followRedirects, isFalse);
        expect(BeeAccountAuth.isBeeHost(request.url.host), isTrue);
      }
    });

    test('the passphrase derivation does not count against the fetch limit', () {
      fakeAsync((async) {
        final limit = BeeFetchLimit(const Duration(seconds: 60));
        Object? error;
        var done = false;
        limit.run(() async {
          await Future<void>.delayed(const Duration(seconds: 20));
          await limit.uncounted(() => Future<void>.delayed(const Duration(seconds: 90)));
          await Future<void>.delayed(const Duration(seconds: 20));
        }).then((_) => done = true, onError: (Object e) => error = e);
        async.elapse(const Duration(seconds: 131));
        expect(error, isNull);
        expect(done, isTrue);
        expect(limit.counted, const Duration(seconds: 40));
      });
    });

    test('network time on both sides of the derivation still adds up to the limit', () {
      fakeAsync((async) {
        final limit = BeeFetchLimit(const Duration(seconds: 60));
        Object? error;
        limit.run(() async {
          await Future<void>.delayed(const Duration(seconds: 40));
          await limit.uncounted(() => Future<void>.delayed(const Duration(seconds: 90)));
          await Completer<void>().future;
        }).then<void>((_) {}, onError: (Object e) => error = e);
        async.elapse(const Duration(seconds: 149));
        expect(error, isNull);
        async.elapse(const Duration(seconds: 2));
        expect(error, isA<BeeCloudException>().having((e) => e.reason, 'reason', BeeFetchFailure.network));
      });
    });

    test('the opener runs both key derivations through its derive hook', () async {
      var derived = 0;
      final opener = BeeRecoveryOpener('abandon ability able able', derive: (step) {
        derived++;
        return step();
      });
      await expectLater(opener.open(List<int>.filled(64, 7)), throwsA(isA<BeeCloudException>()));
      expect(derived, 2);
    }, timeout: const Timeout(Duration(minutes: 2)));

    test('a stalled request times out instead of hanging', () {
      fakeAsync((async) {
        final client = MockClient((_) => Completer<http.Response>().future);
        Object? error;
        BeeAccountAuth.fetchBraceletKeyWithProofSecret(
                sessionToken: 't', proof: 'p', secret: 's', deviceIdHex: '0102030405060708', client: client)
            .then<void>((_) {}, onError: (Object e) {
          error = e;
        });
        async.elapse(beeRequestTimeout + const Duration(seconds: 1));
        expect(error, isA<BeeCloudException>().having((e) => e.reason, 'reason', BeeFetchFailure.network));
      });
    });
  });

  group('fetch result', () {
    final token = Uint8List.fromList(List<int>.generate(108, (i) => i));
    test('accepts a token issued for this bracelet', () {
      final result = BeeKeyFetchResult(token, 'api-3.ce-beeai-services.com');
      expect(result.materialFor('0405060708090a0b').bytes, token);
    });

    test('refuses a token for another bracelet', () {
      final result = BeeKeyFetchResult(token, 'api-3.ce-beeai-services.com');
      expect(
        () => result.materialFor('0102030405060708'),
        throwsA(isA<BeeCloudException>().having((e) => e.reason, 'reason', BeeFetchFailure.wrongDevice)),
      );
    });
  });

  group('recovery blob extraction', () {
    test('finds the longest base64 blob in a JSON body', () {
      final blob = base64.decode(vBlobB64);
      final body = utf8.encode(jsonEncode({'recovery': vBlobB64, 'id': 'short'}));
      expect(beeRecoveryBlobFromResponse(body), blob);
    });

    test('falls back to the raw body when it is long enough', () {
      final blob = base64.decode(vBlobB64);
      expect(beeRecoveryBlobFromResponse(blob), blob);
    });

    test('unwraps Bee\'s base64 JSON envelope: {ok, blob:b64({cipherText, version})}', () {
      final blob = base64.decode(vBlobB64);
      // Bee /encryption/recovery returns {"ok":true,"blob":"<base64>"} where the
      // blob decodes to {"cipherText":"<base64>","version":n}. The real
      // ciphertext is cipherText, nested one level inside that base64 string.
      final envelope = base64.encode(utf8.encode(jsonEncode({'cipherText': vBlobB64, 'version': 1})));
      final body = utf8.encode(jsonEncode({'ok': true, 'blob': envelope}));
      expect(beeRecoveryBlobFromResponse(body), blob);
    });

    test('still reads a flat cipherText field with no outer wrapper', () {
      final blob = base64.decode(vBlobB64);
      final body = utf8.encode(jsonEncode({'cipherText': vBlobB64, 'version': 1}));
      expect(beeRecoveryBlobFromResponse(body), blob);
    });
  });
}

String beeHexOf(List<int> bytes) => bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
