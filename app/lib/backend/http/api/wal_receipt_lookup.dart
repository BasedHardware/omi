// Reconcile an ambiguous multipart upload against its owner-scoped batch admission.
part of 'conversations.dart';

/// Persist a hint before sending. It can only cause a metadata lookup. The
/// server derives the receipt from the authenticated owner and freshly hashed
/// bytes. Keep successful hints through the later WAL-index commit.
class _WalUploadAttempt {
  _WalUploadAttempt(this.owner, String url, this.files) {
    final names = files.map((file) => file.uri.pathSegments.last).toList()..sort();
    key = sha256.convert(utf8.encode(jsonEncode([owner, url, names]))).toString();
  }

  static const _preference = 'recentWalUploadAttemptsV1';
  static const _header = 'X-Omi-Wal-Receipt';
  final String owner;
  late final String key;
  final List<File> files;

  List<String> get _recent => SharedPreferencesUtil().getStringList(_preference);
  bool get pending => _recent.contains(key);

  Future<void> remember() async {
    final previous = _recent;
    if (previous.isNotEmpty && previous.first == key) return;
    await SharedPreferencesUtil()
        .saveStringList(_preference, [key, ...previous.where((item) => item != key).take(127)]);
  }

  Future<void> forget() async {
    await SharedPreferencesUtil().saveStringList(_preference, _recent.where((item) => item != key).toList());
  }

  Future<UploadFilesResult?> lookup(String target) async {
    final claims = await _syncFileClaims(files);
    final response = await sendUncaughtApiCall(
      url: '${Env.apiBaseUrl}v2/sync-local-files',
      method: 'PUT',
      headers: {_header: 'lookup'},
      body: _syncProbeBody(target, claims),
      canSend: () => SharedPreferencesUtil().uid == owner,
      retries: 0,
      retryServerErrors: false,
      timeout: const Duration(seconds: 10),
    );
    if (SharedPreferencesUtil().uid != owner) throw const SyncUploadHttpException(401, 'Upload account changed');
    // An older service returns 204 or has no PUT route. Use ordinary admission.
    if ([204, 404, 405].contains(response.statusCode)) return null;
    if (response.statusCode == 429) {
      throw SyncRateLimitedException(
          kind: SyncRateLimitKind.edgeThrottle, retryAfterSeconds: _parseRetryAfterSeconds(response) ?? 20);
    }
    if (response.statusCode != 202 || response.headers['x-omi-wal-receipt'] != 'found') {
      throw SyncUploadHttpException(response.statusCode, 'Upload receipt unavailable');
    }
    final receipt = SyncJobStartResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    if (receipt.jobId.isEmpty || receipt.totalFiles != files.length) {
      throw const SyncUploadHttpException(503, 'Invalid upload receipt');
    }
    return UploadFilesResult.queued(receipt.jobId, pollAfterMs: receipt.pollAfterMs);
  }
}

Future<List<Map<String, String>>> _syncFileClaims(List<File> files) async {
  final claims = <Map<String, String>>[];
  for (final file in files) {
    final digest = await sha256.bind(file.openRead()).first;
    claims.add({'name': file.uri.pathSegments.last, 'sha256': digest.toString()});
  }
  return claims;
}

String _syncProbeBody(String target, List<Map<String, String>> claims) => jsonEncode(
      wire.GeneratedSyncCaptureManifestRequest(
        conversationId: target,
        files: [
          for (final claim in claims)
            wire.GeneratedSyncCaptureManifestFile(name: claim['name']!, sha256: claim['sha256']!),
        ],
      ).toJson(),
    );
