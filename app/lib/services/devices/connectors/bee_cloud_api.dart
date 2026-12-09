import 'dart:convert';
import 'dart:typed_data';

import 'package:cryptography/cryptography.dart';
import 'package:http/http.dart' as http;

import 'package:omi/services/devices/connectors/bee_protocol.dart';

// Fetches a Bee bracelet's signed key token from Bee's account backend, using
// the same HTTP calls the Bee app makes. It only ever reads the key token for
// the user's own bracelet; it never uploads audio, transcripts or anything else.
//
// Why a fetch is needed at all
// ----------------------------
// From firmware 0.6.1 the bracelet encrypts its audio with AES-128-CTR. The key
// is installed once with SetEncryptionKey (0xC018) as a 108-byte token:
//
//   [0:4] magic | [4:12] device id | [12:28] AES-128 key | [28:44] aux | [44:108] ECDSA P-256 signature
//
// The firmware checks the signature against a Bee public key built into it and
// checks that the device id is the chip's own, so only Bee can issue a token and
// a token only works on the bracelet it was issued for. An app cannot make up its
// own key. Once a bracelet holds a key it refuses a new one (0x8004), so a second
// app has to use the same key the Bee app installed.
//
// Credentials involved
// --------------------
// - Session token (x-bee-token): the long-lived token the Bee app holds for the
//   signed-in account. The user captures it once from a Bee app request (the one
//   to POST /users/sessions/token). It is exchanged for a short-lived ephemeral
//   token on every fetch, so the stored value does not need refreshing.
// - Ephemeral token (x-bee-ephemeral-token): minted by
//   POST https://auth.beeai-services.com/users/sessions/token with the session
//   token. Sent on every other call. Never stored.
// - Proof and secret (x-bee-proof, x-bee-secret): the account's encryption
//   credentials. Bee keeps them on its server inside a recovery blob encrypted
//   with the account's recovery passphrase (set in the Bee app). Either the user
//   types the passphrase and the blob is decrypted here, or the user pastes the
//   proof and secret captured from a Bee app request.
// - Developer API token: Bee's developer API (api.developer.bee.amazon.dev, with
//   a Bearer token from a Bee developer account) serves conversations, facts and
//   todos, but has no key endpoint that we found. It is not used here, and no
//   developer account is needed to get the key.
//
// The passphrase flow (BeeAccountAuth.fetchBraceletKeyWithPassphrase)
// --------------------------------------------------------------------
// 1. POST https://auth.beeai-services.com/users/sessions/token with header
//    x-bee-token and body {}. The reply's "token" field is the ephemeral token.
// 2. For each API host in [BeeAccountAuth.apiHostCandidates]:
//    a. GET /encryption/recovery (and the fallback paths in
//       [BeeAccountAuth.recoveryPaths]) with x-bee-ephemeral-token. The longest
//       base64 value in the reply is the encrypted recovery blob.
//    b. Normalize the passphrase (trim, lowercase, single spaces), derive a key
//       with PBKDF2-HMAC-SHA512 (210000 iterations, salt "bee-mnemonic-seed-v2",
//       64 bytes) then HKDF-SHA256 (salt "bee-hkdf-salt-v2", info
//       "bee-aes-key-v2", 32 bytes), and open the blob with AES-256-GCM
//       ([IV 12][ciphertext][tag 16]). The plaintext is JSON holding
//       "x-bee-proof" and "x-bee-secret".
//    c. POST /encryption/verify with the ephemeral token, proof and secret. If
//       Bee rejects them, move on to the next host.
//    d. POST /ble/secure-key with the ephemeral token, proof and secret and the
//       body {"deviceId": "<16 hex chars from GetSecureIds>"}. The reply carries
//       the 108-byte token as raw bytes or as a hex or base64 JSON field.
// The proof/secret flow skips 2a to 2c. The direct flow ([BeeCloudApi]) skips
// step 1 too and uses an ephemeral or Bearer token the user pasted.
//
// Reuse
// -----
// In testing, the AES key inside the token was the same on every fetch for a
// given bracelet (only the aux bytes and signature changed), and a key saved a
// month earlier still decrypted audio. So a key only has to be fetched once and
// can then be reused across reconnects. This is an observation, not something
// Bee documents or guarantees.

