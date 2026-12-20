import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:isolate';
import 'dart:typed_data';

import 'package:clock/clock.dart';
import 'package:cryptography/cryptography.dart';
import 'package:flutter/foundation.dart' show visibleForTesting;
import 'package:http/http.dart' as http;
import 'package:http/io_client.dart';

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

/// Limit for one request to Bee's servers.
const Duration beeRequestTimeout = Duration(seconds: 15);

/// Limit for a whole key fetch's time on the network, all hosts and steps
/// included, so the key page's Fetch button can never stay disabled behind a
/// stalled request. The passphrase derivation runs on the phone and is not
/// counted (see [BeeFetchLimit]), so a slow phone can't trip it.
const Duration beeFetchTimeout = Duration(seconds: 60);

/// Applies [beeFetchTimeout] to a fetch while pausing it for steps run through
/// [uncounted], such as the PBKDF2 passphrase derivation.
@visibleForTesting
class BeeFetchLimit {
  BeeFetchLimit([this.limit = beeFetchTimeout]);

  final Duration limit;
  final Stopwatch _counted = clock.stopwatch();
  final Completer<Never> _expired = Completer<Never>();
  Timer? _timer;
  int _uncountedDepth = 0;

  /// Time counted against [limit] so far.
  Duration get counted => _counted.elapsed;

  void _resume() {
    _counted.start();
    final left = limit - _counted.elapsed;
    _timer = Timer(left.isNegative ? Duration.zero : left, _expire);
  }

  void _pause() {
    _timer?.cancel();
    _timer = null;
    _counted.stop();
  }

  void _expire() {
    if (!_expired.isCompleted) {
      _expired.completeError(const BeeCloudException(BeeFetchFailure.network, 'fetch timed out'));
    }
  }

  /// Runs [fetch] under the limit.
  Future<T> run<T>(Future<T> Function() fetch) async {
    _resume();
    try {
      return await Future.any<T>([fetch(), _expired.future]);
    } finally {
      _pause();
    }
  }

  /// Runs [step] with the limit paused.
  Future<T> uncounted<T>(Future<T> Function() step) async {
    if (_uncountedDepth++ == 0) _pause();
    try {
      return await step();
    } finally {
      if (--_uncountedDepth == 0 && !_expired.isCompleted) _resume();
    }
  }
}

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
        // Bee wraps the real ciphertext in a base64'd JSON envelope
        // ({"cipherText": "<base64>", "version": n}). If this string decodes to
        // JSON, descend into it so we reach cipherText instead of handing the
        // envelope's own bytes to AES-GCM. Raw ciphertext is not valid UTF-8
        // JSON, so it still falls through to consider() unchanged.
        final decoded = _base64Bytes(value);
        if (decoded != null) {
          Object? inner;
          try {
            inner = jsonDecode(utf8.decode(decoded));
          } catch (_) {
            inner = null;
          }
          if (inner is Map || inner is List) {
            walk(inner);
            return;
          }
        }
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
    passphrase.trim().toLowerCase().split(RegExp(r'[ \t\n\r]+')).where((w) => w.isNotEmpty).join(' ');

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

/// Bee's legacy mnemonic derivation: PBKDF2-HMAC-SHA256 (120000 iters, salt
/// "bee-mnemonic-seed-v1") -> 32-byte AES-256-GCM key, with no HKDF step. Older
/// accounts' recovery data is sealed with this key. Runs in a background isolate.
Future<Uint8List> beeLegacyMnemonicAesKey(String passphrase) {
  final normalized = beeNormalizePassphrase(passphrase);
  return Isolate.run(() => _beeLegacyMnemonicAesKey(normalized));
}

Future<Uint8List> _beeLegacyMnemonicAesKey(String normalized) async {
  final pbkdf2 = Pbkdf2(macAlgorithm: Hmac.sha256(), iterations: 120000, bits: 256);
  final key = await pbkdf2.deriveKey(
    secretKey: SecretKey(utf8.encode(normalized)),
    nonce: utf8.encode('bee-mnemonic-seed-v1'),
  );
  return Uint8List.fromList(await key.extractBytes());
}

/// Opens Bee's recovery data with a passphrase, trying the modern key first and
/// the legacy key second, and deriving each key at most once however many
/// blobs it is asked to open.
class BeeRecoveryOpener {
  final String passphrase;

