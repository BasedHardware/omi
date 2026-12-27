import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:clock/clock.dart';
import 'package:cryptography/cryptography.dart';
import 'package:flutter/foundation.dart' show compute;
import 'package:http/http.dart' as http;
import 'package:http/io_client.dart';

import 'package:omi/services/devices/connectors/bee_protocol.dart';

// Types, response parsing, recovery-passphrase crypto and TLS trust for the Bee
// key fetch in bee_cloud_api.dart, which documents the flow. Nothing here sends
// a request; secrets are only ever handled in memory.

/// Limit for one request to Bee's servers.
const Duration beeRequestTimeout = Duration(seconds: 15);

/// Limit for a whole key fetch's time on the network, all hosts and steps
/// included, so the key page's Fetch button can never stay disabled behind a
/// stalled request. The passphrase derivation runs on the phone and is not
/// counted (see [BeeFetchLimit]), so a slow phone can't trip it.
const Duration beeFetchTimeout = Duration(seconds: 60);

/// Applies [beeFetchTimeout] to a fetch while pausing it for steps run through
/// [uncounted], such as the PBKDF2 passphrase derivation.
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
  return compute(_beeMnemonicAesKey, normalized);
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
  return compute(_beeLegacyMnemonicAesKey, normalized);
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