/// An error from a Bee key fetch, with a message fit to show on the key page.
class BeeCloudException implements Exception {
  final String message;
  const BeeCloudException(this.message);
  @override
  String toString() => message;
}

/// Pulls the sealed token out of a /ble/secure-key response, whatever shape it
/// takes: raw bytes, or a JSON field holding the token as hex or base64. Picks
/// the shortest value that decodes to a plausible token (>= 28 bytes), so a
/// longer cert/chain field is not grabbed by mistake.
Uint8List? beeBraceletTokenFromResponse(List<int> data) {
  Object? object;
  try {
    object = jsonDecode(utf8.decode(data));
  } catch (_) {
    object = null;
  }
  if (object != null) {
    Uint8List? best;
    void consider(String s) {
      final candidate = _hexBytes(s) ?? _base64Bytes(s);
      if (candidate == null || candidate.length < 28) return;
      if (best == null || candidate.length < best!.length) best = candidate;
    }

    void walk(Object? value) {
      if (value is String) {
        consider(value);
      } else if (value is Map) {
        value.values.forEach(walk);
      } else if (value is List) {
        value.forEach(walk);
      }
    }

    walk(object);
    if (best != null) return best;
  }
  // Raw-bytes response (octet-stream).
  if (data.length >= 28) return Uint8List.fromList(data);
  return null;
}

/// Finds the encrypted recovery blob inside Bee's /encryption/* response: the
/// longest base64 string that decodes to more than 28 bytes, else the raw body.
Uint8List? beeRecoveryBlobFromResponse(List<int> data) {
  Object? object;
  try {
    object = jsonDecode(utf8.decode(data));
  } catch (_) {
    object = null;
  }
  if (object != null) {
    Uint8List? found;
    void consider(String s) {
      final b = _base64Bytes(s);
      if (b == null || b.length <= 28) return;
      if (found == null || b.length > found!.length) found = b;
    }

    void walk(Object? value) {
      if (value is String) {
        consider(value);
      } else if (value is Map) {
        value.values.forEach(walk);
      } else if (value is List) {
        value.forEach(walk);
      }
    }

    walk(object);
    if (found != null) return found;
  }
  return data.length > 28 ? Uint8List.fromList(data) : null;
}

Uint8List? _hexBytes(String string) {
  if (string.isEmpty || string.length.isOdd) return null;
  final out = Uint8List(string.length ~/ 2);
  for (var i = 0; i < string.length; i += 2) {
    final byte = int.tryParse(string.substring(i, i + 2), radix: 16);
    if (byte == null) return null;
    out[i ~/ 2] = byte;
  }
  return out;
}

Uint8List? _base64Bytes(String string) {
  final trimmed = string.trim().replaceAll('-', '+').replaceAll('_', '/');
  try {
    final data = base64.decode(base64.normalize(trimmed));
    return data.length >= 16 ? Uint8List.fromList(data) : null;
  } catch (_) {
    return null;
  }
}

/// Normalizes a recovery passphrase before PBKDF2, as the Bee app does: trim,
/// lowercase, collapse any run of spaces/tabs/newlines to single spaces.
String beeNormalizePassphrase(String passphrase) =>
    passphrase.trim().toLowerCase().split(RegExp(r'[ \t\n]+')).where((w) => w.isNotEmpty).join(' ');