  /// Runs each key derivation; a fetch passes [BeeFetchLimit.uncounted] so the
  /// derivation doesn't count against the fetch's time limit.
  final Future<Uint8List> Function(Future<Uint8List> Function() derive) _derive;
  Uint8List? _modern;
  Uint8List? _legacy;

  BeeRecoveryOpener(this.passphrase, {Future<Uint8List> Function(Future<Uint8List> Function() derive)? derive})
      : _derive = derive ?? ((step) => step());

  Future<({String proof, String secret})> open(List<int> recoveryBlob) async {
    _modern ??= await _derive(() => beeMnemonicAesKey(passphrase));
    try {
      return await beeOpenProofSecret(aesKey: _modern!, recoveryBlob: recoveryBlob);
    } on BeeCloudException catch (e) {
      if (e.reason != BeeFetchFailure.wrongPassphrase) rethrow;
    }
    _legacy ??= await _derive(() => beeLegacyMnemonicAesKey(passphrase));
    return beeOpenProofSecret(aesKey: _legacy!, recoveryBlob: recoveryBlob);
  }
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
}) =>
    BeeRecoveryOpener(passphrase).open(recoveryBlob);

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
    if (!m.isBoundTo(deviceIdHex)) {
      throw const BeeCloudException(BeeFetchFailure.wrongDevice);
    }
    return m;
  }
}

