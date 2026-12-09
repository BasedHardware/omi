import 'dart:async';
import 'dart:convert';
import 'dart:isolate';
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
// The proof/secret flow skips 2a to 2c.
//
// Safety
// ------
// Requests only ever go to Bee's own hosts ([BeeAccountAuth.allowedHosts]);
// there is no user-editable host, so the session token, proof and secret cannot
// be sent anywhere else. Every request has a timeout ([beeRequestTimeout]) and
// the whole fetch has an overall limit ([beeFetchTimeout]). The PBKDF2 step runs
// in a background isolate so the UI stays responsive. Fetched tokens are checked
// to be exactly 108 bytes and issued for the requested bracelet.
//
// Reuse
// -----
// In testing, the AES key inside the token was the same on every fetch for a
// given bracelet (only the aux bytes and signature changed), and a key saved a
// month earlier still decrypted audio. So a key only has to be fetched once and
// can then be reused across reconnects. This is an observation, not something
// Bee documents or guarantees.

/// Limit for one request to Bee's servers.
const Duration beeRequestTimeout = Duration(seconds: 15);

/// Limit for a whole key fetch, all hosts and steps included, so the key page's
/// Fetch button can never stay disabled behind a stalled request.
const Duration beeFetchTimeout = Duration(seconds: 60);

/// Why a key fetch failed. The key page turns each reason into a localized
/// message; [BeeCloudException.detail] (an HTTP status, for example) is only for logs.
enum BeeFetchFailure {
  /// The bracelet's secure device id isn't known yet: connect it first.
  notConnected,

  /// Bee didn't accept the session token.
  sessionRejected,

  /// No recovery data on Bee's server (no recovery passphrase set up).
  recoveryNotFound,

  /// The recovery passphrase didn't open the recovery data.
  wrongPassphrase,

  /// The derived or pasted proof and secret were rejected.
  credentialsRejected,

  /// Bee's key reply didn't hold a 108-byte token.
  unreadableResponse,

  /// Bee returned a token for a different bracelet.
  wrongDevice,

  /// A request or the whole fetch took too long, or the network failed.
  network,

  /// Bee's server answered with an error.
  serverError,
}

/// An error from a Bee key fetch.
class BeeCloudException implements Exception {
  final BeeFetchFailure reason;
  final String? detail;
  const BeeCloudException(this.reason, [this.detail]);
  @override
  String toString() =>
      detail == null ? 'BeeCloudException(${reason.name})' : 'BeeCloudException(${reason.name}: $detail)';
}

/// Pulls the sealed token out of a /ble/secure-key response, whatever shape it
/// takes: raw bytes, or a JSON field holding the token as hex or base64. Only a
/// value that decodes to exactly 108 bytes (the token, optionally behind the
/// 18 C0 command id) is taken, so another field such as the 64-byte signature
/// or a certificate can never be mistaken for the key.
Uint8List? beeBraceletTokenFromResponse(List<int> data) {
  Uint8List? asToken(List<int>? bytes) {
    if (bytes == null) return null;
    final material = BeeKeyMaterial.fromBytes(bytes);
    return material != null && material.isToken ? material.bytes : null;
  }

  Object? object;
  try {
    object = jsonDecode(utf8.decode(data));
  } catch (_) {
    object = null;
  }
  if (object != null) {
    Uint8List? found;
    void walk(Object? value) {
      if (found != null) return;
      if (value is String) {
        found = asToken(_hexBytes(value.trim())) ?? asToken(_base64Bytes(value));
      } else if (value is Map) {
        value.values.forEach(walk);
      } else if (value is List) {
        value.forEach(walk);
      }
    }

    walk(object);
    return found;
  }
  // Raw-bytes response (octet-stream).
  return asToken(data);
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
///
/// 210000 PBKDF2 rounds take a noticeable time in pure Dart, so this runs in a
/// background isolate and never blocks the UI thread.
Future<Uint8List> beeMnemonicAesKey(String passphrase) {
  final normalized = beeNormalizePassphrase(passphrase);
  return Isolate.run(() => _beeMnemonicAesKey(normalized));
}

Future<Uint8List> _beeMnemonicAesKey(String normalized) async {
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
    throw const BeeCloudException(BeeFetchFailure.wrongPassphrase, 'recovery blob too short');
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
    throw const BeeCloudException(BeeFetchFailure.wrongPassphrase, 'GCM authentication failed');
  }
}

