// Send the same sealed extents over either authenticated transport.
// A lost response requires a fresh Offer before retransmission.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:omi/services/telemetry/capture_intervals.dart';
import 'leaf.dart';
import 'store.dart';

typedef JournalSend = Future<dynamic> Function(Map<String, dynamic> envelope, bool socket);

/// Login recovery and the reconnect pump may wake together. Only one may
/// select a page until its Offer/Put and local receipt commit have settled.
/// A busy caller will recheck outstanding work on its existing retry tick.
class JournalReplay {
  bool _busy = false;

  Future<bool> sendNext(PendantJournalStore store, String owner, int generation,
      {required bool live,
      required JournalSend send,
      required bool Function() authorized,
      required bool socket}) async {
    if (_busy || !authorized()) return false;
    _busy = true;
    try {
      final leaves = store.nextPage(owner, generation, live: live);
      return await sendJournalPage(store, leaves, send: send, authorized: authorized, socket: socket);
    } finally {
      _busy = false;
    }
  }
}

/// A lost Put reply always comes back through Offer, including when switching
/// transports. No mutable transport cursor, no retirement on a successful send.
Future<bool> sendJournalPage(
  PendantJournalStore store,
  List<JournalLeaf> leaves, {
  required JournalSend send,
  required bool Function() authorized,
  required bool socket,
}) async {
  if (leaves.isEmpty || !authorized()) return false;
  final offer = envelope(leaves);
  final offered = receiptStates(leaves, offer, await send(offer, socket));
  if (!authorized()) return false;
  final missing = <JournalLeaf>[];
  final stored = <JournalLeaf>[];
  for (var i = 0; i < offered.length; i++) {
    (offered[i] == 'missing' ? missing : stored).add(leaves[i]);
  }
  final owner = leaves.first.key.owner;
  if (stored.isNotEmpty) {
    store.markStored(stored);
    CaptureIntervals.active?.transfer(owner, receipts: stored.length);
  }
  if (missing.isEmpty) return true;
  final put = envelope(missing, put: true);
  CaptureIntervals.active?.transfer(owner, attempts: 1);
  final result = receiptStates(missing, put, await send(put, socket));
  if (!authorized() || result.any((state) => state != 'stored')) return false;
  store.markStored(missing);
  CaptureIntervals.active?.transfer(owner, receipts: missing.length);
  return true;
}

class JournalAdmissionRefused implements Exception {
  final int status;
  const JournalAdmissionRefused(this.status);
}

class JournalTransport {
  final Uri endpoint;
  final Future<String?> Function() token;
  final bool Function() current;

  JournalTransport(this.endpoint, this.token, this.current);

  Future<dynamic> call(Map<String, dynamic> request, bool stream) async {
    final bearer = await token();
    if (!current() || bearer == null || bearer.isEmpty) throw StateError('No current journal principal');
    final http = HttpClient()
      ..connectionTimeout = const Duration(seconds: 5)
      ..findProxy = (_) => 'DIRECT';
    // A redirected websocket handshake must never forward account credentials.
    http.connectionFactory = (uri, proxy, port) {
      if (uri.host != endpoint.host || uri.port != endpoint.port || uri.scheme != endpoint.scheme) {
        throw StateError('Unexpected journal authority');
      }
      return uri.scheme == 'https'
          ? SecureSocket.startConnect(uri.host, uri.port)
          : Socket.startConnect(uri.host, uri.port);
    };
    WebSocket? socket;
    Future<dynamic> exchange() async {
      final headers = {HttpHeaders.authorizationHeader: 'Bearer $bearer'};
      final bytes = Uint8List.fromList(utf8.encode(jsonEncode(request)));
      if (stream) {
        final uri =
            endpoint.replace(scheme: endpoint.scheme == 'https' ? 'wss' : 'ws', path: endpoint.path + '/stream');
        final ws = await WebSocket.connect(uri.toString(),
            headers: headers, protocols: ['omi.pendant.journal.v1'], customClient: http);
        socket = ws;
        if (!current() || ws.protocol != 'omi.pendant.journal.v1') throw StateError('Journal stream refused');
        ws.add(bytes);
        final frame = await ws.first;
        if (frame is! String || frame.length > 32768) throw const FormatException('Invalid journal reply');
        return jsonDecode(frame);
      }
      final post = await http.postUrl(endpoint);
      post.followRedirects = false;
      if (!current()) throw StateError('Expired journal admission');
      headers.forEach(post.headers.set);
      post.headers.contentType = ContentType.json;
      post.add(bytes);
      final response = await post.close();
      if (const {403, 404, 409, 410}.contains(response.statusCode)) {
        throw JournalAdmissionRefused(response.statusCode);
      }
      if (response.statusCode != 200) throw HttpException('Journal refused: ${response.statusCode}');
      final reply = BytesBuilder();
      await for (final chunk in response) {
        if (reply.length + chunk.length > 32768) throw const FormatException('Oversized receipt');
        reply.add(chunk);
      }
      return jsonDecode(utf8.decode(reply.takeBytes()));
    }

    try {
      return await exchange().timeout(const Duration(seconds: 15));
    } finally {
      http.close(force: true);
      unawaited(socket?.close());
    }
  }
}
