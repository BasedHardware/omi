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
    bool currentOwner() => SharedPreferencesUtil().uid == owner;
    var found = false;
    final result = await executeApi<UploadFilesResult?>(
      request: ApiRequest(
        url: '${Env.apiBaseUrl}v2/sync-local-files',
        method: 'PUT',
        headers: {_header: 'lookup'},
        body: _syncProbeBody(target, claims),
      ),
      canSend: currentOwner,
      send: (request) => sendUncaughtApiCall(
        url: request.url,
        method: request.method,
        headers: request.headers,
        body: request.body,
        canSend: currentOwner,
        retries: 0,
        retryServerErrors: false,
        timeout: const Duration(seconds: 10),
      ),
      onResponseHeaders: (headers) => found = headers['x-omi-wal-receipt'] == 'found',
      decode: (body) => switch ((found, body)) {
        (false, '') => null, // An ordinary 204, including an older server.
        (false, _) => throw const FormatException('Missing WAL receipt'),
        (true, _) => _decodeReceipt(body),
      },
    );
    if (!currentOwner()) throw const SyncUploadHttpException(401, 'Upload account changed');
    return switch (result) {
      ApiSuccess(:final data) => data,
      ApiFailure(problem: ApiProblem(statusCode: 404 || 405)) => null,
      ApiFailure(problem: ApiProblem(kind: ApiProblemKind.rateLimited, :final retryAfter)) =>
        throw SyncRateLimitedException(
            kind: SyncRateLimitKind.edgeThrottle, retryAfterSeconds: retryAfter?.inSeconds ?? 20),
      ApiFailure(:final problem) =>
        throw SyncUploadHttpException(problem.statusCode ?? 503, 'Upload receipt unavailable'),
    };
  }

  UploadFilesResult _decodeReceipt(String body) {
    final receipt = SyncJobStartResponse.fromJson(jsonDecode(body) as Map<String, dynamic>);
    if (receipt.jobId.isEmpty || receipt.totalFiles != files.length) {
      throw const FormatException('Invalid WAL receipt');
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