/// recovery passphrase + encrypted recovery blob -> (proof, secret). The
/// decrypted blob is JSON carrying the account's proof and secret directly
/// (the format the Bee app writes).
Future<({String proof, String secret})> beeDeriveProofSecret({
  required String passphrase,
  required List<int> recoveryBlob,
}) async =>
    beeOpenProofSecret(aesKey: await beeMnemonicAesKey(passphrase), recoveryBlob: recoveryBlob);

/// Opens the recovery blob with an already derived [aesKey] (see
/// [beeMnemonicAesKey]). A fetch derives the key once and reuses it for every
/// host it tries, because the derivation is the slow part.
Future<({String proof, String secret})> beeOpenProofSecret({
  required List<int> aesKey,
  required List<int> recoveryBlob,
}) async {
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
  throw const BeeCloudException(BeeFetchFailure.wrongPassphrase, 'no proof/secret in recovery data');
}

/// The token returned by a successful fetch and the host it came from.
class BeeKeyFetchResult {
  final Uint8List keyToken;
  final String apiHost;
  const BeeKeyFetchResult(this.keyToken, this.apiHost);

  /// The fetched token as key material. Throws unless it is a full 108-byte
  /// token issued for [deviceIdHex].
  BeeKeyMaterial materialFor(String deviceIdHex) {
    final m = BeeKeyMaterial.fromBytes(keyToken);
    if (m == null || !m.isToken) {
      throw BeeCloudException(BeeFetchFailure.unreadableResponse, '${keyToken.length}-byte token');
    }
    if (!m.matchesDevice(deviceIdHex)) {
      throw const BeeCloudException(BeeFetchFailure.wrongDevice);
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

  /// The only hosts a request may go to.
  static const Set<String> allowedHosts = {authHost, 'api-3.ce-beeai-services.com'};

  /// Builds a request URL, refusing any host that isn't one of Bee's.
  static Uri beeUri(String host, String path) {
    if (!allowedHosts.contains(host)) {
      throw ArgumentError.value(host, 'host', 'not a Bee host');
    }
    return Uri(scheme: 'https', host: host, path: path);
  }

  /// Sends one request to a Bee host with [beeRequestTimeout]. Redirects are
  /// not followed, so the session token, proof and secret headers can never be
  /// carried to another host; a 3xx reply is returned as is and treated as an
  /// error by the caller. Timeouts and network errors become
  /// [BeeFetchFailure.network].
  static Future<http.Response> _send(
    http.Client client,
    String method,
    Uri uri, {
    required Map<String, String> headers,
    String? body,
  }) async {
    final request = http.Request(method, uri)
      ..followRedirects = false
      ..headers.addAll(headers);
    if (body != null) request.body = body;
    try {
      return await client.send(request).then(http.Response.fromStream).timeout(beeRequestTimeout);
    } on TimeoutException {
      throw const BeeCloudException(BeeFetchFailure.network, 'request timed out');
    } on http.ClientException catch (e) {
      throw BeeCloudException(BeeFetchFailure.network, e.message);
    }
  }

  /// Applies [beeFetchTimeout] to a whole fetch.
  static Future<T> _withOverallLimit<T>(Future<T> fetch) => fetch.timeout(
        beeFetchTimeout,
        onTimeout: () => throw const BeeCloudException(BeeFetchFailure.network, 'fetch timed out'),
      );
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
  }) =>
      _withOverallLimit(_fetchWithPassphrase(sessionToken, passphrase, deviceIdHex, client));

