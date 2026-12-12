// Fetches signed bracelet keys from approved Bee endpoints.
// Credential-bearing requests stay on the allowlisted HTTPS destination.

import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;
import 'package:omi/services/devices/connectors/bee_protocol.dart';

class BeeCloudException implements Exception {
  final String message;
  const BeeCloudException(this.message);
  @override
  String toString() => message;
}

/// Accepts a binary token or a JSON response containing an encoded token.
Uint8List? beeBraceletTokenFromResponse(List<int> data) {
  Object? body;
  try {
    body = jsonDecode(utf8.decode(data));
  } on FormatException {
    return data.length == beeTokenLength ? Uint8List.fromList(data) : null;
  }
  return _findToken(body);
}

Uint8List? _findToken(Object? value) {
  if (value is String) {
    final material = BeeKeyMaterial.parse(value);
    return material?.isInstallable == true ? material!.bytes : null;
  }
  final children = switch (value) {
    Map() => value.values,
    List() => value,
    _ => const [],
  };
  for (final child in children) {
    final token = _findToken(child);
    if (token != null) return token;
  }
  return null;
}

/// Fetches the key token directly with account headers the user captured from
/// an authenticated Bee app request (proof, secret and a session token).
class BeeCloudApi {
  static const apiHosts = {'api-3.ce-beeai-services.com', 'auth.beeai-services.com'};

  /// POST https://<host>/ble/secure-key with x-bee-proof, x-bee-secret and a
  /// session token (an x-bee-ephemeral-token, or an Authorization Bearer token).
  static Future<Uint8List> fetchBraceletToken({
    required String host,
    required String deviceIdHex,
    required String proof,
    required String secret,
    required String sessionToken,
    http.Client? client,
  }) async {
    final cleanHost = host.trim().toLowerCase();
    if (!apiHosts.contains(cleanHost)) {
      throw const BeeCloudException('Choose an approved Bee API host.');
    }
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

      final request = http.Request('POST', Uri.https(cleanHost, '/ble/secure-key'))
        ..followRedirects = false
        ..headers.addAll(headers)
        ..body = jsonEncode({'deviceId': deviceIdHex});
      final response = await http.Response.fromStream(await c.send(request));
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
