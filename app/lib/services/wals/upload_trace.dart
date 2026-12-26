enum WalJournalRecovery { fresh, recovered, mixed }

typedef UploadTraceSnapshot = ({
  String trace,
  String? holdState,
  int? holdSealedAtMs,
  int? holdDurationMs,
  int? holdReleasedAtMs,
  int? sealedAtMs,
  bool recovered,
  WalJournalRecovery? journalRecovery,
  String? provenance,
});

/// Measures how long a sealed recording file waits on the phone before the
/// server accepts it, and which upload gate last held it. Measurement only: it
/// never decides whether or when anything uploads, and losing it changes
/// nothing. Held in memory; a restarted app reports `none` for older waits.
///
/// The value travels as one header on the upload,
/// `sealed=<epoch>;first=<epoch>;gate=<label>;attempts=<n>;returned=<n>`, for
/// the oldest file in the batch. Labels are a closed set the server also
/// enforces. `returned` is how many of the files had been lost from the list
/// and were found again: the server counts how many of those really arrive.
/// It is sent as 0 too, which tells the server that this build counts them.
class UploadTrace {
  UploadTrace({DateTime Function()? now}) : _now = now ?? DateTime.now;

  static final UploadTrace instance = UploadTrace();

  static const gates = {
    'none',
    'rate_limited',
    'auto_upload_off',
    'background',
    'retries_exhausted',
    'in_flight',
    'offline',
    'server_hold',
    'other',
  };
  static const int _maxTracked = 256;
  static const int _maxAgeMs = 86400000;
  static const int _maxMeasurementAgeMs = 30 * _maxAgeMs;

  final DateTime Function() _now;
  String? _lastGate;
  DateTime? _lastGateAt;
  final Map<String, ({int first, int attempts})> _attempts = {};
  final Map<String, UploadTraceSnapshot> _pending = {};

  /// An upload pass was held back for [gate]. Unknown labels become `other`.
  void noteGate(String gate) {
    if (gate == 'in_flight') return; // Overlap is supplied by the WAL becoming ready.
    _lastGate = gates.contains(gate) ? gate : 'other';
    _lastGateAt = _now();
  }

  /// Builds the header for an upload whose oldest file is [oldestId], sealed
  /// at [sealedAtSeconds], and parks it under [firstFilePath] for the uploader.
  void prepare({
    required String firstFilePath,
    required String oldestId,
    required int sealedAtSeconds,
    String? holdState,
    int? holdSealedAtMs,
    int? holdReleaseSealedAtMs,
    int? holdReleasedAtMs,
    int? overlapAtMs,
    int? sealedAtMs,
    bool recovered = false,
    WalJournalRecovery? journalRecovery,
    String? provenance,
    int returned = 0,
  }) {
    if (sealedAtSeconds <= 0) return;
    final nowSeconds = _now().millisecondsSinceEpoch ~/ 1000;
    final seen = _attempts[oldestId];
    final entry = (first: seen?.first ?? nowSeconds, attempts: (seen?.attempts ?? 0) + 1);
    if (seen == null && _attempts.length >= _maxTracked) _attempts.remove(_attempts.keys.first);
    _attempts[oldestId] = entry;
    // Only a gate that closed after this file was sealed can have held it.
    final gateAt = _lastGateAt;
    final held = gateAt != null && gateAt.millisecondsSinceEpoch ~/ 1000 >= sealedAtSeconds;
    final overlap = overlapAtMs != null &&
        overlapAtMs >= sealedAtSeconds * 1000 &&
        (!held || overlapAtMs >= gateAt.millisecondsSinceEpoch);
    final gate = overlap ? 'in_flight' : (held ? (_lastGate ?? 'none') : 'none');
    if (_pending.length >= _maxTracked) _pending.remove(_pending.keys.first);
    _pending[firstFilePath] = (
      trace: 'sealed=$sealedAtSeconds;first=${entry.first};gate=$gate;attempts=${entry.attempts};returned=$returned',
      holdState: holdState,
      holdSealedAtMs: holdSealedAtMs,
      holdDurationMs: holdReleasedAtMs == null || holdReleaseSealedAtMs == null
          ? null
          : (holdReleasedAtMs - holdReleaseSealedAtMs).clamp(0, _maxAgeMs),
      holdReleasedAtMs: holdReleasedAtMs,
      sealedAtMs: sealedAtMs,
      recovered: recovered,
      journalRecovery: journalRecovery,
      provenance: provenance,
    );
  }