  static Future<BeeKeyFetchResult> _fetchWithPassphrase(
    String sessionToken,
    String passphrase,
    String deviceIdHex,
    http.Client? client,
  ) async {
    final c = client ?? http.Client();
    try {
      final ephemeral = await _mintEphemeral(sessionToken: sessionToken, client: c);
      // PBKDF2 (210,000 rounds) runs at most once per fetch, however many hosts
      // are tried, so the whole fetch stays well inside beeFetchTimeout.
      Uint8List? aesKey;
      Object lastError = const BeeCloudException(BeeFetchFailure.recoveryNotFound);
      for (final apiHost in apiHostCandidates) {
        try {
          final blob = await _fetchRecoveryBlob(apiHost: apiHost, ephemeral: ephemeral, client: c);
          aesKey ??= await beeMnemonicAesKey(passphrase);
          final ps = await beeOpenProofSecret(aesKey: aesKey, recoveryBlob: blob);
          final ok =
              await _verify(apiHost: apiHost, ephemeral: ephemeral, proof: ps.proof, secret: ps.secret, client: c);
          if (!ok) throw const BeeCloudException(BeeFetchFailure.credentialsRejected, 'verify rejected');
          final token = await _fetchKeyToken(
            apiHost: apiHost,
            ephemeral: ephemeral,
            proof: ps.proof,
            secret: ps.secret,
            deviceIdHex: deviceIdHex,
            client: c,
          );
          return BeeKeyFetchResult(token, apiHost);
        } on BeeCloudException catch (e) {
          // A wrong passphrase won't get better on another host.
          if (e.reason == BeeFetchFailure.wrongPassphrase) rethrow;
          lastError = e;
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
  }) =>
      _withOverallLimit(_fetchWithProofSecret(sessionToken, proof, secret, deviceIdHex, client));

  static Future<BeeKeyFetchResult> _fetchWithProofSecret(
    String sessionToken,
    String proof,
    String secret,
    String deviceIdHex,
    http.Client? client,
  ) async {
    final c = client ?? http.Client();
    try {
      final ephemeral = await _mintEphemeral(sessionToken: sessionToken, client: c);
      Object lastError = const BeeCloudException(BeeFetchFailure.serverError, 'secure-key failed');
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
        } on BeeCloudException catch (e) {
          lastError = e;
        }
      }
      throw lastError;
    } finally {
      if (client == null) c.close();
    }
  }

  /// POST {auth}/users/sessions/token (header x-bee-token) -> ephemeral token.
  static Future<String> _mintEphemeral({required String sessionToken, required http.Client client}) async {
    final response = await _send(
      client,
      'POST',
      beeUri(authHost, '/users/sessions/token'),
      headers: {'Content-Type': 'application/json', 'x-bee-token': sessionToken.trim()},
      body: '{}',
    );
    if (response.statusCode == 401 || response.statusCode == 403) {
      throw BeeCloudException(BeeFetchFailure.sessionRejected, 'HTTP ${response.statusCode}');
    }
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw BeeCloudException(BeeFetchFailure.serverError, 'session exchange HTTP ${response.statusCode}');
    }
    final obj = _tryJsonMap(response.bodyBytes);
    final token = obj?['token'] as String?;
    if (token == null || token.isEmpty) {
      throw const BeeCloudException(BeeFetchFailure.sessionRejected, 'no ephemeral token in reply');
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
      final response = await _send(
        client,
        'GET',
        beeUri(apiHost, path),
        headers: {'Accept': 'application/json', 'x-bee-ephemeral-token': ephemeral},
      );
      if (response.statusCode < 200 || response.statusCode >= 300) continue;
      final blob = beeRecoveryBlobFromResponse(response.bodyBytes);
      if (blob != null) return blob;
    }
    throw const BeeCloudException(BeeFetchFailure.recoveryNotFound);
  }

  /// POST {api}/encryption/verify with proof/secret -> true when accepted.
  static Future<bool> _verify({
    required String apiHost,
    required String ephemeral,
    required String proof,
    required String secret,
    required http.Client client,
  }) async {
    final response = await _send(
      client,
      'POST',
      beeUri(apiHost, '/encryption/verify'),
      headers: {
        'Content-Type': 'application/json',
        'x-bee-ephemeral-token': ephemeral,
        'x-bee-proof': proof,
        'x-bee-secret': secret,
      },
      body: '{}',
    );
    return response.statusCode >= 200 && response.statusCode < 300;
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
    final response = await _send(
      client,
      'POST',
      beeUri(apiHost, '/ble/secure-key'),
      headers: {
        'Content-Type': 'application/json; charset=utf-8',
        'x-bee-ephemeral-token': ephemeral,
        'x-bee-proof': proof.trim(),
        'x-bee-secret': secret.trim(),
      },
      body: jsonEncode({'deviceId': deviceIdHex}),
    );
    if (response.statusCode == 401 || response.statusCode == 403) {
      throw BeeCloudException(BeeFetchFailure.credentialsRejected, 'secure-key HTTP ${response.statusCode}');
    }
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw BeeCloudException(BeeFetchFailure.serverError, 'secure-key HTTP ${response.statusCode}');
    }
    final token = beeBraceletTokenFromResponse(response.bodyBytes);
    if (token == null) throw const BeeCloudException(BeeFetchFailure.unreadableResponse);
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
