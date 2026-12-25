// Sends the gap pieces of one drain round over one connection.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:omi/backend/schema/audio_custody_event.dart';

/// [receipt]: the server holds the piece. [closed]: it did not use the piece and never will. Neither: unknown.
typedef JournalAnswer = ({AudioCustodyEvent? receipt, bool closed});

class JournalTransport {
  JournalTransport(this.endpoint, this.token, this.allowed);

  static const JournalAnswer _unknown = (receipt: null, closed: false);
  static const _maxReply = 4 * 1024 * 1024; // A receipt names every frame of its pack.

  final Uri endpoint;
  final Future<String?> Function() token;
  final bool Function() allowed;
  HttpClient? _http;

  Future<JournalAnswer> send(Map<String, dynamic> gap) async {
    try {
      return await _exchange(gap).timeout(const Duration(seconds: 60));
    } catch (_) {
      return _unknown; // Offline, timed out, cut off by [close] or unreadable: the server may still hold it.
    }
  }

  Future<JournalAnswer> _exchange(Map<String, dynamic> gap) async {
    final bearer = await token();
    if (!allowed() || bearer == null || bearer.isEmpty) return _unknown;
    final request = await (_http ??= HttpClient()..connectionTimeout = const Duration(seconds: 10)).postUrl(endpoint);
    if (!allowed()) {
      request.abort();
      return _unknown;
    }
    request.followRedirects = false;
    request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $bearer');
    request.headers.contentType = ContentType.json;
    request.add(utf8.encode(jsonEncode(gap)));
    final response = await request.close();
    final body = BytesBuilder(copy: false);
    await for (final chunk in response) {
      if (body.length + chunk.length > _maxReply) return _unknown;
      body.add(chunk);
    }
    // 422 refuses these exact bytes and neighbours, which no retry can change.
    if (response.statusCode == HttpStatus.unprocessableEntity) return (receipt: null, closed: true);
    if (response.statusCode != HttpStatus.ok && response.statusCode != HttpStatus.conflict) return _unknown;
    final reply = jsonDecode(utf8.decode(body.takeBytes()));
    if (reply is! Map<String, dynamic>) return _unknown;
    if (response.statusCode == HttpStatus.conflict) return (receipt: null, closed: reply['status'] == 'closed');
    return (receipt: AudioCustodyEvent.parse(reply), closed: false);
  }

  /// Ends the round's connection. A request still in flight ends with an unknown outcome.
  void close() => _http?.close(force: true);
}