/// Bee's modern mnemonic derivation: PBKDF2-HMAC-SHA512 (210000 iters, salt
/// "bee-mnemonic-seed-v2") -> HKDF-SHA256 (salt "bee-hkdf-salt-v2",
/// info "bee-aes-key-v2") -> 32-byte AES-256-GCM key.
Future<Uint8List> beeMnemonicAesKey(String passphrase) async {
  final normalized = beeNormalizePassphrase(passphrase);
  final pbkdf2 = Pbkdf2(macAlgorithm: Hmac.sha512(), iterations: 210000, bits: 512);
  final seed = await pbkdf2.deriveKey(
    secretKey: SecretKey(utf8.encode(normalized)),
    nonce: utf8.encode('bee-mnemonic-seed-v2'),
  );
  final hkdf = Hkdf(hmac: Hmac.sha256(), outputLength: 32);
  final key = await hkdf.deriveKey(
    secretKey: SecretKey(await seed.extractBytes()),
    nonce: utf8.encode('bee-hkdf-salt-v2'),
    info: utf8.encode('bee-aes-key-v2'),
  );
  return Uint8List.fromList(await key.extractBytes());
}

/// AES-256-GCM: blob = [12-byte IV][ciphertext][16-byte tag].
Future<Uint8List> beeGcmOpen(List<int> blob, List<int> key) async {
  if (blob.length <= 12 + 16) {
    throw const BeeCloudException('Your recovery passphrase did not decrypt the account key.');
  }
  final iv = blob.sublist(0, 12);
  final tag = blob.sublist(blob.length - 16);
  final ciphertext = blob.sublist(12, blob.length - 16);
  final algorithm = AesGcm.with256bits();
  try {
    final clear = await algorithm.decrypt(
      SecretBox(ciphertext, nonce: iv, mac: Mac(tag)),
      secretKey: SecretKey(key),
    );
    return Uint8List.fromList(clear);
  } catch (_) {
    throw const BeeCloudException(
        'Your recovery passphrase did not decrypt the account key. Check the words and spacing.');
  }
}

/// recovery passphrase + encrypted recovery blob -> (proof, secret). The
/// decrypted blob is JSON carrying the account's proof and secret directly
/// (the format the Bee app writes).
Future<({String proof, String secret})> beeDeriveProofSecret({
  required String passphrase,
  required List<int> recoveryBlob,
}) async {
  final aesKey = await beeMnemonicAesKey(passphrase);
  final plaintext = await beeGcmOpen(recoveryBlob, aesKey);
  Object? obj;
  try {
    obj = jsonDecode(utf8.decode(plaintext));
  } catch (_) {
    obj = null;
  }
  if (obj is Map) {
    final proof = (obj['x-bee-proof'] as String?)?.trim();
    final secret = (obj['x-bee-secret'] as String?)?.trim();
    if (proof != null && secret != null && proof.isNotEmpty && secret.isNotEmpty) {
      return (proof: proof, secret: secret);
    }
  }
  throw const BeeCloudException(
      'Your recovery passphrase did not decrypt the account key. Check the words and spacing.');
}

/// The token returned by a successful fetch and the host it came from.
class BeeKeyFetchResult {
  final Uint8List keyToken;
  final String apiHost;
  const BeeKeyFetchResult(this.keyToken, this.apiHost);

  BeeKeyMaterial get material {
    final m = BeeKeyMaterial.fromBytes(keyToken);
    if (m == null) {
      throw BeeCloudException('Bee returned a ${keyToken.length}-byte token. Expected 108 (or a 16-byte key).');
    }
    return m;
  }
}

/// Reproduces the Bee app's own account auth so the key can be fetched the way
/// the app does it. Static, so the key page and tests can call it directly.
class BeeAccountAuth {
  static const String authHost = 'auth.beeai-services.com';
  // The Bee app sends the encryption, recovery and key calls to
  // api-3.ce-beeai-services.com; auth.beeai-services.com handles the session
  // exchange and is kept as a fallback for the rest. Try the API host first.
  static const List<String> apiHostCandidates = ['api-3.ce-beeai-services.com', 'auth.beeai-services.com'];
  static const List<String> recoveryPaths = [
    '/encryption/recovery',
    '/encryption/recovery-blob',
    '/users/me/recovery',
    '/encryption/recovery-key',
  ];

