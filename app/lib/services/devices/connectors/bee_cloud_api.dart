import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import 'package:omi/services/devices/connectors/bee_cloud_crypto.dart';

export 'package:omi/services/devices/connectors/bee_cloud_crypto.dart';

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
// 2. GET https://auth.beeai-services.com/endpoints with the ephemeral token. The
//    entry whose "type" is "api" names the account's API host (an
//    api-N.ce-beeai-services.com host). That host is tried first, then the
//    fixed fallbacks in [BeeAccountAuth.apiHostCandidates]. A host that isn't
//    one of Bee's ([BeeAccountAuth.isBeeHost]) is ignored.
// 3. On the first host that serves it, GET /encryption/recovery (and the
//    fallback paths in [BeeAccountAuth.recoveryPaths]) with
//    x-bee-ephemeral-token. The longest base64 value in the reply is the
//    encrypted recovery blob. Normalize the passphrase (trim, lowercase, single
//    spaces) and open the blob with AES-256-GCM ([IV 12][ciphertext][tag 16])
//    under the modern key (PBKDF2-HMAC-SHA512, 210000 iterations, salt
//    "bee-mnemonic-seed-v2", 64 bytes, then HKDF-SHA256 with salt
//    "bee-hkdf-salt-v2" and info "bee-aes-key-v2", 32 bytes) or, failing that,
//    the legacy key (PBKDF2-HMAC-SHA256, 120000 iterations, salt
//    "bee-mnemonic-seed-v1", 32 bytes). The plaintext is JSON holding
//    "x-bee-proof" and "x-bee-secret".
// 4. For each host in the same order: POST /encryption/verify with the
//    ephemeral token, proof and secret, then POST /ble/secure-key with the same
//    headers and the body {"device_id": "<16 lowercase hex chars from
//    GetSecureIds>"}. The reply carries the 108-byte token as raw bytes or as a
//    hex or base64 JSON field. The first host that returns a token wins. The
//    recovery blob and the key can be served by different hosts, which is why
//    step 3 and step 4 each walk the host list.
// The proof/secret flow skips step 3.
//
// TLS
// ---
// The api-N.ce-beeai-services.com hosts present certificates from Bee's own
// certificate authority ("BeeCertificateAuthority" and "Bee Intermediate CA"),
// which the platform does not trust. [beeHttpClient] adds those two CA
// certificates to the system roots for Bee requests only, with full chain and
// hostname checks.
//
// Safety
// ------
// Requests only ever go to Bee's own hosts ([BeeAccountAuth.isBeeHost]); there
// is no user-editable host, so the session token, proof and secret cannot be
// sent anywhere else. Redirects are never followed. Every request has a timeout
// ([beeRequestTimeout]) and the whole fetch has an overall limit
// ([beeFetchTimeout]). The PBKDF2 steps run in a background isolate so the UI
// stays responsive. Fetched tokens are checked to be exactly 108 bytes and
// issued for the requested bracelet.
//
// Reuse
// -----
// In testing, the AES key inside the token was the same on every fetch for a
// given bracelet (only the aux bytes and signature changed), and a key saved a
// month earlier still decrypted audio. So a key only has to be fetched once and
// can then be reused across reconnects. This is an observation, not something
// Bee documents or guarantees.
/// Reproduces the Bee app's own account auth so the key can be fetched the way
/// the app does it. Static, so the key page and tests can call it directly.
class BeeAccountAuth {
  static const String authHost = 'auth.beeai-services.com';
  // The Bee app looks up the account's API host with GET /endpoints. These are
  // the fallbacks when that lookup gives nothing: the API host seen in the Bee
  // app's traffic, then the auth host, which also serves the encryption and
  // key paths.
  static const List<String> apiHostCandidates = ['api-3.ce-beeai-services.com', authHost];

  /// Domains of Bee's compute-edge API hosts, the same pair the original Myna
  /// BeeCloud client (BeeAccountAuth.swift) trusts. bee.amazon.dev is Bee's own
  /// domain (Amazon acquired Bee in 2025; its developer API is
  /// api.developer.bee.amazon.dev), and a host here is used only if Bee's own
  /// GET /endpoints returns it.
  static const List<String> apiHostSuffixes = ['.ce-beeai-services.com', '.ce.bee.amazon.dev'];

