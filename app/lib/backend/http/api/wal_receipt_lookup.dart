// Reconcile an ambiguous multipart upload against its owner-scoped batch admission.
// Keep local audio available until the normal job reconciler confirms it.
part of 'conversations.dart';

bool _definitelyNotAdmitted(http.Response response) =>
    (response.statusCode >= 400 && response.statusCode < 500 && !isSyncContentInProgressResponse(response)) ||
    isSyncUploadRateLimitResponse(response) ||
    syncUploadServerWaitReasonCode(response) == recordCapturePending;

sealed class _ReceiptDecision {
  const _ReceiptDecision();
}

class _SendMultipart extends _ReceiptDecision {
  const _SendMultipart();
}

class _RecoveredJob extends _ReceiptDecision {
  const _RecoveredJob(this.job);
  final UploadFilesResult job;
}

/// The newest upload attempts, newest first, in one small file. They are not preferences: every
/// preferences write re-encodes the whole plist, and every upload writes here.
class _WalUploadAttempts {
  static const _legacyPreference = 'recentWalUploadAttemptsV1';
  static const _limit = 128;

  Future<List<String>>? _loading;
  List<String> _entries = const [];
  List<String>? _stored;
  Future<void> _writes = Future.value();

  static Future<File> _file() async =>
      File('${(await getApplicationDocumentsDirectory()).path}/wal_upload_attempts_v1.json');

  Future<List<String>> read() async {
    await (_loading ??= _load());
    return _entries;
  }

  Future<List<String>> _load() async {
    try {
      final file = await _file();
      if (await file.exists()) {
        _stored = _entries = [...jsonDecode(await file.readAsString()) as List];
      }
    } catch (error) {
      Logger.debug('WAL upload attempts unreadable: ${error.runtimeType}');
    }
    final legacy = SharedPreferencesUtil().getStringList(_legacyPreference);
    if (legacy.isNotEmpty) {
      // A file next to the preference means only its removal was lost.
      if (_stored == null) _entries = legacy;
      await _save();
      if (_stored != null) await SharedPreferencesUtil().remove(_legacyPreference);
    }
    return _entries;
  }

  /// Completes once the file holds the change. A failed write never stops the upload: the hint only
  /// saves bytes.
  Future<void> update(List<String> Function(List<String> entries) change) async {
    await read();
    _entries = change(_entries).take(_limit).toList();
    await _save();
  }

  Future<void> _save() => _writes = _writes.then((_) async {
        final entries = _entries;
        if (listEquals(entries, _stored)) return;
        try {
          final file = await _file();
          final next = File('${file.path}.tmp');
          await next.writeAsString(jsonEncode(entries), flush: true);
          await next.rename(file.path);
          _stored = entries;
        } catch (error) {
          Logger.debug('WAL upload attempts not saved: ${error.runtimeType}');
        }
      });
}

var _walUploadAttempts = _WalUploadAttempts();

/// Forgets the loaded copy, as a restart does.
@visibleForTesting
void reloadWalUploadAttemptsForTesting() => _walUploadAttempts = _WalUploadAttempts();

/// Persist a hint before sending. It can only cause a metadata lookup. The
/// server derives the receipt from the authenticated owner and freshly hashed
/// bytes. Keep successful hints through the later WAL-index commit.
class _WalUploadAttempt {
  _WalUploadAttempt(this.owner, String url, this.files) {
    final names = files.map((file) => file.uri.pathSegments.last).toList()..sort();
    fileKeys = {
      for (final name in names) sha256.convert(utf8.encode(jsonEncode([owner, name]))).toString()
    };
    key = sha256.convert(utf8.encode(jsonEncode([owner, url, names]))).toString();
  }

  static const _header = 'X-Omi-Wal-Receipt';
  final String owner;
  late final String key;
  late final Set<String> fileKeys;
  final List<File> files;

  // V1 entries contain only the exact key. New entries also carry owner-scoped
  // filename hashes to measure overlap. They never authorize a receipt.
  bool _matches(String entry) => entry == key || entry.startsWith('$key:');
  Future<void> remember({bool disconnected = false}) async {
    final entry = [key, if (disconnected) 'offline', ...fileKeys].join(':');
    await _walUploadAttempts.update((entries) => [entry, ...entries.where((e) => !_matches(e))]);
  }

  Future<void> forget() => _walUploadAttempts.update((entries) => entries.where((e) => !_matches(e)).toList());

  static final _telemetry = WalBacklogTelemetry();