  /// The main in-app path. Full chain: durable session token + recovery
  /// passphrase + device id -> the sealed key token. Self-verifies against Bee's
  /// /encryption/verify before the final fetch.
  static Future<BeeKeyFetchResult> fetchBraceletKeyWithPassphrase({
    required String sessionToken,
    required String passphrase,
    required String deviceIdHex,
    http.Client? client,
  }) async {
    final c = client ?? http.Client();
    try {
      final ephemeral = await _mintEphemeral(sessionToken: sessionToken, client: c);
      Object lastError = const BeeCloudException("Couldn't find your recovery blob on Bee's server.");
      for (final apiHost in apiHostCandidates) {
        try {
          final blob = await _fetchRecoveryBlob(apiHost: apiHost, ephemeral: ephemeral, client: c);
          final ps = await beeDeriveProofSecret(passphrase: passphrase, recoveryBlob: blob);
          final ok =
              await _verify(apiHost: apiHost, ephemeral: ephemeral, proof: ps.proof, secret: ps.secret, client: c);
          if (!ok) {
            throw const BeeCloudException(
                'Derived the account keys, but Bee rejected them. The passphrase or recovery format may differ.');
          }
          final token = await _fetchKeyToken(
            apiHost: apiHost,
            ephemeral: ephemeral,
            proof: ps.proof,
            secret: ps.secret,
            deviceIdHex: deviceIdHex,
            client: c,
          );
          return BeeKeyFetchResult(token, apiHost);
        } catch (e) {
          lastError = e is Exception ? e : BeeCloudException('$e');
        }
      }
      throw lastError;
    } finally {
      if (client == null) c.close();
    }
  }

  /// Same fetch with proof/secret captured directly (no recovery passphrase).
  /// Still mints a fresh ephemeral from the durable session token each time, so
  /// the stored credentials never expire.
  static Future<BeeKeyFetchResult> fetchBraceletKeyWithProofSecret({
    required String sessionToken,
    required String proof,
    required String secret,
    required String deviceIdHex,
    http.Client? client,
  }) async {
    final c = client ?? http.Client();
    try {
      final ephemeral = await _mintEphemeral(sessionToken: sessionToken, client: c);
      Object lastError = const BeeCloudException('Bee secure-key request failed.');
      for (final apiHost in apiHostCandidates) {
        try {
          final token = await _fetchKeyToken(
            apiHost: apiHost,
            ephemeral: ephemeral,
            proof: proof,
            secret: secret,
            deviceIdHex: deviceIdHex,
            client: c,
          );
          return BeeKeyFetchResult(token, apiHost);
        } catch (e) {
          lastError = e is Exception ? e : BeeCloudException('$e');
        }
      }
      throw lastError;
    } finally {
      if (client == null) c.close();
    }
  }