  /// The header parked for the upload that starts with [firstFilePath], once.
  UploadTraceSnapshot? take(String firstFilePath) => _pending.remove(firstFilePath);

  /// Provenance and the journal clock are independent of the upload-hold experiment.
  Map<String, String> measurementHeadersAtSend(UploadTraceSnapshot? upload) {
    final provenance = upload?.provenance;
    if (provenance == null) return const {};
    final sealedAt = upload?.sealedAtMs;
    final age = sealedAt == null || sealedAt <= 0 ? null : _now().millisecondsSinceEpoch - sealedAt;
    return {
      'X-Omi-Upload-Provenance': provenance,
      if (age != null && age >= 0 && age <= _maxMeasurementAgeMs)
        'X-Omi-Upload-Measurement-Seal-Age-Ms': age.toString(),
    };
  }

  /// Evaluate at each HTTP send, including a replay after authentication.
  Map<String, String> holdHeadersAtSend(UploadTraceSnapshot? upload, {required bool holdEnabled}) {
    final state = upload?.holdState;
    if (state == null) return const {};
    final reportedState = holdEnabled ? state : 'none';
    final holdSealedAtMs = upload?.holdSealedAtMs;
    final sealedAtMs = upload?.sealedAtMs;
    final now = _now().millisecondsSinceEpoch;
    final sealAge = sealedAtMs != null && sealedAtMs > 0 && sealedAtMs <= now ? now - sealedAtMs : null;
    final journalRecovery = holdEnabled ? upload?.journalRecovery : null;
    // A flag-off drain may report none for a WAL previously delayed by a hold.
    final matchesHoldState = reportedState != 'none' || (state == 'none' && holdSealedAtMs == null);
    return {
      'X-Omi-Upload-Hold': reportedState,
      if (upload?.recovered == true || journalRecovery != null)
        'X-Omi-Upload-Recovered': upload?.recovered == true ? '1' : '0',
      if (journalRecovery != null) 'X-Omi-Upload-Journal-Recovery': journalRecovery.name,
      if (holdEnabled && state != 'none' && holdSealedAtMs != null)
        'X-Omi-Upload-Hold-Age-Ms': (now - holdSealedAtMs).clamp(0, _maxAgeMs).toString(),
      if (matchesHoldState && sealAge != null && sealAge <= _maxAgeMs)
        'X-Omi-Upload-Wal-Seal-Age-Ms': sealAge.toString(),
    };
  }

  /// Release is process-local. Recovered WALs retain their legacy hold age.
  Map<String, String> holdSplitHeadersAtSend(UploadTraceSnapshot? upload, {required bool holdEnabled}) {
    final duration = upload?.holdDurationMs;
    final releasedAt = upload?.holdReleasedAtMs;
    final state = upload?.holdState;
    if (!holdEnabled || state == null || state == 'none' || duration == null || releasedAt == null) return const {};
    return {
      'X-Omi-Upload-Hold-Duration-Ms': duration.toString(),
      'X-Omi-Upload-Post-Release-Wait-Ms': (_now().millisecondsSinceEpoch - releasedAt).clamp(0, _maxAgeMs).toString(),
    };
  }

  /// The server accepted the upload whose oldest file is [oldestId].
  void accepted(String oldestId) => _attempts.remove(oldestId);
}
