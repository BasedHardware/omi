// The wire protocol of the saved-recordings route: the WebSocket seam, the stream URL and headers,
// and the recording and conversation ids the runner and the user's server agree on (protocol in
// docs/doc/developer/custom-stt.mdx, "Saved recordings"; custody in services/wals/CUSTODY.md).
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/services/wals/wal.dart';

/// One WebSocket to the user's STT server. A seam so tests need no network.
abstract class BacklogSocket {
  /// Text frames from the server, in order. Ends when the socket closes.
  Stream<String> get messages;
  void addBytes(Uint8List data);
  void addText(String text);
  Future<void> close();
}

typedef BacklogSocketConnect = Future<BacklogSocket> Function(Uri url, Map<String, String> headers);

Future<BacklogSocket> connectIoBacklogSocket(Uri url, Map<String, String> headers) async {
  final ws = await WebSocket.connect(url.toString(), headers: headers).timeout(const Duration(seconds: 20));
  return _IoBacklogSocket(ws);
}

class _IoBacklogSocket implements BacklogSocket {
  _IoBacklogSocket(this._ws);
  final WebSocket _ws;
  @override
  Stream<String> get messages => _ws.where((m) => m is String).cast<String>();
  @override
  void addBytes(Uint8List data) => _ws.add(data);
  @override
  void addText(String text) => _ws.add(text);
  @override
  Future<void> close() => _ws.close();
}

/// The server answered with an error or closed before confirming the recording.
class BacklogNotConfirmed implements Exception {
  const BacklogNotConfirmed(this.reason);
  final String reason;
  @override
  String toString() => 'BacklogNotConfirmed($reason)';
}

/// The stream URL for one saved recording: the live provider's URL and params plus the
/// offline-recording parameters (see services/wals/CUSTODY.md).
Uri backlogStreamUrl(CustomSttConfig config, {required String recordingId, required int timerStart}) {
  final request = config.requestConfig;
  final base = Uri.parse((request['url'] as String?) ?? config.effectiveUrl);
  final params = request['params'] != null ? Map<String, String>.from(request['params'] as Map) : (config.params ?? {});
  return base.replace(queryParameters: {
    ...base.queryParameters,
    ...params,
    'source': 'offline',
    'recording_id': recordingId,
    if (timerStart > 0)
      'recorded_at': DateTime.fromMillisecondsSinceEpoch(timerStart * 1000, isUtc: true).toIso8601String(),
  });
}

Map<String, String> backlogHeaders(CustomSttConfig config) {
  final request = config.requestConfig;
  return request['headers'] != null ? Map<String, String>.from(request['headers'] as Map) : (config.headers ?? {});
}

/// Stable per group across retries and restarts: the group only ever holds pending WALs, and a
/// group that grows while it waits gets a new id (its earlier attempt was never confirmed). The
/// device and start time keep it readable; a hash of the members' WAL file names, unique on the
/// phone even when the device clock was unknown (timerStart 0), keeps distinct recordings apart so
/// the server's dedupe never drops one.
String backlogRecordingId(List<Wal> group) {
  final prefix = 'omi-${group.first.id}'.replaceAll(RegExp(r'[^A-Za-z0-9_-]'), '_');
  final digest = sha256.convert(utf8.encode(group.map((w) => w.fileBasename).join('\n'))).toString().substring(0, 16);
  final head = prefix.length > 100 ? prefix.substring(0, 100) : prefix;
  return '$head-$digest';
}

/// The local conversation id for a confirmed recording. The `ondevice-` prefix is what the app
/// treats as phone-only everywhere (kept across server refreshes, deleted with its WAL bytes).
String backlogConversationId(List<Wal> group) => 'ondevice-custom-${backlogRecordingId(group)}';

/// The most segments `from-segments` accepts in one conversation.
const maxUploadSegments = 500;

/// A segment time from the server, or 0 when it is missing or not a number.
double backlogSeconds(Object? value) => value is num && value.isFinite ? value.toDouble() : 0;