  /// POST {auth}/users/sessions/token (header x-bee-token) -> ephemeral token.
  static Future<String> _mintEphemeral({required String sessionToken, required http.Client client}) async {
    final response = await client.post(
      Uri.parse('https://$authHost/users/sessions/token'),
      headers: {'Content-Type': 'application/json', 'x-bee-token': sessionToken.trim()},
      body: '{}',
    );
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw BeeCloudException('Bee session exchange returned HTTP ${response.statusCode}.');
    }
    final obj = _tryJsonMap(response.bodyBytes);
    final token = obj?['token'] as String?;
    if (token == null || token.isEmpty) {
      throw const BeeCloudException(
          "Couldn't mint a session token. The captured token may be expired. Grab a fresh one.");
    }
    return token;
  }

  /// GET {api}/encryption/<recovery> (ephemeral-authed) -> encrypted blob.
  static Future<Uint8List> _fetchRecoveryBlob({
    required String apiHost,
    required String ephemeral,
    required http.Client client,
  }) async {
    for (final path in recoveryPaths) {
      try {
        final response = await client.get(
          Uri.parse('https://$apiHost$path'),
          headers: {'Accept': 'application/json', 'x-bee-ephemeral-token': ephemeral},
        );
        if (response.statusCode < 200 || response.statusCode >= 300) continue;
        final blob = beeRecoveryBlobFromResponse(response.bodyBytes);
        if (blob != null) return blob;
      } catch (_) {
        continue;
      }
    }
    throw const BeeCloudException(
        "Couldn't find your recovery blob on Bee's server. Set up a recovery passphrase in the Bee app first.");
  }

  /// POST {api}/encryption/verify with proof/secret -> true when accepted.
  static Future<bool> _verify({
    required String apiHost,
    required String ephemeral,
    required String proof,
    required String secret,
    required http.Client client,
  }) async {
    try {
      final response = await client.post(
        Uri.parse('https://$apiHost/encryption/verify'),
        headers: {
          'Content-Type': 'application/json',
          'x-bee-ephemeral-token': ephemeral,
          'x-bee-proof': proof,
          'x-bee-secret': secret,
        },
        body: '{}',
      );
      return response.statusCode >= 200 && response.statusCode < 300;
    } catch (_) {
      return false;
    }
  }

  /// POST {api}/ble/secure-key with the self-derived account auth headers.
  static Future<Uint8List> _fetchKeyToken({
    required String apiHost,
    required String ephemeral,
    required String proof,
    required String secret,
    required String deviceIdHex,
    required http.Client client,
  }) async {
    final response = await client.post(
      Uri.parse('https://$apiHost/ble/secure-key'),
      headers: {
        'Content-Type': 'application/json; charset=utf-8',
        'x-bee-ephemeral-token': ephemeral,
        'x-bee-proof': proof,
        'x-bee-secret': secret,
      },
      body: jsonEncode({'deviceId': deviceIdHex}),
    );
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw BeeCloudException('Bee secure-key returned HTTP ${response.statusCode}.');
    }
    final token = beeBraceletTokenFromResponse(response.bodyBytes);
    if (token == null) throw const BeeCloudException("Bee's secure-key response was unreadable.");
    return token;
  }

  static Map<String, dynamic>? _tryJsonMap(List<int> data) {
    try {
      final obj = jsonDecode(utf8.decode(data));
      return obj is Map<String, dynamic> ? obj : null;
    } catch (_) {
      return null;
    }
  }
}

/// Fetches the key token directly with account headers the user captured from
/// an authenticated Bee app request (proof, secret and a session token).
class BeeCloudApi {
  /// POST https://<host>/ble/secure-key with x-bee-proof, x-bee-secret and a
  /// session token (an x-bee-ephemeral-token, or an Authorization Bearer token),
  /// and an optional x-amazon-access-token.
  static Future<Uint8List> fetchBraceletToken({
    required String host,
    required String deviceIdHex,
    required String proof,
    required String secret,
    required String sessionToken,
    String? amazonToken,
    http.Client? client,
  }) async {
    final cleanHost =
        host.trim().replaceAll('https://', '').replaceAll('http://', '').replaceAll(RegExp(r'^/+|/+$'), '');
    final c = client ?? http.Client();
    try {
      final t = sessionToken.trim();
      final headers = <String, String>{
        'Content-Type': 'application/json; charset=utf-8',
        'Accept': 'application/json',
        'x-bee-proof': proof.trim(),
        'x-bee-secret': secret.trim(),
      };
      if (t.toLowerCase().startsWith('bearer ')) {
        headers['Authorization'] = t;
      } else {
        headers['x-bee-ephemeral-token'] = t;
      }
      final amazon = amazonToken?.trim();
      if (amazon != null && amazon.isNotEmpty) headers['x-amazon-access-token'] = amazon;

      final response = await c.post(
        Uri.parse('https://$cleanHost/ble/secure-key'),
        headers: headers,
        body: jsonEncode({'deviceId': deviceIdHex}),
      );
      if (response.statusCode < 200 || response.statusCode >= 300) {
        throw BeeCloudException('Bee key endpoint on $cleanHost returned HTTP ${response.statusCode}.');
      }
      final token = beeBraceletTokenFromResponse(response.bodyBytes);
      if (token == null) throw const BeeCloudException("Bee's key response could not be read.");
      return token;
    } finally {
      if (client == null) c.close();
    }
  }
}
