import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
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
const vProof = 'PROOF-abc123';
const vSecret = 'SECRET-xyz789';

List<int> _hex(String s) => [for (var i = 0; i < s.length; i += 2) int.parse(s.substring(i, i + 2), radix: 16)];

void main() {
  group('passphrase normalization', () {
    test('trims, lowercases and collapses whitespace', () {
      expect(beeNormalizePassphrase(vPassphrase), vNormalized);
      expect(beeNormalizePassphrase('  ONE\t two   three\n'), 'one two three');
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

    test('picks the shortest plausible token from a JSON body (hex)', () {
      final body = utf8.encode(jsonEncode({'token': beeHexOf(token), 'chain': beeHexOf(chain)}));
      expect(beeBraceletTokenFromResponse(body), token);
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
  });
}

String beeHexOf(List<int> bytes) => bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