/// Bee's own certificate authority, which signs the certificates of the
/// api-N.ce-beeai-services.com hosts: the self-signed root
/// "BeeCertificateAuthority" (valid 2025 to 2035) and "Bee Intermediate CA".
/// Public CA certificates, not secrets. Copied verbatim from the original Myna
/// app's BeeCloud integration (BeeAccountAuth.swift), which embeds the same two
/// DER certificates as Bee's private PKI.
const List<String> beeCaCertificatesPem = [
  '''
-----BEGIN CERTIFICATE-----
MIIDfzCCAmegAwIBAgIRANp9rGecKAk6t6XGd3GWVHkwDQYJKoZIhvcNAQELBQAw
WTELMAkGA1UEBhMCVVMxDDAKBgNVBAoMA0JlZTEaMBgGA1UECwwRVHJ1c3QgYW5k
IFByaXZhY3kxIDAeBgNVBAMMF0JlZUNlcnRpZmljYXRlQXV0aG9yaXR5MB4XDTI1
MDgyMTE5MjUyNloXDTM1MDgyMTIwMjUyNlowWTELMAkGA1UEBhMCVVMxDDAKBgNV
BAoMA0JlZTEaMBgGA1UECwwRVHJ1c3QgYW5kIFByaXZhY3kxIDAeBgNVBAMMF0Jl
ZUNlcnRpZmljYXRlQXV0aG9yaXR5MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIB
CgKCAQEA7a4dWfEBlstJGQWx2MG9fInEWw4v5e2Sasiw8D09fW77VbSskLEectYl
t8XgM8a2O9JAPkCQ3vNJmIO+6etyPj/DEtjwllSPR5/1qcZXGFMbjRGzmDz2Y6Mr
uPlrGYZZQgSNrnuSSndADCrqSEGLdBzkjXqkuXLXDqdLLTzseNQVfCiN2LDCwFRD
Ugjw4KuiJzSBZ1CQEdug4qauitcif6NOFEiTViAOkXjSmjAdTjN0GDKQdTmDtQYg
NfLuhhfmEB9mdiEm3++AUURQ2Cn+MfP2YAy/5gr3t+ydPRx361mbA1UiWnx7lmLU
xRmZhzeaDmO8vUxxM1jHSXLNxMPMUwIDAQABo0IwQDAPBgNVHRMBAf8EBTADAQH/
MB0GA1UdDgQWBBRAKKN5ASGNfQOKcsdpaFwNki78xzAOBgNVHQ8BAf8EBAMCAYYw
DQYJKoZIhvcNAQELBQADggEBADXy/YcenRwuAbCH57sFcwe/akWsdh7bs9ZNb7dq
g6qzDpitO8yhpEK1DSW2Nmbtxd59rhV5jmnAfFHLEoeOlsSeBLADH3/3uRLV1kIR
M3kUPKOv1FJq7UkK2VzgabpehyeJ4lfozfT983b3AoDvI6quf3Dl2NrCmmUUewrZ
6g+RSR6n6Q/PalGUPtoV+W4OT5j9hS1d0PSNO6QbRRFzW+NZ+aQdLwHQPzwjofSh
vM1JjV7Hz2KOPJwmqHQbCiaayGq5lZIVI3UrqnTIqB/hySEBIJNeyHN3ggORH2JJ
wzMF+xiaNYUCir9ZzsgYiEsuaxEyiS96ydDImWJboALiWmE=
-----END CERTIFICATE-----
''',
  '''
-----BEGIN CERTIFICATE-----
MIID6jCCAtKgAwIBAgIRALHrmuGK83fptFytnWZnJ+0wDQYJKoZIhvcNAQELBQAw
WTELMAkGA1UEBhMCVVMxDDAKBgNVBAoMA0JlZTEaMBgGA1UECwwRVHJ1c3QgYW5k
IFByaXZhY3kxIDAeBgNVBAMMF0JlZUNlcnRpZmljYXRlQXV0aG9yaXR5MB4XDTI1
MTExODAzNDE1M1oXDTM1MDYxOTA0NDE1M1owVTELMAkGA1UEBhMCVVMxDDAKBgNV
BAoMA0JlZTEaMBgGA1UECwwRVHJ1c3QgYW5kIFByaXZhY3kxHDAaBgNVBAMME0Jl
ZSBJbnRlcm1lZGlhdGUgQ0EwggEiMA0GCSqGSIb3DQEBAQUAA4IBDwAwggEKAoIB
AQDPPcMIALGM6yf0Uv4saeCmRBjOGWkAFQsu9Rm3+kyvxJTfnz4Y+QcTdLNdf4TH
LLL65tsMPUTfN+Fx/B3fvlIjal/v68gnqTaHZNKSXDuJmMU3mxU6QJhHqZy8Ca8E
wZuyXM7bOQfUGBPyFYHdUj0kGAOOQNdNg+yv5zoV370kSQko//KqZhrZbziYT3LD
pDiovrKHViya8OJOzxChgOH4MW8fsWrOvmGfSpDohE792Ht3s4WwT8OQIWUqz8z6
OQlp55cFrScgQXhhvEsBy+H++dAX79Kkwztx38GAPun8nC3NMn4GQVhInkhllHd1
F2uXV2bFH7u2bjWq0e+LgDB7AgMBAAGjgbAwga0wEgYDVR0TAQH/BAgwBgEB/wIB
ADAfBgNVHSMEGDAWgBRAKKN5ASGNfQOKcsdpaFwNki78xzAdBgNVHQ4EFgQUyd7e
d5D+oqLfhQb7WwY0wHXX0TIwDgYDVR0PAQH/BAQDAgGGMEcGCCsGAQUFBwEBBDsw
OTA3BggrBgEFBQcwAYYraHR0cDovL29jc3AuYWNtLXBjYS51cy1lYXN0LTIuYW1h
em9uYXdzLmNvbTANBgkqhkiG9w0BAQsFAAOCAQEADmaCGso/Lln694Pm9VKlZ5S9
WOJypDnTbgTzEC8HkqTl1/Qb+Jt3/o0m/9y7tXY63HVDAf0PqSyk0Oaf51yN6yt8
l15nDzqlaXSwbOfKKSmC33Vqlds/2tpuK2VVPhOi8MIsIcl7WhW76/qcLOW/KQWm
tyi5ivFl+v23iW9Oc0xUVy8rhmtpeu9q9EVpLz0IN3KLmWO3XcrjB47BxdcUmpCT
77eQi1L8A5q0glQkppQ00VsRSz/vsOIOytrxwjWqFYS8qaeUs5sd3LE9dj2eiSXf
O7DQDauCiADKtu32MihtwqC6dHwZl9B9Ss5rIFNcYZSpNg5KAKq5KDVeoqDf2g==
-----END CERTIFICATE-----
''',
];

/// An HTTP client for Bee's hosts that trusts the system roots plus Bee's own
/// CA ([beeCaCertificatesPem]), with normal chain and hostname checks. Used
/// only for requests to Bee ([BeeAccountAuth.isBeeHost]).
http.Client beeHttpClient() {
  final context = SecurityContext(withTrustedRoots: true);
  for (final pem in beeCaCertificatesPem) {
    try {
      context.setTrustedCertificatesBytes(utf8.encode(pem));
    } on TlsException {
      // Already trusted or unreadable on this platform; the system roots still apply.
    }
  }
  return IOClient(HttpClient(context: context));
}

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
