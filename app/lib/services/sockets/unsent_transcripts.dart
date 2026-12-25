import 'dart:async';
import 'dart:convert';

import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/sockets/transcription_service.dart';
import 'package:omi/utils/logger.dart';

/// Words a person's own transcription provider returned that Omi was not there to take when the
/// recording ended. They stay on the phone, under the account that spoke them, until Omi is back.
/// Never the audio: only people who chose not to send it get here.
class UnsentTranscripts {
  UnsentTranscripts({IPureSocket Function(String url, String ownerUid)? open, bool Function()? mayUpload})
      : _open = open ?? _omiSocket,
        _mayUpload = mayUpload ?? (() => AccountCutoverRuntime.instance.allowsOfflineQueueUpload);

  static UnsentTranscripts instance = UnsentTranscripts();

  /// About 8 MiB; the oldest recording goes first, as in the live buffer.
  static const maxCharacters = 4 * 1024 * 1024;
  static const _retryDelay = Duration(seconds: 60);

  /// Omi sets a session up before it reads, and does not acknowledge text. A connection still open
  /// this long after the last message has taken it.
  static const _settle = Duration(seconds: 10);

  final IPureSocket Function(String url, String ownerUid) _open;
  final bool Function() _mayUpload;

  /// Whether a recording is live. A second session would take its place as the account's current one.
  bool Function() recording = () => false;

  bool _sending = false;
  Timer? _retry;

  static IPureSocket _omiSocket(String url, String ownerUid) {
    final owner = TranscriptSegmentSocketService.captureListenOwner(ownerUid);
    if (owner == null) throw StateError('no session for the owner');
    return PureSocket(
      url,
      headersProvider: () => buildHeaders(
        requireAuthCheck: true,
        url: url,
        forWebSocket: true,
        sessionSnapshot: owner,
        canSend: () => SharedPreferencesUtil().uid == ownerUid,
      ),
    );
  }

  /// [url] is the Omi connection of the recording, so the words go back to that recording.
  void keep(String ownerUid, String url, List<String> messages) {
    if (ownerUid.isEmpty || messages.isEmpty) return;
    final rows = [
      ...SharedPreferencesUtil().unsentTranscripts(ownerUid),
      jsonEncode({'url': url, 'messages': messages}),
    ];
    while (rows.length > 1 && rows.fold<int>(0, (sum, row) => sum + row.length) > maxCharacters) {
      rows.removeAt(0);
      Logger.warning('[UnsentTranscripts] over the limit, dropped the oldest recording');
    }
    unawaited(SharedPreferencesUtil().saveUnsentTranscripts(ownerUid, rows));
    _retryLater();
  }

  /// Sends what the signed-in account has waiting, oldest first. A recording leaves the phone's list
  /// only after all of it was taken; one that was cut off is sent again whole.
  Future<void> send() async {
    final prefs = SharedPreferencesUtil();
    final uid = prefs.uid;
    if (_sending || uid.isEmpty || prefs.unsentTranscripts(uid).isEmpty) return;
    _sending = true;
    try {
      while (_maySend(uid)) {
        final row = prefs.unsentTranscripts(uid).firstOrNull;
        if (row == null || !await _deliver(uid, row)) break;
        await prefs.saveUnsentTranscripts(uid, [...prefs.unsentTranscripts(uid)]..remove(row));
      }
    } catch (e) {
      Logger.debug('[UnsentTranscripts] not sent: ${e.runtimeType}');
    } finally {
      _sending = false;
      if (prefs.uid == uid && prefs.unsentTranscripts(uid).isNotEmpty) _retryLater();
    }
  }

  bool _maySend(String uid) {
    final prefs = SharedPreferencesUtil();
    return prefs.uid == uid && _mayUpload() && !recording() && !prefs.getBool(OnDeviceSettingsStore.keepOnDeviceKey);
  }

  Future<bool> _deliver(String uid, String row) async {
    final Map<String, dynamic> saved;
    try {
      saved = jsonDecode(row) as Map<String, dynamic>;
    } on FormatException {
      return true;
    }
    final socket = _open(saved['url'] as String, uid);
    try {
      if (!await socket.connect() || !_maySend(uid)) return false;
      for (final message in saved['messages'] as List) {
        socket.send(message);
      }
      await Future<void>.delayed(_settle);
      return socket.status == PureSocketStatus.connected && SharedPreferencesUtil().uid == uid;
    } finally {
      await socket.stop();
    }
  }

  void _retryLater() {
    _retry?.cancel();
    _retry = Timer(_retryDelay, () => unawaited(send()));
  }
}
