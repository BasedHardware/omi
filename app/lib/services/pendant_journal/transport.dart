// Sends the gap pieces of one drain round over one connection.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:omi/backend/schema/audio_custody_event.dart';

enum JournalOutcome {
  /// The server holds the piece.
  stored,

  /// It holds only the frames its receipts name. The rest can be sent on its own.
  partial,

  /// It holds other bytes at one of these positions. These exact frames can never be stored.
  conflict,

  /// It did not use the piece and never will.
  closed,

  unknown,
}

typedef JournalAnswer = ({JournalOutcome outcome, List<AudioCustodyEvent> receipts});

class JournalTransport {
  JournalTransport(this.endpoint, this.token, this.allowed);

  static const JournalAnswer _unknown = (outcome: JournalOutcome.unknown, receipts: []);
  static const JournalAnswer _closed = (outcome: JournalOutcome.closed, receipts: []);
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
    if (response.statusCode == HttpStatus.unprocessableEntity) return _closed;
    if (response.statusCode != HttpStatus.ok && response.statusCode != HttpStatus.conflict) return _unknown;
    final reply = jsonDecode(utf8.decode(body.takeBytes()));
    if (reply is! Map<String, dynamic>) return _unknown;
    if (response.statusCode == HttpStatus.conflict) return _refusal(reply);
    final receipt = AudioCustodyEvent.parse(reply);
    return receipt == null ? _unknown : (outcome: JournalOutcome.stored, receipts: [receipt]);
  }

  /// A 409 names its reason at the top level or under `detail`, as a word or as an object.
  static JournalAnswer _refusal(Map<String, dynamic> reply) {
    final detail = reply['detail'];
    final body = detail is Map<String, dynamic> ? detail : reply;
    final events = body['events'];
    return switch (body['status'] ?? detail) {
      'closed' => _closed,
      'frame_conflict' => (outcome: JournalOutcome.conflict, receipts: const []),
      'partial' when events is List => (
          outcome: JournalOutcome.partial,
          receipts: [
            for (final event in events)
              if (event is Map<String, dynamic>)
                if (AudioCustodyEvent.parse(event) case final receipt?) receipt
          ],
        ),
      _ => _unknown,
    };
  }

  /// Ends the round's connection. A request still in flight ends with an unknown outcome.
  void close() => _http?.close(force: true);
}