  Future<_ReceiptDecision> recover(String target) async {
    final recent = await _walUploadAttempts.read();
    final exact = recent.where(_matches).firstOrNull;
    if (exact == null) {
      if (recent.any((entry) => entry.split(':').skip(1).any(fileKeys.contains))) {
        _telemetry.receiptRecovery(WalReceiptRecoveryOutcome.overlapOnly);
      }
      return const _SendMultipart();
    }
    _telemetry.receiptRecovery(WalReceiptRecoveryOutcome.exactRetry);
    var bytes = 0;
    final claims = await _syncFileClaims(files, onBytes: (n) => bytes += n);
    final body = _syncProbeBody(target, claims);
    for (var probe = 0; probe < 2; probe++) {
      _telemetry.receiptRecovery(WalReceiptRecoveryOutcome.lookup);
      final result = await _lookup(body);
      if (SharedPreferencesUtil().uid != owner) throw const SyncUploadHttpException(401, 'Upload account changed');
      if (result case ApiSuccess(:final data)) {
        _telemetry.receiptRecovery(data == null ? WalReceiptRecoveryOutcome.miss : WalReceiptRecoveryOutcome.hit,
            bytes: data == null ? 0 : bytes);
        if (data == null) _telemetry.receiptRecovery(WalReceiptRecoveryOutcome.fallback);
        return data == null ? const _SendMultipart() : _RecoveredJob(data);
      }
      final problem = (result as ApiFailure<UploadFilesResult?>).problem;
      if (problem.statusCode == 404 || problem.statusCode == 405) {
        _telemetry.receiptRecovery(WalReceiptRecoveryOutcome.miss);
        break;
      }
      _telemetry.receiptRecovery(WalReceiptRecoveryOutcome.error);
      switch (problem.kind) {
        case ApiProblemKind.authTerminal:
        case ApiProblemKind.forbidden:
        case ApiProblemKind.paymentRequired:
          throw SyncUploadHttpException(problem.statusCode ?? 401, 'Receipt lookup requires authorization');
        case ApiProblemKind.authTransient:
          throw problem;
        case ApiProblemKind.rateLimited:
          throw SyncRateLimitedException(
              kind: SyncRateLimitKind.edgeThrottle, retryAfterSeconds: problem.retryAfter?.inSeconds ?? 20);
        case ApiProblemKind.transport:
          // Give a reconnect one chance to recover the receipt. A broken PUT
          // route must eventually let the ordinary idempotent POST proceed.
          if (!exact.split(':').contains('offline')) {
            await remember(disconnected: true);
            throw const SocketException('Receipt lookup connection interrupted');
          }
        case ApiProblemKind.server when probe == 0:
          continue;
        default:
          if (problem.statusCode == 409) throw const SyncUploadHttpException(409, 'Receipt lookup blocked');
      }
      break;
    }
    _telemetry.receiptRecovery(WalReceiptRecoveryOutcome.fallback);
    return const _SendMultipart();
  }

  Future<ApiResult<UploadFilesResult?>> _lookup(String body) async {
    bool currentOwner() => SharedPreferencesUtil().uid == owner;
    var found = false;
    AuthTokenResult? refreshed;
    final result = await executeApi<UploadFilesResult?>(
      request: ApiRequest(
        url: _syncFilesEndpoint,
        method: 'PUT',
        headers: {_header: 'lookup'},
        body: body,
      ),
      canSend: currentOwner,
      send: (request) async {
        final response = await sendUncaughtApiCall(
          url: request.url,
          method: request.method,
          headers: request.headers,
          body: request.body,
          canSend: currentOwner,
          retries: 0,
          retryServerErrors: false,
          timeout: const Duration(seconds: 10),
          onAuthRefresh: (result) => refreshed = result,
        );
        if (response.statusCode == 503 && isSyncUploadRateLimitResponse(response)) {
          _telemetry.receiptRecovery(WalReceiptRecoveryOutcome.error);
          throw SyncRateLimitedException(
              kind: syncRateLimitKindForResponse(response),
              retryAfterSeconds: syncRetryAfterSeconds(response),
              reasonCode: syncRateLimitReasonCode(response),
              statusCode: response.statusCode);
        }
        return response;
      },
      onResponseHeaders: (headers) => found = headers['x-omi-wal-receipt'] == 'found',
      decode: (body) => switch ((found, body)) {
        (false, '') => null, // An ordinary 204, including an older server.
        (false, _) => throw const FormatException('Missing WAL receipt'),
        (true, _) => _decodeReceipt(body),
      },
    );
    if (refreshed case final AuthTokenTransientFailure failure) {
      _telemetry.receiptRecovery(WalReceiptRecoveryOutcome.error);
      throw AuthTokenUnavailableException(failure);
    }
    return result;
  }

  UploadFilesResult _decodeReceipt(String body) {
    final json = jsonDecode(body);
    if (json is! Map<String, dynamic>) throw const FormatException('Invalid WAL receipt');
    final receipt = SyncJobStartResponse.fromJson(json);
    if (receipt.jobId.isEmpty || receipt.totalFiles != files.length) {
      throw const FormatException('Invalid WAL receipt');
    }
    return UploadFilesResult.queued(receipt.jobId, pollAfterMs: receipt.pollAfterMs);
  }
}

Future<List<Map<String, String>>> _syncFileClaims(List<File> files, {void Function(int)? onBytes}) async {
  final claims = <Map<String, String>>[];
  for (final file in files) {
    final stream = file.openRead();
    final digest = await sha256
        .bind(onBytes == null
            ? stream
            : stream.map((chunk) {
                onBytes(chunk.length);
                return chunk;
              }))
        .first;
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