  /// Whether [host] is one of Bee's: the auth host or a compute-edge API host.
  static bool isBeeHost(String host) {
    final h = host.toLowerCase();
    if (h == authHost) return true;
    return apiHostSuffixes.any((suffix) => h.length > suffix.length && h.endsWith(suffix));
  }

  /// Builds a request URL, refusing any host that isn't one of Bee's.
  static Uri beeUri(String host, String path) {
    if (!isBeeHost(host)) {
      throw ArgumentError.value(host, 'host', 'not a Bee host');
    }
    return Uri(scheme: 'https', host: host.toLowerCase(), path: path);
  }

  /// The host of an API endpoint URL from GET /endpoints, or null when it isn't
  /// an https URL on one of Bee's hosts with the default port.
  static String? apiHostFromEndpointUrl(String raw) {
    var s = raw.trim();
    if (s.isEmpty) return null;
    if (!s.toLowerCase().startsWith('http')) s = 'https://$s';
    final uri = Uri.tryParse(s);
    if (uri == null || uri.scheme != 'https' || uri.host.isEmpty) return null;
    if (uri.hasPort && uri.port != 443) return null;
    return isBeeHost(uri.host) ? uri.host.toLowerCase() : null;
  }

  /// Sends one request to a Bee host with [beeRequestTimeout]. Redirects are
  /// not followed, so the session token, proof and secret headers can never be
  /// carried to another host; a 3xx reply is returned as is and treated as an
  /// error by the caller. Timeouts and network errors (TLS included) become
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
    } on IOException catch (e) {
      throw BeeCloudException(BeeFetchFailure.network, '$e');
    }
  }

  /// Applies [beeFetchTimeout] to a whole fetch's network time.
  static Future<T> _withOverallLimit<T>(Future<T> Function(BeeFetchLimit limit) fetch) {
    final limit = BeeFetchLimit();
    return limit.run(() => fetch(limit));
  }

  static const List<String> recoveryPaths = [
    '/encryption/recovery',
    '/encryption/recovery-blob',
    '/users/me/recovery',
    '/encryption/recovery-key',
  ];

  /// The main in-app path. Full chain: durable session token + recovery
  /// passphrase + device id -> the sealed key token.
  static Future<BeeKeyFetchResult> fetchBraceletKeyWithPassphrase({
    required String sessionToken,
    required String passphrase,
    required String deviceIdHex,
    http.Client? client,
  }) =>
      _withOverallLimit((limit) => _fetchWithPassphrase(sessionToken, passphrase, deviceIdHex, client, limit));

  static Future<BeeKeyFetchResult> _fetchWithPassphrase(
    String sessionToken,
    String passphrase,
    String deviceIdHex,
    http.Client? client,
    BeeFetchLimit limit,
  ) async {
    final c = client ?? beeHttpClient();
    try {
      final ephemeral = await _mintEphemeral(sessionToken: sessionToken, client: c);
      final hosts = await _apiHosts(ephemeral: ephemeral, client: c);

      // The recovery blob can live on a different host from the key endpoint, so
      // take proof and secret from the first host whose blob opens, then look for
      // the key on every host.
      final opener = BeeRecoveryOpener(passphrase, derive: limit.uncounted);
      ({String proof, String secret})? ps;
      BeeCloudException? openError;
      BeeCloudException? otherError;
      for (final apiHost in hosts) {
        try {
          final blob = await _fetchRecoveryBlob(apiHost: apiHost, ephemeral: ephemeral, client: c);
          ps = await opener.open(blob);
          break;
        } on BeeCloudException catch (e) {
          // A blob that won't open means a wrong passphrase, unless another host's opens.
          if (e.reason == BeeFetchFailure.wrongPassphrase) {
            openError = e;
          } else {
            otherError = e;
          }
        }
      }
      if (ps == null) {
        throw openError ?? otherError ?? const BeeCloudException(BeeFetchFailure.recoveryNotFound);
      }
      return await _fetchKeyOnHosts(
        hosts: hosts,
        ephemeral: ephemeral,
        proof: ps.proof,
        secret: ps.secret,
        deviceIdHex: deviceIdHex,
        client: c,
      );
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
      _withOverallLimit((_) => _fetchWithProofSecret(sessionToken, proof, secret, deviceIdHex, client));

  static Future<BeeKeyFetchResult> _fetchWithProofSecret(
    String sessionToken,
    String proof,
    String secret,
    String deviceIdHex,
    http.Client? client,
  ) async {
    final c = client ?? beeHttpClient();
    try {
      final ephemeral = await _mintEphemeral(sessionToken: sessionToken, client: c);
      final hosts = await _apiHosts(ephemeral: ephemeral, client: c);
      return await _fetchKeyOnHosts(
        hosts: hosts,
        ephemeral: ephemeral,
        proof: proof,
        secret: secret,
        deviceIdHex: deviceIdHex,
        client: c,
      );
    } finally {
      if (client == null) c.close();
    }
  }

  /// The account's API host from GET /endpoints first, then the fallbacks.
  static Future<List<String>> _apiHosts({required String ephemeral, required http.Client client}) async {
    final discovered = await _discoverApiHost(ephemeral: ephemeral, client: client);
    return [
      if (discovered != null) discovered,
      for (final host in apiHostCandidates)
        if (host != discovered) host,
    ];
  }

  /// GET {auth}/endpoints (ephemeral-authed) -> the host of the entry whose
  /// "type" is "api", or null if there is none or the lookup fails.
  static Future<String?> _discoverApiHost({required String ephemeral, required http.Client client}) async {
    final http.Response response;
    try {
      response = await _send(
        client,
        'GET',
        beeUri(authHost, '/endpoints'),
        headers: {'Accept': 'application/json', 'x-bee-ephemeral-token': ephemeral},
      );
    } on BeeCloudException {
      return null;
    }
    if (response.statusCode < 200 || response.statusCode >= 300) return null;
    final endpoints = _tryJsonMap(response.bodyBytes)?['endpoints'];
    if (endpoints is! List) return null;
    for (final entry in endpoints) {
      if (entry is Map && entry['type'] == 'api' && entry['url'] is String) {
        final host = apiHostFromEndpointUrl(entry['url'] as String);
        if (host != null) return host;
      }
    }
    return null;
  }

  /// Verify, then fetch the key, on each host in turn; the first token wins.
  /// Verify is sent because the Bee app sends it before the key call; its
  /// answer alone doesn't stop the fetch, since the key call reports a
  /// rejected proof and secret itself.
  static Future<BeeKeyFetchResult> _fetchKeyOnHosts({
    required List<String> hosts,
    required String ephemeral,
    required String proof,
    required String secret,
    required String deviceIdHex,
    required http.Client client,
  }) async {
    Object lastError = const BeeCloudException(BeeFetchFailure.serverError, 'secure-key failed');
    for (final apiHost in hosts) {
      try {
        await _verify(apiHost: apiHost, ephemeral: ephemeral, proof: proof, secret: secret, client: client);
      } on BeeCloudException catch (e) {
        if (e.reason == BeeFetchFailure.network) {
          // Verify never answered on this host (timeout or dead host). The key
          // call would only hang on the same host, so skip it and try the next.
          lastError = e;
          continue;
        }
        // Any other verify failure: carry on to the key call, which gives the
        // real answer.
      }
      try {
        final token = await _fetchKeyToken(
          apiHost: apiHost,
          ephemeral: ephemeral,
          proof: proof,
          secret: secret,
          deviceIdHex: deviceIdHex,
          client: client,
        );
        return BeeKeyFetchResult(token, apiHost);
      } on BeeCloudException catch (e) {
        lastError = e;
      }
    }
    throw lastError;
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

  /// POST {api}/ble/secure-key with the account auth headers. The body is the
  /// Bee app's own: a single snake_case device_id, the lowercase hex of the
  /// first 8 bytes of the GetSecureIds reply.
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
      body: jsonEncode({'device_id': deviceIdHex.toLowerCase()}),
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
