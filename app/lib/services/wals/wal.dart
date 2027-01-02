// The WAL (write-ahead log) model: chunked audio file naming, recording
// metadata, and the chunk/flush timing constants shared by live and batch
// capture paths.
//
// Filenames are a wire contract -- they carry source, codec and timing tokens
// that backend sync intake decodes on, and a mislabeled codec token silently
// decodes as the wrong codec (still HTTP 200), so naming schemes here must
// stay in sync with backend/utils/sync (CUSTODY.md).
import 'custody_index.dart';
import 'dart:math';
import 'dart:convert';
import 'package:omi/services/wals/wal_ring_position.dart';

import 'package:crypto/crypto.dart';

import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/geolocation.dart';

part 'wal_sync_display.dart';
part 'wal_processing.dart';

/// Both UUID and content-addressed receipts use this name. Older rows may store a full path.
bool isRingMarkerName(String name) =>
    name.endsWith('.ring-empty') && name.startsWith('custody_empty_', name.lastIndexOf('/') + 1);

const chunkSizeInSeconds = 60;

/// The app-cache folder (relative `filePath` prefix) holding pendant playback copies.
const walPlaybackCopyDirectory = 'omi_playback';
const flushIntervalInSeconds = 90;

const sdcardChunkSizeSecs = 60;
const newFrameSyncDelaySeconds = 15;
const framesPerFlashPage = 8;
const secondsPerFlashPage = 1.4;

/// [WalStatus.uploaded] retains the file during processing. [WalStatus.synced] stops
/// uploads but never proves audio custody by itself. Rejected uploads retry daily
/// for seven days (invalid clocks weekly). Unsupported audio and files beyond the
/// server window stay local without retries.
enum WalStatus {
  inProgress,
  miss,
  uploaded,
  synced,
  corrupted,
  outsideRecoveryWindow,
  unsupportedAudio,
  uploadRejected,
}

enum WalStorage { mem, disk, sdcard, flashPage }

enum SyncMethod { ble }

/// What the phone knows about the server holding a recording's sound. Persisted by name; absent on
/// rows written before the field existed and on rows nothing has judged yet.
enum WalAudioEvidence {
  /// Released only because the saved transcript seems to cover it. The server never confirmed the sound.
  transcriptOnly('transcript_only'),

  /// Only meaningful for cleanup with a matching byte digest. Older clients trusted job completion.
  serverAudio('server_audio');

  const WalAudioEvidence(this.wireName);
  final String wireName;

  static WalAudioEvidence? parse(Object? value) => values.where((e) => e.wireName == value).firstOrNull;
}

/// Bounded reasons an upload was refused, persisted so the row can say which
/// refusal it was instead of a bare "Failed". Tokens, never server prose.
class WalUploadRejection {
  static const invalidCaptureTime = 'invalid_capture_time';
  static const tooLarge = 'too_large';
  static const serverRefused = 'server_refused';
  static const audioDecodeFailed = 'audio_decode_failed';
  static const invalidFile = 'invalid_file';
  static const emptyClip = 'empty_clip';
  static const malformedMultipart = 'malformed_multipart';
  static const tooManyParts = 'too_many_parts';

  static String bounded(String? code) => const {
        emptyClip,
        invalidCaptureTime,
        tooLarge,
        serverRefused,
        audioDecodeFailed,
        invalidFile,
        malformedMultipart,
        tooManyParts,
      }.contains(code)
          ? code!
          : serverRefused;
}

enum WalCaptureTimeClass { live, historical, unknown }

WalCaptureTimeClass walCaptureTimeClass(Wal wal, int nowSeconds) {
  if (!walClockPriorityOff &&
      (wal.timerStart <= 0 ||
          wal.timerStart > nowSeconds ||
          (wal.status == WalStatus.uploadRejected &&
              wal.uploadRejectionReason == WalUploadRejection.invalidCaptureTime))) {
    return WalCaptureTimeClass.unknown;
  }
  return nowSeconds - wal.timerStart <= liveCaptureMaxAgeSeconds
      ? WalCaptureTimeClass.live
      : WalCaptureTimeClass.historical;
}

bool isLiveCaptureWal(Wal wal, int nowSeconds) => walCaptureTimeClass(wal, nowSeconds) == WalCaptureTimeClass.live;

class WalStats {
  final int totalFiles;
  final int phoneFiles;
  final int sdcardFiles;
  final int fromSdcardFiles;
  final int limitlessFiles;
  final int fromFlashPageFiles;
  final int phoneSize;
  final int sdcardSize;
  final int syncedFiles;
  final int missedFiles;

  WalStats({
    required this.totalFiles,
    required this.phoneFiles,
    required this.sdcardFiles,
    required this.fromSdcardFiles,
    required this.limitlessFiles,
    required this.fromFlashPageFiles,
    required this.phoneSize,
    required this.sdcardSize,
    required this.syncedFiles,
    required this.missedFiles,
  });

  int get sdcardRelatedFiles => sdcardFiles + fromSdcardFiles;
  int get flashPageRelatedFiles => limitlessFiles + fromFlashPageFiles;

  String get totalSizeFormatted => _formatBytes(phoneSize + sdcardSize);
  String get phoneSizeFormatted => _formatBytes(phoneSize);
  String get sdcardSizeFormatted => _formatBytes(sdcardSize);

  String _formatBytes(int bytes) {
    if (bytes < 1024) return '$bytes B';
    if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
    if (bytes < 1024 * 1024 * 1024) return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
    return '${(bytes / (1024 * 1024 * 1024)).toStringAsFixed(1)} GB';
  }
}

/// [stamp] and [version] name the index state a load read (see walIndexImageStamp); [generation] is
/// the SQLite store's.
typedef WalLoadStamp = ({String stamp, String? version, int? generation});

class Wal implements CustodyIndexRow {
  @override
  String get custodyPath => audioReclaimed ? '' : filePath ?? getFileName();

  /// Runtime ordinal from a validated index load, used to seed the index owner
  /// without sending or serializing the unchanged history back to it.
  int? loadedIndexToken;

  /// The exact file validated by the loader, including backup recovery.
  String? loadedIndexSource;

  /// What the read that gave this row its token saw, one object for all rows of a load.
  WalLoadStamp? loadStamp;

  /// [walRowKey]'s last key and the identity fields it was built from (runtime only).
  Object? rowKeyMemo;

  // Persisted object fields follow replacement semantics (see persistentFingerprint).
  // Subscribers track identity: device timestamps and paths can change.
  // Rows of one ledger share these lists: a set per row was a third of a long list's memory.
  List<void Function(Wal)> _changeListeners = const [];
  List<void Function(Wal)> _viewChangeListeners = const [];
  // A strong static reference to a bound method would keep its whole ledger alive.
  static WeakReference<List<void Function(Wal)>>? _lastListeners;

  static List<void Function(Wal)> _withListener(List<void Function(Wal)> current, void Function(Wal) listener) {
    if (current.contains(listener)) return current;
    final last = _lastListeners?.target;
    if (current.isEmpty && last != null && last.single == listener) return last;
    final next = List<void Function(Wal)>.unmodifiable([...current, listener]);
    if (current.isEmpty) _lastListeners = WeakReference(next);
    return next;
  }

  static List<void Function(Wal)> _withoutListener(List<void Function(Wal)> current, void Function(Wal) listener) =>
      !current.contains(listener)
          ? current
          : current.length == 1
              ? const []
              : List.unmodifiable(current.where((other) => other != listener));

  void addViewChangeListener(void Function(Wal) listener) =>
      _viewChangeListeners = _withListener(_viewChangeListeners, listener);
  void removeViewChangeListener(void Function(Wal) listener) =>
      _viewChangeListeners = _withoutListener(_viewChangeListeners, listener);
  void _viewChanged() {
    for (final listener in _viewChangeListeners) {
      listener(this);
    }
  }

  void addChangeListener(void Function(Wal) listener) => _changeListeners = _withListener(_changeListeners, listener);
  void removeChangeListener(void Function(Wal) listener) =>
      _changeListeners = _withoutListener(_changeListeners, listener);
  // Baseline for a three-way merge if another ledger commits first. Only a dirty, tracked
  // recording retains a baseline. Untouched history never acquires an extra JSON copy.
  Map<String, dynamic>? _indexBeforeChange;
  void _changing() {
    if (_storage != WalStorage.mem && _changeListeners.isNotEmpty) _indexBeforeChange ??= toJson();
  }

  Map<String, dynamic>? takeIndexBeforeChange() {
    final before = _indexBeforeChange;
    _indexBeforeChange = null;
    return before;
  }

  void _changed() {
    _viewChanged();
    for (final listener in _changeListeners) {
      listener(this);
    }
  }

  int _timerStart;
  int get timerStart => _timerStart;
  set timerStart(int value) {
    if (_timerStart == value) return;
    _changing();
    _timerStart = value;
    _id = null;
    _changed();
  }

  BleAudioCodec _codec;
  BleAudioCodec get codec => _codec;
  set codec(BleAudioCodec value) {
    if (_codec == value) return;
    _changing();
    _codec = value;
    _changed();
  }

  int _channel;
  int get channel => _channel;
  set channel(int value) {
    if (_channel == value) return;
    _changing();
    _channel = value;
    _changed();
  }

  int _sampleRate;
  int get sampleRate => _sampleRate;
  set sampleRate(int value) {
    if (_sampleRate == value) return;
    _changing();
    _sampleRate = value;
    _changed();
  }

  int _seconds;
  int get seconds => _seconds;
  set seconds(int value) {
    if (_seconds == value) return;
    _changing();
    _seconds = value;
    _changed();
  }

  String _device;
  @override
  String get device => _device;
  set device(String value) {
    if (_device == value) return;
    _changing();
    _device = value;
    _id = null;
    _changed();
  }

  String? _deviceModel;
  String? get deviceModel => _deviceModel;
  set deviceModel(String? value) {
    if (_deviceModel == value) return;
    _changing();
    _deviceModel = value;
    _changed();
  }

  WalStatus _status;
  @override
  WalStatus get status => _status;
  set status(WalStatus value) {
    if (_status == value) return;
    _changing();
    _status = value;
    if (value != WalStatus.uploaded) {
      _serverHeld = false;
      _allowanceHeld = false;
    }
    // A row that returns to custody is no longer released by its transcript; the next release decides.
    if (value != WalStatus.synced && _audioEvidence == WalAudioEvidence.transcriptOnly) _audioEvidence = null;
    if (value != WalStatus.miss) {
      _autoJobRetryAt = 0;
      _recordWaitCopy = false;
      _recordWaitLongAnswers = 0;
      _recordWaitUntil = 0;
    }
    _changed();
  }

  WalStorage _storage;
  @override
  WalStorage get storage => _storage;
  set storage(WalStorage value) {
    if (_storage == value) return;
    _changing();
    _storage = value;
    _changed();
  }

  /// Explicit phone-only custody. Never admitted to a cloud audio drain.
  bool _onDeviceOnly;
  bool _releasing = false;
  bool get onDeviceOnly => _onDeviceOnly || _releasing;

  set onDeviceOnly(bool value) {
    if (_onDeviceOnly == value) return;
    _changing();
    _onDeviceOnly = value;
    // The cloud path transcribes a released recording from its audio.
    if (!value) _onDeviceTranscript = null;
    _changed();
  }

  /// Explicit Transcribe Later consent: only a manual upload may release this hold.
  // New orphan rows need a file-specific playback/upload identity: producer
  // collision and fractional suffixes can share the legacy device/second id.
  // Existing and released rows keep their original id.
  final bool recoveredOrphan;
  String? _orphanIdentityPath, _orphanIdentity;

  /// A pendant playback copy (ruling David 2026-11-29): live frames the socket delivered, kept in
  /// the app cache only so recent conversations play from the phone. Never custody: never
  /// uploaded, stamped, judged for transcript coverage or adopted as an orphan; it ages out with
  /// the 7-day retention policy and is deleted at sign-out.
  @override
  final bool playbackCopy;

  bool _holdForUser;
  bool get holdForUser => _holdForUser;
  set holdForUser(bool value) {
    if (_holdForUser == value) return;
    _changing();
    _holdForUser = value;
    _changed();
  }

  DeviceType? _deviceType;
  DeviceType? get deviceType => _deviceType;
  set deviceType(DeviceType? value) {
    if (_deviceType == value) return;
    _changing();
    _deviceType = value;
    _changed();
  }

  Map<String, dynamic>? _onDeviceConversation;
  Map<String, dynamic>? get onDeviceConversation => _onDeviceConversation;
  set onDeviceConversation(Map<String, dynamic>? value) {
    if (_onDeviceConversation == value) return;
    _changing();
    _onDeviceConversation = value;
    if (value != null) _onDeviceTranscript = null;
    _changed();
  }

  /// Immutable continuation input, retained until conversation receipt is durable.
  Map<String, dynamic>? _onDevicePreparedUpload;
  Map<String, dynamic>? get onDevicePreparedUpload => _onDevicePreparedUpload;
  set onDevicePreparedUpload(Map<String, dynamic>? value) {
    if (_onDevicePreparedUpload == value) return;
    _changing();
    _onDevicePreparedUpload = value;
    _changed();
  }

  /// The runner's decoded transcript of this file, kept until the server accepts it so a retry
  /// does not decode the audio again. Times are relative to this recording. `session` is set once
  /// the server has accepted the upload under that id but could not return the conversation.
  Map<String, dynamic>? _onDeviceTranscript;
  Map<String, dynamic>? get onDeviceTranscript => _onDeviceTranscript;
  set onDeviceTranscript(Map<String, dynamic>? value) {
    if (_onDeviceTranscript == value) return;
    _changing();
    _onDeviceTranscript = value;
    _changed();
  }

  String? _onDeviceUploadFailure;
  String? get onDeviceUploadFailure => _onDeviceUploadFailure;
  set onDeviceUploadFailure(String? value) {
    if (_onDeviceUploadFailure == value) return;
    _changing();
    _onDeviceUploadFailure = value;
    _changed();
  }

  /// Recording-time custody evidence. Null identifies pre-fix dev records.
  bool? _capturedOnDeviceOnly;
  bool? get capturedOnDeviceOnly => _capturedOnDeviceOnly;
  set capturedOnDeviceOnly(bool? value) {
    if (_capturedOnDeviceOnly == value) return;
    _changing();
    _capturedOnDeviceOnly = value;
    _changed();
  }

  /// Imported device storage was never part of the phone's live STT route.
  /// Repair only the erroneous pre-fix stamp, preserving explicit capture consent.
  void repairLegacyImportedCustody() {
    if (capturedOnDeviceOnly == null &&
        onDeviceConversation == null &&
        (originalStorage == WalStorage.sdcard || originalStorage == WalStorage.flashPage)) {
      onDeviceOnly = false;
    }
  }

  // A missing path without this marker is still a damaged custody reference.
  bool _audioReclaimed = false;
  bool get audioReclaimed => _audioReclaimed;

  void markAudioReclaimed() {
    _changing();
    _audioReclaimed = true;
    _filePath = null;
    _onDeviceTranscript = null;
    _changed();
  }

  String? _filePath;
  String? get filePath => _filePath;

  /// A pendant custody receipt can hold the only copy of an undecodable record. It is never audio.
  bool get isRingMarker => isRingMarkerName(_filePath ?? '');

  String? _basenameOf;
  String _basename = '';

  /// Test-only: how many times a [fileBasename] was computed rather than reused.
  static int basenameComputations = 0;

  /// The last segment of [filePath], or [getFileName] without one. Memoized per path
  /// string: every deletion compares it against each tracked row on the UI isolate.
  String get fileBasename {
    final path = _filePath;
    if (path == null || path.isEmpty) return getFileName() as String;
    if (!identical(path, _basenameOf)) {
      basenameComputations++;
      _basename = path.split('/').last;
      _basenameOf = path;
    }
    return _basename;
  }

  /// Bumped on any row's [filePath] change: file-reference counts are only good until then.
  static int filePathWrites = 0;

  set filePath(String? value) {
    if (_filePath == value) return;
    filePathWrites++;
    _changing();
    _audioReclaimed = false;
    _filePath = value;
    _changed();
  }

  List<List<int>> data;
  int _storageOffset = 0;
  int get storageOffset => _storageOffset;
  set storageOffset(int value) {
    if (_storageOffset == value) return;
    _changing();
    _storageOffset = value;
    _changed();
  }

  int _storageTotalBytes = 0;
  @override
  int get storageTotalBytes => _storageTotalBytes;
  set storageTotalBytes(int value) {
    if (_storageTotalBytes == value) return;
    _changing();
    _storageTotalBytes = value;
    _changed();
  }

  int _fileNum = 1;
  int get fileNum => _fileNum;
  set fileNum(int value) {
    if (_fileNum == value) return;
    _changing();
    _fileNum = value;
    _changed();
  }

  bool _isSyncing = false;
  bool get isSyncing => _isSyncing;
  set isSyncing(bool value) {
    if (_isSyncing == value) return;
    _isSyncing = value;
    _viewChanged();
  }

  DateTime? _syncStartedAt;
  DateTime? get syncStartedAt => _syncStartedAt;
  set syncStartedAt(DateTime? value) {
    if (_syncStartedAt == value) return;
    _syncStartedAt = value;
    _viewChanged();
  }

  int? _syncEtaSeconds;
  int? get syncEtaSeconds => _syncEtaSeconds;
  set syncEtaSeconds(int? value) {
    if (_syncEtaSeconds == value) return;
    _syncEtaSeconds = value;
    _viewChanged();
  }

  double? _syncSpeedKBps;
  double? get syncSpeedKBps => _syncSpeedKBps;
  set syncSpeedKBps(double? value) {
    if (_syncSpeedKBps == value) return;
    _syncSpeedKBps = value;
    _viewChanged();
  }

  /// 0..1 fraction of this recording's device transfer. Runtime only.
  /// Null when this recording is not the active device download.
  /// Zero means the transfer has started but no countable bytes have arrived.
  double? _deviceDownloadFraction;
  double? get deviceDownloadFraction => _deviceDownloadFraction;
  set deviceDownloadFraction(double? value) {
    if (_deviceDownloadFraction == value) return;
    _deviceDownloadFraction = value;
    _viewChanged();
  }

  SyncMethod syncMethod = SyncMethod.ble;

  int _frameSize = 160;
  int get frameSize => _frameSize;
  set frameSize(int value) {
    if (_frameSize == value) return;
    _changing();
    _frameSize = value;
    _changed();
  }

  int _totalFrames = 0;
  @override
  int get totalFrames => _totalFrames;
  set totalFrames(int value) {
    if (_totalFrames == value) return;
    _changing();
    _totalFrames = value;
    _changed();
  }

  int _syncedFrameOffset = 0;
  int get syncedFrameOffset => _syncedFrameOffset;
  set syncedFrameOffset(int value) {
    if (_syncedFrameOffset == value) return;
    _changing();
    _syncedFrameOffset = value;
    _changed();
  }

  WalStorage? _originalStorage;
  WalStorage? get originalStorage => _originalStorage;
  set originalStorage(WalStorage? value) {
    if (_originalStorage == value) return;
    _changing();
    _originalStorage = value;
    _changed();
  }

  /// The conversation this WAL belongs to. Stamped when ConversationProcessingStartedEvent
  /// arrives so WALs survive app kill and can be recovered on startup.
  String? _conversationId;
  String? get conversationId => _conversationId;
  set conversationId(String? value) {
    if (_conversationId == value) return;
    _changing();
    _conversationId = value;
    _changed();
  }

  /// Dart kept capturing on the original device after the live handoff.
  /// Only capture time can reconcile these files, even after an index reload.
  final bool parkedWithoutSession;

  // Keep the original capture for receipt and discard checks. The legacy JSON
  // session field holds the wire ID so a rollback retries exactly the same pair.
  String? _splitSession;
  String? get uploadSessionId => _splitSession ?? recordingSessionId;
  bool _awaitingSplitSave = false;
  bool get awaitingSplitSave => _awaitingSplitSave;
  bool _uploadStarted = false;
  void noteUploadStarted() => _uploadStarted = true;

  void confirmSplitSave(Map<String, dynamic>? saved) {
    if (_awaitingSplitSave &&
        saved?['recording_session_id'] == _splitSession &&
        saved?['conversation_id'] == conversationId &&
        saved?['source_recording_session_id'] == recordingSessionId) {
      _awaitingSplitSave = false;
    }
  }

  /// Binds a file that was never offered for upload. False leaves the row as it was. A file without a
  /// capture session is placed by its capture time, so it never takes a pair.
  bool bindSplitUpload(String conversation, String session) {
    if (recordingSessionId?.isNotEmpty != true ||
        conversationId != null ||
        isSyncing ||
        _uploadStarted ||
        jobId != null ||
        uploadedAt != 0 ||
        recordWaitCopy ||
        retryCount != 0 ||
        lastRetryAt != 0 ||
        holdForUser ||
        onDeviceOnly) {
      return false;
    }
    _changing();
    _conversationId = conversation;
    _splitSession = session;
    _awaitingSplitSave = true;
    _changed();
    return true;
  }

  /// Client recording id (`activeRecordingId` / `external_data.recording_session_id`).
  /// Stamped when the WAL is created so a safety copy that misses
  /// ConversationProcessingStarted can still bind to the live conversation.
  String? _recordingSessionId;
  String? get recordingSessionId => _recordingSessionId;
  set recordingSessionId(String? value) {
    if (_recordingSessionId == value) return;
    _changing();
    _recordingSessionId = value;
    _changed();
  }

  /// The account that created this recording, stamped from the signed-in uid
  /// at creation (or back-filled at logout). Loaded records owned by another
  /// account are parked durably instead of being loaded, so a session never
  /// renders or uploads another account's recordings after an account switch.
  /// Null on records written before this field existed (pre-upgrade data).
  String? _ownerUid;
  @override
  String? get ownerUid => _ownerUid;
  set ownerUid(String? value) {
    if (_ownerUid == value) return;
    _changing();
    _ownerUid = value;
    _changed();
  }

  String? _captureRoot;
  String? get captureRoot => _captureRoot;
  set captureRoot(String? value) {
    if (_captureRoot == value) return;
    _changing();
    _captureRoot = value;
    _changed();
  }

  int? _sourceFrameStart;
  int? get sourceFrameStart => _sourceFrameStart;
  set sourceFrameStart(int? value) {
    if (_sourceFrameStart == value) return;
    _changing();
    _sourceFrameStart = value;
    _changed();
  }

  int? _sourceClockEpoch;
  int? get sourceClockEpoch => _sourceClockEpoch;
  set sourceClockEpoch(int? value) {
    if (_sourceClockEpoch == value) return;
    _changing();
    _sourceClockEpoch = value;
    _changed();
  }

  int? _liveRingId;
  @override
  int? get liveRingId => _liveRingId;
  set liveRingId(int? value) {
    if (_liveRingId == value) return;
    _changing();
    _liveRingId = value;
    _changed();
  }

  int? _liveOrdinalStart;
  @override
  int? get liveOrdinalStart => _liveOrdinalStart;
  set liveOrdinalStart(int? value) {
    if (_liveOrdinalStart == value) return;
    _changing();
    _liveOrdinalStart = value;
    _changed();
  }

  int? _liveOrdinalEnd;
  @override
  int? get liveOrdinalEnd => _liveOrdinalEnd;
  set liveOrdinalEnd(int? value) {
    if (_liveOrdinalEnd == value) return;
    _changing();
    _liveOrdinalEnd = value;
    _changed();
  }

  int? liveConnectionEpoch;

  // Persisted batch coordinates. Ordinary live epochs remain process-local.
  String? _batchLiveSession;
  @override
  String? get batchLiveSession => _batchLiveSession;
  set batchLiveSession(String? value) {
    if (_batchLiveSession == value) return;
    _changing();
    _batchLiveSession = value;
    _changed();
  }

  String? _liveDeviceId;
  @override
  String? get liveDeviceId => _liveDeviceId;
  set liveDeviceId(String? value) {
    if (_liveDeviceId == value) return;
    _changing();
    _liveDeviceId = value;
    _changed();
  }

  /// A replayed journal is recoverable audio, not yet a persisted index row.
  bool recoveredBatchJournal = false;

  /// A prior process durably held this file. Upload telemetry only.
  bool recoveredMobileBatchHold = false;

  // Ring download coordinates commit atomically with the WAL index. They are
  // independent of transient BLE epochs and survive a crash before custody save.
  WalRingPosition? _ringPosition;
  WalRingPosition? get ringPosition => _ringPosition;
  set ringPosition(WalRingPosition? value) {
    if (identical(value, _ringPosition)) return;
    _changing();
    _ringPosition = value;
    _changed();
  }

  final String? micEpoch;
  int? _micSampleStart;
  int? get micSampleStart => _micSampleStart;
  set micSampleStart(int? value) {
    if (value == _micSampleStart) return;
    _changing();
    _micSampleStart = value;
    _changed();
  }

  int? _downloadRingId;
  @override
  int? get downloadRingId => _downloadRingId;
  set downloadRingId(int? value) {
    if (_downloadRingId == value) return;
    _changing();
    _downloadRingId = value;
    _changed();
  }

  int? _downloadSeqStart;
  @override
  int? get downloadSeqStart => _downloadSeqStart;
  set downloadSeqStart(int? value) {
    if (_downloadSeqStart == value) return;
    _changing();
    _downloadSeqStart = value;
    _changed();
  }

  int? _downloadSeqEnd;
  @override
  int? get downloadSeqEnd => _downloadSeqEnd;
  set downloadSeqEnd(int? value) {
    if (_downloadSeqEnd == value) return;
    _changing();
    _downloadSeqEnd = value;
    _changed();
  }

  String? _liveFileWriteId;
  String? get liveFileWriteId => _liveFileWriteId;
  set liveFileWriteId(String? value) {
    if (_liveFileWriteId == value) return;
    _changing();
    _liveFileWriteId = value;
    _changed();
  }

  /// SHA-256 of the immutable fsynced file, using the upload manifest digest.
  /// Absent on legacy indexes: they cannot supply pendant reclaim authority.
  String? _fileSha256;
  @override
  String? get fileSha256 => _fileSha256;
  set fileSha256(String? value) {
    if (_fileSha256 == value) return;
    _changing();
    _fileSha256 = value;
    _changed();
  }

  /// Wall-clock milliseconds after this mobile batch file flushed and closed.
  int? _sealedAtMs;
  int? get sealedAtMs => _sealedAtMs;
  set sealedAtMs(int? value) {
    if (_sealedAtMs == value) return;
    _changing();
    _sealedAtMs = value;
    _changed();
  }

  // Measurement only. A recovered WAL remains immediately eligible to upload.
  ({int sealedAtMs, String state})? _mobileBatchHold;
  ({int sealedAtMs, String state})? get mobileBatchHold => _mobileBatchHold;
  set mobileBatchHold(({int sealedAtMs, String state})? value) {
    if (_mobileBatchHold == value) return;
    _changing();
    _mobileBatchHold = value;
    _changed();
  }

  int? _downloadFileBytes;
  @override
  int? get downloadFileBytes => _downloadFileBytes;
  set downloadFileBytes(int? value) {
    if (_downloadFileBytes == value) return;
    _changing();
    _downloadFileBytes = value;
    _changed();
  }

  /// Canonical start-time location snapshot for delayed/offline finalization.
  Geolocation? _geolocation;
  Geolocation? get geolocation => _geolocation;
  set geolocation(Geolocation? value) {
    if (_geolocation == value) return;
    _changing();
    _geolocation = value;
    _changed();
  }

  // Only automatic retries wait after exhausted processing failures. Reopening
  // the app or reconnecting resets the network budget, not this per-file clock.
  int _autoJobRetryAt;
  int get autoJobRetryAt => _autoJobRetryAt;
  static const _jobPause = 30 * 60;
  bool jobRetryPaused(int now) => _autoJobRetryAt > now && _autoJobRetryAt - now <= _jobPause;
  void deferAutomaticJobRetry(int now) {
    _changing();
    _autoJobRetryAt = now + _jobPause;
    _changed();
  }

  /// Number of sync retry attempts for this WAL.
  int _retryCount;
  int get retryCount => _retryCount;
  set retryCount(int value) {
    if (_retryCount == value) return;
    _changing();
    _retryCount = value;
    _changed();
  }

  /// Unix timestamp (seconds) of the last sync retry attempt.
  int _lastRetryAt;
  int get lastRetryAt => _lastRetryAt;
  set lastRetryAt(int value) {
    if (_lastRetryAt == value) return;
    _changing();
    _lastRetryAt = value;
    _changed();
  }

  // Retained locally so a resolved chunk can still be joined to its server receipt.
  String? _lastDiagnosticReceipt;
  String? get lastDiagnosticReceipt => _lastDiagnosticReceipt;

  /// Shared HTTP 202 job handle. Detaching a completed job preserves its evidence.
  String? _jobId;
  String? get jobId => _jobId;
  set jobId(String? value) {
    if (_jobId == value) return;
    _changing();
    _lastDiagnosticReceipt = value ?? _jobId ?? lastDiagnosticReceipt;
    if (_audioEvidence != WalAudioEvidence.serverAudio && (value != null || _status != WalStatus.synced)) {
      _custodyDigest = null;
    }
    _jobId = value;
    _changed();
  }

  /// Unix timestamp (seconds) when the audio was uploaded (202 received).
  int _uploadedAt;
  int get uploadedAt => _uploadedAt;
  set uploadedAt(int value) {
    if (_uploadedAt == value) return;
    _changing();
    _uploadedAt = value;
    _changed();
  }

  int _jobPendingConfirmedAt;
  int get jobPendingConfirmedAt => _jobPendingConfirmedAt;
  set jobPendingConfirmedAt(int value) {
    if (_jobPendingConfirmedAt == value) return;
    _changing();
    _jobPendingConfirmedAt = value;
    _changed();
  }

  /// Unix seconds of the `retry_after` an older server sent with an `allowance_held` job status;
  /// 0 when not held or when the server sent none. It is a hint, not a promise to process: a held
  /// job waits for minutes or a plan in any month.
  int _allowanceHeldUntil;
  int get allowanceHeldUntil => _allowanceHeldUntil;
  set allowanceHeldUntil(int value) {
    if (_allowanceHeldUntil == value) return;
    _changing();
    _allowanceHeldUntil = value;
    _changed();
  }

  /// The latest job status for this uploaded recording said `allowance_held`, with or without a
  /// `retry_after`. Only a poll that no longer reports the hold clears it.
  bool _allowanceHeld;
  bool get allowanceHeld => _allowanceHeld;
  set allowanceHeld(bool value) {
    if (_allowanceHeld == value) return;
    _changing();
    _allowanceHeld = value;
    _changed();
  }

  /// Whether the server holds this upload for the monthly allowance, as last polled. A hold
  /// persisted before the server stopped sending `retry_after` still counts until a poll clears it.
  bool get allowanceHeldByServer => _allowanceHeld || _allowanceHeldUntil > 0;

  /// The server answered `kept_on_device` for this recording (phone-first free tier, SCA-6157):
  /// it was over this month's cloud minutes, so the server kept nothing and the phone transcribes
  /// it on device ([onDeviceOnly] is set with it). Only the user's "Use this month's minutes" (or
  /// an upgrade) clears it and returns the recording to the cloud upload path.
  bool _keptForAllowance;
  bool get keptForAllowance => _keptForAllowance;
  set keptForAllowance(bool value) {
    if (_keptForAllowance == value) return;
    _changing();
    _keptForAllowance = value;
    _changed();
  }

  /// Original server sync `jobId` preserved when an `allowance_held` uploaded WAL is reclaimed
  /// for local on-device transcription. Kept until every sibling WAL sharing that server job has
  /// a confirmed local transcript, then cancelled via the durable owner-cancel tombstone so server
  /// bytes stay protected until confirmation and cannot double-process later.
  String? _reclaimedServerJobId;
  String? get reclaimedServerJobId => _reclaimedServerJobId;
  set reclaimedServerJobId(String? value) {
    if (_reclaimedServerJobId == value) return;
    _changing();
    _reclaimedServerJobId = value;
    _changed();
  }

  /// The server answered `processing` with reason `batch_unit_held` for this uploaded recording:
  /// every unit it has not finished is held there for good (it heard audio, no recognizer produced
  /// words). The phone keeps its copy and keeps asking, slowly; a later answer settles it or clears
  /// the mark. Display only: a held recording is not shown as waiting and is listed with the synced
  /// recordings ([syncDisplayState]). Custody, deletion and retries never read it. It belongs to an
  /// uploaded handle and is cleared with it.
  bool _serverHeld;
  bool get serverHeld => _serverHeld;
  set serverHeld(bool value) {
    if (_serverHeld == value) return;
    _changing();
    _serverHeld = value;
    _changed();
  }

  /// Unix timestamp (seconds) when the server confirmed this recording synced
  /// (job resolved to [WalStatus.synced], or the live-stream ack completed it).
  /// 0 = unknown: records synced before this field existed, and WALs whose
  /// status was migrated without a timestamp. The synced-copy auto-remove
  /// policy deliberately skips records with 0 — never delete on unknown age.
  int _syncedAt;
  int get syncedAt => _syncedAt;
  set syncedAt(int value) {
    if (_syncedAt == value) return;
    _changing();
    _syncedAt = value;
    _changed();
  }

  bool _speechDetectedNoText;
  bool get speechDetectedNoText => _speechDetectedNoText;

  /// A confirmed server verdict stays with these bytes across upload retries.
  void markSpeechDetectedNoText() {
    if (_speechDetectedNoText) return;
    _changing();
    _speechDetectedNoText = true;
    _changed();
  }

  // Digest of bytes actually sent for this job, or audited against committed frames.
  String? _custodyDigest;
  String? get custodyDigest => _custodyDigest;
  set custodyDigest(String? value) {
    if (_custodyDigest == value) return;
    _changing();
    _custodyDigest = value;
    _changed();
  }

  WalAudioEvidence? _audioEvidence;
  WalAudioEvidence? get audioEvidence => _audioEvidence;
  set audioEvidence(WalAudioEvidence? value) {
    if (_audioEvidence == value) return;
    _changing();
    _audioEvidence = value;
    _changed();
  }

  /// Legacy conversation rows without a completed upload may also be the last copy.
  /// They stay out of the upload queue and can still receive a later audio receipt.
  bool get releasedByTranscriptOnly =>
      _status == WalStatus.synced &&
      _syncedAt > 0 &&
      !playbackCopy &&
      !onDeviceOnly &&
      onDeviceConversation == null &&
      (_audioEvidence == WalAudioEvidence.transcriptOnly ||
          _audioEvidence == null && conversationId != null && uploadedAt == 0 && !_speechDetectedNoText);

  /// A failed job can leave uploadedAt set before text coverage later stamps syncedAt.
  bool get needsAudioProofForCleanup => _audioEvidence != WalAudioEvidence.serverAudio || _custodyDigest?.length != 64;

  bool _keptForTranscriptRecovery;
  bool get keptForTranscriptRecovery => _keptForTranscriptRecovery;
  set keptForTranscriptRecovery(bool value) {
    if (_keptForTranscriptRecovery == value) return;
    _changing();
    _keptForTranscriptRecovery = value;
    _changed();
  }

  /// Set only when [timerStart] is an app estimate (the device gave no
  /// trustworthy recording time): names the one contiguous device recording
  /// this audio belongs to. The upload filename carries it so the backend
  /// never merges it with audio outside that run by invented adjacency.
  String? _clockRun;
  String? get clockRun => _clockRun;
  set clockRun(String? value) {
    if (_clockRun == value) return;
    _changing();
    _clockRun = value;
    _changed();
  }

  /// The server's last answer to this recording's upload was `record_capture_pending`:
  /// its own record of the conversation holds the audio and it will not take the
  /// phone copy until it can prove nothing is missing. The recording is then shown
  /// as a backup copy being checked, never as waiting its turn. Any other answer, an
  /// acceptance or a status change clears it. Display only: custody, deletion and
  /// retention never read it.
  bool _recordWaitCopy;
  bool get recordWaitCopy => _recordWaitCopy;

  /// How many of those answers in a row carried the server's longest hint. An answer
  /// with a shorter hint (a fresh check that can still pass) starts the count again.
  int _recordWaitLongAnswers;
  int get recordWaitLongAnswers => _recordWaitLongAnswers;

  /// Unix seconds before which the automatic drain leaves this recording out
  /// ([walRecordWaitLongSeconds] after the answer that set it); 0 when unset.
  int _recordWaitUntil;
  int get recordWaitUntil => _recordWaitUntil;

  /// Records one `record_capture_pending` answer. The server asks for its longest
  /// wait only for bytes it has already compared, so from the fourth answer in a
  /// row that carries that hint the phone waits [walRecordWaitLongSeconds]
  /// before posting the same file again. A shorter hint ends that wait and starts the count again.
  void noteRecordWait({
    required int nowSeconds,
    required bool longestServerHint,
  }) {
    // The count only has to tell "past the third"; capping it keeps a recording refused for
    // weeks from rewriting its row on every answer.
    final longAnswers = !longestServerHint
        ? 0
        : (_recordWaitLongAnswers > walRecordWaitLongAfterAnswers
            ? _recordWaitLongAnswers
            : _recordWaitLongAnswers + 1);
    final until = longAnswers > walRecordWaitLongAfterAnswers ? nowSeconds + walRecordWaitLongSeconds : 0;
    if (_recordWaitCopy && longAnswers == _recordWaitLongAnswers && until == _recordWaitUntil) return;
    _changing();
    _recordWaitCopy = true;
    _recordWaitLongAnswers = longAnswers;
    _recordWaitUntil = until;
    _changed();
  }

  void clearRecordWait() {
    if (!_recordWaitCopy && _recordWaitLongAnswers == 0 && _recordWaitUntil == 0) return;
    _changing();
    _recordWaitCopy = false;
    _recordWaitLongAnswers = 0;
    _recordWaitUntil = 0;
    _changed();
  }

  /// Whether the long record wait still holds. A deadline further away than the
  /// wait itself comes from a clock that moved back and is ignored.
  bool recordWaitHolds(int nowSeconds) =>
      _recordWaitUntil > nowSeconds && _recordWaitUntil - nowSeconds <= walRecordWaitLongSeconds;

  /// Why the server refused the last upload attempt, as a bounded
  /// [WalUploadRejection] token; null when the row was never refused.
  String? _uploadRejectionReason;
  @override
  String? get uploadRejectionReason => _uploadRejectionReason;
  set uploadRejectionReason(String? value) {
    if (_uploadRejectionReason == value) return;
    _changing();
    _uploadRejectionReason = value;
    _changed();
  }

  int _uploadRejectionStatusCode;
  @override
  int get uploadRejectionStatusCode => _uploadRejectionStatusCode;
  set uploadRejectionStatusCode(int value) {
    if (_uploadRejectionStatusCode == value) return;
    _changing();
    _uploadRejectionStatusCode = value;
    _changed();
  }

  int _uploadRejectedAt;
  int get uploadRejectedAt => _uploadRejectedAt;
  set uploadRejectedAt(int value) {
    if (_uploadRejectedAt == value) return;
    _changing();
    _uploadRejectedAt = value;
    _changed();
  }

  int _uploadRefusalLastAttemptAt;
  int get uploadRefusalLastAttemptAt => _uploadRefusalLastAttemptAt;
  set uploadRefusalLastAttemptAt(int value) {
    if (_uploadRefusalLastAttemptAt == value) return;
    _changing();
    _uploadRefusalLastAttemptAt = value;
    _changed();
  }

  /// Shared clock-class turn budget, checkpointed on waiting unknown-clock
  /// rows before valid uploads so process restarts cannot erase their turn.
  int _clockRecoveryValidBatches;
  int get clockRecoveryValidBatches => _clockRecoveryValidBatches;
  set clockRecoveryValidBatches(int value) {
    if (_clockRecoveryValidBatches == value) return;
    _changing();
    _clockRecoveryValidBatches = value;
    _changed();
  }

  /// Recovery is independent of the transient network retry budget. Capture
  /// clocks can become admissible in a later server rollout: retry daily for
  /// the first week, then weekly indefinitely, without changing either clock.
  /// Other refusals keep the seven-day window; byte-determined refusals never resend.
  bool refusalRetryDue(int nowSeconds) {
    if (status != WalStatus.uploadRejected ||
        uploadRejectionReason == WalUploadRejection.tooLarge ||
        uploadRejectionReason == WalUploadRejection.tooManyParts ||
        uploadRejectionReason == WalUploadRejection.audioDecodeFailed) {
      return false;
    }
    final pastFirstWeek = uploadRejectedAt > 0 && nowSeconds >= uploadRejectedAt + 7 * 86400;
    final recoverClock =
        !invalidCaptureTimeRecoveryOff && uploadRejectionReason == WalUploadRejection.invalidCaptureTime;
    if (pastFirstWeek && !recoverClock) return false;
    final intervalSeconds = pastFirstWeek ? 7 * 86400 : 86400;
    return uploadRefusalLastAttemptAt == 0 || nowSeconds >= uploadRefusalLastAttemptAt + intervalSeconds;
  }

  bool refusalReported(int nowSeconds) =>
      status == WalStatus.uploadRejected && uploadRejectedAt > 0 && nowSeconds >= uploadRejectedAt + 7 * 86400;

  /// Display-only expiry: an old uploaded handle needs a recent server wait, 15 min for an allowance hold
  /// (the server re-asks every 5). Never retires the WAL or authorizes deleting any audio.
  int? get pendingWorkExpiresAt => status == WalStatus.uploaded && !catchUpStaleHandleOff
      ? max(
          uploadedAt + 86401,
          jobPendingConfirmedAt + (allowanceHeldByServer ? 901 : 301),
        )
      : null;

  bool countsAsPendingWork({int? nowSeconds}) {
    if (status == WalStatus.uploaded) {
      final expires = pendingWorkExpiresAt;
      return expires == null || (nowSeconds ?? DateTime.now().millisecondsSinceEpoch ~/ 1000) < expires;
    }
    return movingToCloud;
  }

  // Cache the regular identity used when scanning large histories. The device
  // and timerStart setters invalidate it.
  String? _id;

  String get id {
    // A playback copy can start in the same second as a custody file of the same device.
    if (playbackCopy) return _id ??= 'playback_${_device}_$_timerStart';
    final file = filePath;
    if (!recoveredOrphan || file == null || file.isEmpty) return _id ??= '${_device}_$_timerStart';
    if (_orphanIdentityPath != file) {
      _orphanIdentityPath = file;
      _orphanIdentity = 'orphan_${sha256.convert(utf8.encode(file))}';
    }
    return _orphanIdentity!;
  }

  /// Single source of truth for how this recording's sync state is shown to the
  /// user. The sync page renders an explicit label + icon for every value so a
  /// not-yet-synced recording is never visually identical to a failed one.
  WalSyncDisplayState get syncDisplayState {
    // Corruption and a server lookback rejection are terminal. Neither must be
    // visually downgraded to an active upload if a transient flag was left
    // behind by an interrupted attempt.
    if (status == WalStatus.corrupted) return WalSyncDisplayState.corrupted;
    if (status == WalStatus.outsideRecoveryWindow) return WalSyncDisplayState.outsideRecoveryWindow;
    if (status == WalStatus.unsupportedAudio) return WalSyncDisplayState.unsupportedAudio;
    if (status == WalStatus.uploadRejected) return WalSyncDisplayState.uploadRejected;
    if (isSyncing) return WalSyncDisplayState.syncing;
    switch (status) {
      case WalStatus.uploaded:
        // Server-held: nothing more is coming, so it is shown as a synced recording, not a pending one.
        return _serverHeld ? WalSyncDisplayState.synced : WalSyncDisplayState.uploaded;
      case WalStatus.synced:
        return WalSyncDisplayState.synced;
      case WalStatus.corrupted:
        return WalSyncDisplayState.corrupted;
      case WalStatus.outsideRecoveryWindow:
        return WalSyncDisplayState.outsideRecoveryWindow;
      case WalStatus.unsupportedAudio:
        return WalSyncDisplayState.unsupportedAudio;
      case WalStatus.uploadRejected:
        return WalSyncDisplayState.uploadRejected;
      case WalStatus.miss:
        if (retryCount >= walMaxAutoRetries) return WalSyncDisplayState.failed;
        if (retryCount > 0) return WalSyncDisplayState.retrying;
        return WalSyncDisplayState.waiting;
      case WalStatus.inProgress:
        return WalSyncDisplayState.waiting;
    }
  }

  /// Marks this recording as terminally unavailable and clears any transient
  /// upload presentation left by an interrupted attempt.
  void markCorrupted() {
    status = WalStatus.corrupted;
    isSyncing = false;
    syncStartedAt = null;
    syncEtaSeconds = null;
    syncSpeedKBps = null;
  }

  /// Marks this recording as permanently refused by the server for being older
  /// than the automatic-recovery window. The local file is deliberately kept —
  /// only the sync attempt is terminal.
  void markOutsideRecoveryWindow() {
    status = WalStatus.outsideRecoveryWindow;
    isSyncing = false;
    syncStartedAt = null;
    syncEtaSeconds = null;
    syncSpeedKBps = null;
  }

  /// Marks this recording as permanently unreadable by the server's transcription
  /// job. Like [markOutsideRecoveryWindow] the local file is kept and only the
  /// sync attempt is terminal; the job id is dropped because it has been resolved.
  void markUnsupportedAudio() {
    status = WalStatus.unsupportedAudio;
    jobId = null;
    isSyncing = false;
    syncStartedAt = null;
    syncEtaSeconds = null;
    syncSpeedKBps = null;
  }

  /// Retains refused bytes and the closed reason with a durable daily retry
  /// clock. Connectivity changes and manual gestures cannot reset this clock.
  void markUploadRejected({
    String? reasonCode,
    int statusCode = 400,
    int? nowSeconds,
  }) {
    status = WalStatus.uploadRejected;
    uploadRejectionReason = WalUploadRejection.bounded(reasonCode);
    uploadRejectionStatusCode = statusCode;
    final now = nowSeconds ?? DateTime.now().millisecondsSinceEpoch ~/ 1000;
    if (uploadRejectedAt == 0) uploadRejectedAt = now;
    uploadRefusalLastAttemptAt = now;
    jobId = null;
    isSyncing = false;
    syncStartedAt = null;
    syncEtaSeconds = null;
    syncSpeedKBps = null;
  }

  /// Fresh budget for transient failures. Refusals use their separate clock.
  void prepareManualRetry() {
    if (_autoJobRetryAt != 0) {
      _changing();
      _autoJobRetryAt = 0;
      _changed();
    }
    retryCount = 0;
    lastRetryAt = 0;
  }

  Wal({
    required int timerStart,
    required BleAudioCodec codec,
    required int seconds,
    int sampleRate = 16000,
    int channel = 1,
    WalStatus status = WalStatus.inProgress,
    WalStorage storage = WalStorage.mem,
    bool onDeviceOnly = false,
    bool holdForUser = false,
    this.recoveredOrphan = false,
    this.playbackCopy = false,
    DeviceType? deviceType,
    Map<String, dynamic>? onDeviceConversation,
    Map<String, dynamic>? onDevicePreparedUpload,
    String? onDeviceUploadFailure,
    bool? capturedOnDeviceOnly,
    String? filePath,
    String device = "phone",
    String? deviceModel,
    int storageOffset = 0,
    int storageTotalBytes = 0,
    int fileNum = 1,
    List<List<int>>? data,
    int totalFrames = 0,
    int syncedFrameOffset = 0,
    WalStorage? originalStorage,
    String? conversationId,
    String? recordingSessionId,
    this.parkedWithoutSession = false,
    String? ownerUid,
    String? captureRoot,
    int? sourceFrameStart,
    int? sourceClockEpoch,
    int? liveRingId,
    int? liveOrdinalStart,
    int? liveOrdinalEnd,
    String? batchLiveSession,
    String? liveDeviceId,
    WalRingPosition? ringPosition,
    int? micSampleStart,
    this.micEpoch,
    int? downloadRingId,
    int? downloadSeqStart,
    int? downloadSeqEnd,
    int? downloadFileBytes,
    String? fileSha256,
    int? sealedAtMs,
    ({int sealedAtMs, String state})? mobileBatchHold,
    String? liveFileWriteId,
    Geolocation? geolocation,
    int retryCount = 0,
    int lastRetryAt = 0,
    int autoJobRetryAt = 0,
    String? lastDiagnosticReceipt,
    String? jobId,
    int uploadedAt = 0,
    int jobPendingConfirmedAt = 0,
    int allowanceHeldUntil = 0,
    bool allowanceHeld = false,
    bool keptForAllowance = false,
    String? reclaimedServerJobId,
    bool serverHeld = false,
    int syncedAt = 0,
    bool speechDetectedNoText = false,
    WalAudioEvidence? audioEvidence,
    String? custodyDigest,
    bool keptForTranscriptRecovery = false,
    String? clockRun,
    bool recordWaitCopy = false,
    int recordWaitLongAnswers = 0,
    int recordWaitUntil = 0,
    String? uploadRejectionReason,
    int uploadRejectionStatusCode = 400,
    int uploadRejectedAt = 0,
    int uploadRefusalLastAttemptAt = 0,
    int clockRecoveryValidBatches = 0,
  })  : _timerStart = timerStart,
        _codec = codec,
        _seconds = seconds,
        _sampleRate = sampleRate,
        _channel = channel,
        _status = status,
        _storage = storage,
        _onDeviceOnly = onDeviceOnly,
        _holdForUser = holdForUser,
        _deviceType = deviceType,
        _onDeviceConversation = onDeviceConversation,
        _onDevicePreparedUpload = onDevicePreparedUpload,
        _onDeviceUploadFailure = onDeviceUploadFailure,
        _capturedOnDeviceOnly = capturedOnDeviceOnly,
        _filePath = filePath,
        _device = device,
        _deviceModel = deviceModel,
        _storageOffset = storageOffset,
        _storageTotalBytes = storageTotalBytes,
        _fileNum = fileNum,
        _totalFrames = totalFrames,
        _syncedFrameOffset = syncedFrameOffset,
        _originalStorage = originalStorage,
        _conversationId = conversationId,
        _recordingSessionId = recordingSessionId,
        _ownerUid = ownerUid,
        _captureRoot = captureRoot,
        _sourceFrameStart = sourceFrameStart,
        _sourceClockEpoch = sourceClockEpoch,
        _liveRingId = liveRingId,
        _liveOrdinalStart = liveOrdinalStart,
        _liveOrdinalEnd = liveOrdinalEnd,
        _batchLiveSession = batchLiveSession,
        _liveDeviceId = liveDeviceId,
        _ringPosition = ringPosition,
        _micSampleStart = micSampleStart,
        _downloadRingId = downloadRingId,
        _downloadSeqStart = downloadSeqStart,
        _downloadSeqEnd = downloadSeqEnd,
        _downloadFileBytes = downloadFileBytes,
        _fileSha256 = fileSha256,
        _sealedAtMs = sealedAtMs,
        _mobileBatchHold = mobileBatchHold,
        _liveFileWriteId = liveFileWriteId,
        _geolocation = geolocation,
        _retryCount = retryCount,
        _lastRetryAt = lastRetryAt,
        _autoJobRetryAt = autoJobRetryAt,
        _lastDiagnosticReceipt = lastDiagnosticReceipt,
        _jobId = jobId,
        _uploadedAt = uploadedAt,
        _jobPendingConfirmedAt = jobPendingConfirmedAt,
        _allowanceHeldUntil = allowanceHeldUntil,
        _allowanceHeld = allowanceHeld,
        _keptForAllowance = keptForAllowance,
        _reclaimedServerJobId = reclaimedServerJobId,
        _serverHeld = serverHeld && status == WalStatus.uploaded,
        _syncedAt = syncedAt,
        _speechDetectedNoText = speechDetectedNoText,
        _audioEvidence = audioEvidence,
        _custodyDigest = custodyDigest,
        _keptForTranscriptRecovery = keptForTranscriptRecovery,
        _clockRun = clockRun,
        _recordWaitCopy = status == WalStatus.miss && recordWaitCopy,
        _recordWaitLongAnswers =
            status == WalStatus.miss && recordWaitCopy && recordWaitLongAnswers > 0 ? recordWaitLongAnswers : 0,
        _recordWaitUntil = status == WalStatus.miss && recordWaitCopy && recordWaitUntil > 0 ? recordWaitUntil : 0,
        _uploadRejectionReason = uploadRejectionReason,
        _uploadRejectionStatusCode = uploadRejectionStatusCode,
        _uploadRejectedAt = uploadRejectedAt,
        _uploadRefusalLastAttemptAt = uploadRefusalLastAttemptAt,
        _clockRecoveryValidBatches = clockRecoveryValidBatches,
        data = data ?? [] {
    frameSize = codec.getFrameSize();
  }

  factory Wal.fromJson(Map<String, dynamic> json) {
    final wal = Wal(
      timerStart: json['timer_start'],
      codec: mapNameToCodec(json['codec']),
      channel: json['channel'] ?? 1,
      sampleRate: json['sample_rate'] ?? 16000,
      status: WalStatus.values.asNameMap()[json['status']] ?? WalStatus.inProgress,
      storage: WalStorage.values.asNameMap()[json['storage']] ?? WalStorage.mem,
      onDeviceOnly: json['on_device_only'] == true,
      holdForUser: json['hold_for_user'] == true,
      recoveredOrphan: json['recovered_orphan'] == true,
      playbackCopy: json['playback_copy'] == true,
      deviceType: DeviceType.values.asNameMap()[json['device_type']],
      onDeviceConversation:
          json['on_device_conversation'] is Map ? Map<String, dynamic>.from(json['on_device_conversation']) : null,
      onDeviceUploadFailure: json['on_device_upload_failure'] as String?,
      onDevicePreparedUpload: json['on_device_prepared_upload'] is Map
          ? Map<String, dynamic>.from(
              json['on_device_prepared_upload'] as Map,
            )
          : null,
      capturedOnDeviceOnly: json['captured_on_device_only'] as bool?,
      filePath: json['file_path'],
      seconds: json['seconds'] ?? chunkSizeInSeconds,
      device: json['device'] ?? "phone",
      deviceModel: json['device_model'],
      storageOffset: json['storage_offset'] ?? 0,
      storageTotalBytes: json['storage_total_bytes'] ?? 0,
      fileNum: json['file_num'] ?? 1,
      totalFrames: json['total_frames'] ?? 0,
      syncedFrameOffset: json['synced_frame_offset'] ?? 0,
      originalStorage:
          json['original_storage'] != null ? WalStorage.values.asNameMap()[json['original_storage']] : null,
      conversationId: json['conversation_id'],
      recordingSessionId: json['source_recording_session_id'] ?? json['recording_session_id'],
      parkedWithoutSession: json['parked_without_session'] == true,
      ownerUid: json['owner_uid'],
      captureRoot: json['capture_root'],
      sourceFrameStart: json['source_frame_start'],
      sourceClockEpoch: json['source_clock_epoch'],
      liveRingId: json['live_ring_id'],
      liveOrdinalStart: json['live_ordinal_start'],
      liveOrdinalEnd: json['live_ordinal_end'],
      batchLiveSession: json['batch_live_session'],
      liveDeviceId: json['live_device_id'],
      ringPosition: WalRingPosition.parse(json['ring_position']),
      micEpoch: json['mic_epoch'] is String ? json['mic_epoch'] : null,
      micSampleStart: json['mic_sample_start'] is int ? json['mic_sample_start'] : null,
      downloadRingId: json['download_ring_id'],
      downloadSeqStart: json['download_seq_start'],
      downloadSeqEnd: json['download_seq_end'],
      downloadFileBytes: json['download_file_bytes'],
      fileSha256: json['file_sha256'],
      sealedAtMs: switch (json['sealed_at_ms']) {
        final int stamp when stamp > 0 => stamp,
        _ => null,
      },
      mobileBatchHold: switch ((
        json['mobile_batch_hold_sealed_at_ms'],
        json['mobile_batch_hold_state'],
      )) {
        (final int sealedAtMs, final String state) => (
            sealedAtMs: sealedAtMs,
            state: state,
          ),
        _ => null,
      },
      liveFileWriteId: json['live_file_write_id'],
      geolocation: json['geolocation'] is Map<String, dynamic>
          ? Geolocation.fromJson(json['geolocation'] as Map<String, dynamic>)
          : null,
      retryCount: json['retry_count'] ?? 0,
      lastRetryAt: json['last_retry_at'] ?? 0,
      autoJobRetryAt: json['auto_job_retry_at'] ?? 0,
      lastDiagnosticReceipt: json['last_diagnostic_receipt'] as String?,
      jobId: json['job_id'] ?? json['syncJobId'],
      uploadedAt: json['uploaded_at'] ?? 0,
      jobPendingConfirmedAt: json['job_pending_confirmed_at'] ?? 0,
      allowanceHeldUntil: json['allowance_held_until'] is int ? json['allowance_held_until'] as int : 0,
      allowanceHeld: json['allowance_held'] == true,
      keptForAllowance: json['kept_for_allowance'] == true,
      reclaimedServerJobId: json['reclaimed_server_job_id'] as String?,
      serverHeld: json['server_held'] == true,
      syncedAt: json['synced_at'] ?? 0,
      speechDetectedNoText: json['speech_detected_no_text'] == true,
      audioEvidence: WalAudioEvidence.parse(json['audio_evidence']),
      custodyDigest: json['custody_sha256'] is String ? json['custody_sha256'] as String : null,
      keptForTranscriptRecovery: json['kept_for_transcript_recovery'] == true,
      clockRun: json['clock_run'] as String?,
      recordWaitCopy: json['record_wait_copy'] == true,
      recordWaitLongAnswers: json['record_wait_long_answers'] is int ? json['record_wait_long_answers'] as int : 0,
      recordWaitUntil: json['record_wait_until'] is int ? json['record_wait_until'] as int : 0,
      uploadRejectionReason: json['upload_rejection_reason'] == null
          ? null
          : WalUploadRejection.bounded(
              json['upload_rejection_reason'] as String?,
            ),
      uploadRejectionStatusCode: json['upload_rejection_status_code'] ?? 400,
      uploadRejectedAt: json['upload_rejected_at'] ?? 0,
      uploadRefusalLastAttemptAt: json['upload_refusal_last_attempt_at'] ?? 0,
      clockRecoveryValidBatches: json['clock_recovery_valid_batches'] ?? 0,
    )
      .._onDeviceTranscript =
          json['on_device_transcript'] is Map ? Map<String, dynamic>.from(json['on_device_transcript'] as Map) : null
      .._audioReclaimed = json['audio_reclaimed'] == true && json['file_path'] == null
      ..frameSize = json['frame_size'] ?? mapNameToCodec(json['codec']).getFrameSize()
      ..repairLoadedCustody();
    if (json['source_recording_session_id'] != null) {
      wal._splitSession = json['recording_session_id'];
      if (wal._splitSession?.isNotEmpty != true ||
          wal.conversationId?.isNotEmpty != true ||
          wal.recordingSessionId?.isNotEmpty != true) {
        throw const FormatException('Incomplete Listen pair');
      }
    }
    // Previous builds kept only a bounded, best-effort set of upload hints.
    // A missing hint cannot prove this row was never submitted.
    wal._uploadStarted = true;
    return wal;
  }

  Map<String, dynamic> toJson() {
    return {
      'timer_start': timerStart,
      'codec': codec.toString(),
      'channel': channel,
      'sample_rate': sampleRate,
      'status': status.name,
      'storage': storage.name,
      'on_device_only': _onDeviceOnly,
      'hold_for_user': holdForUser,
      if (recoveredOrphan) 'recovered_orphan': true,
      if (playbackCopy) 'playback_copy': true,
      if (deviceType != null) 'device_type': deviceType!.name,
      'on_device_conversation': onDeviceConversation,
      if (onDevicePreparedUpload != null) 'on_device_prepared_upload': onDevicePreparedUpload,
      if (onDeviceTranscript != null) 'on_device_transcript': onDeviceTranscript,
      if (onDeviceUploadFailure != null) 'on_device_upload_failure': onDeviceUploadFailure,
      if (capturedOnDeviceOnly != null) 'captured_on_device_only': capturedOnDeviceOnly,
      'file_path': filePath,
      if (audioReclaimed) 'audio_reclaimed': true,
      'seconds': seconds,
      'device': device,
      'device_model': deviceModel,
      'storage_offset': storageOffset,
      'storage_total_bytes': storageTotalBytes,
      'file_num': fileNum,
      'total_frames': totalFrames,
      'frame_size': frameSize,
      'synced_frame_offset': syncedFrameOffset,
      'original_storage': originalStorage?.name,
      'conversation_id': conversationId,
      'recording_session_id': uploadSessionId,
      if (_splitSession != null) 'source_recording_session_id': recordingSessionId,
      if (parkedWithoutSession) 'parked_without_session': true,
      'owner_uid': ownerUid,
      if (captureRoot != null) 'capture_root': captureRoot,
      if (sourceFrameStart != null) 'source_frame_start': sourceFrameStart,
      if (sourceClockEpoch != null) 'source_clock_epoch': sourceClockEpoch,
      if (liveRingId != null) 'live_ring_id': liveRingId,
      if (liveOrdinalStart != null) 'live_ordinal_start': liveOrdinalStart,
      if (liveOrdinalEnd != null) 'live_ordinal_end': liveOrdinalEnd,
      if (batchLiveSession != null) 'batch_live_session': batchLiveSession,
      if (liveDeviceId != null) 'live_device_id': liveDeviceId,
      if (ringPosition != null) 'ring_position': ringPosition!.toJson(),
      if (micSampleStart != null) ...{
        'mic_sample_start': micSampleStart,
        'mic_epoch': micEpoch,
      },
      if (downloadRingId != null) 'download_ring_id': downloadRingId,
      if (downloadSeqStart != null) 'download_seq_start': downloadSeqStart,
      if (downloadSeqEnd != null) 'download_seq_end': downloadSeqEnd,
      if (downloadFileBytes != null) 'download_file_bytes': downloadFileBytes,
      if (fileSha256 != null) 'file_sha256': fileSha256,
      if (sealedAtMs != null) 'sealed_at_ms': sealedAtMs,
      if (mobileBatchHold case final hold?) ...{
        'mobile_batch_hold_sealed_at_ms': hold.sealedAtMs,
        'mobile_batch_hold_state': hold.state,
      },
      if (liveFileWriteId != null) 'live_file_write_id': liveFileWriteId,
      'geolocation': geolocation?.toJson(),
      'retry_count': retryCount,
      'last_retry_at': lastRetryAt,
      if (autoJobRetryAt > 0) 'auto_job_retry_at': autoJobRetryAt,
      if (lastDiagnosticReceipt != null) 'last_diagnostic_receipt': lastDiagnosticReceipt,
      'job_id': jobId,
      'uploaded_at': uploadedAt,
      'job_pending_confirmed_at': jobPendingConfirmedAt,
      if (allowanceHeldUntil > 0) 'allowance_held_until': allowanceHeldUntil,
      if (allowanceHeld) 'allowance_held': true,
      if (keptForAllowance) 'kept_for_allowance': true,
      if (reclaimedServerJobId != null) 'reclaimed_server_job_id': reclaimedServerJobId,
      if (serverHeld) 'server_held': true,
      'synced_at': syncedAt,
      if (speechDetectedNoText) 'speech_detected_no_text': true,
      if (audioEvidence != null) 'audio_evidence': audioEvidence!.wireName,
      if (custodyDigest != null) 'custody_sha256': custodyDigest,
      if (keptForTranscriptRecovery) 'kept_for_transcript_recovery': true,
      if (clockRun != null) 'clock_run': clockRun,
      if (recordWaitCopy) 'record_wait_copy': true,
      if (recordWaitLongAnswers > 0) 'record_wait_long_answers': recordWaitLongAnswers,
      if (recordWaitUntil > 0) 'record_wait_until': recordWaitUntil,
      if (uploadRejectionReason != null) 'upload_rejection_reason': uploadRejectionReason,
      'upload_rejection_status_code': uploadRejectionStatusCode,
      'upload_rejected_at': uploadRejectedAt,
      'upload_refusal_last_attempt_at': uploadRefusalLastAttemptAt,
      if (clockRecoveryValidBatches > 0) 'clock_recovery_valid_batches': clockRecoveryValidBatches,
    };
  }

  static List<Wal> fromJsonList(List<dynamic> jsonList) => jsonList.map((e) => Wal.fromJson(e)).toList();

  /// Cheap change signal over exactly the fields [toJson] persists, so a save
  /// whose snapshot did not change can skip re-encoding the whole index. Every
  /// scalar and enum field mixes its value; string fields mix their content
  /// hash; the four replaced-never-mutated object fields
  /// ([onDeviceConversation], [onDevicePreparedUpload], [onDeviceTranscript], [geolocation]) mix
  /// instance identity. Runtime-only fields (isSyncing, transfer progress) are
  /// deliberately absent, like [toJson] itself. A new persisted field must be
  /// added here together with toJson, or its changes could be skipped.
  int get persistentFingerprint {
    var h = timerStart;
    h = _mixFingerprint(h, codec.index);
    h = _mixFingerprint(h, channel);
    h = _mixFingerprint(h, sampleRate);
    h = _mixFingerprint(h, status.index);
    h = _mixFingerprint(h, storage.index);
    h = _mixFingerprint(h, _onDeviceOnly ? 1 : 0);
    h = _mixFingerprint(h, holdForUser ? 1 : 0);
    h = _mixFingerprint(h, recoveredOrphan ? 1 : 0);
    h = _mixFingerprint(h, playbackCopy ? 1 : 0);
    h = _mixFingerprint(h, deviceType?.index ?? -1);
    h = _mixFingerprint(h, identityHashCode(onDeviceConversation));
    h = _mixFingerprint(h, identityHashCode(onDevicePreparedUpload));
    h = _mixFingerprint(h, identityHashCode(onDeviceTranscript));
    h = _mixFingerprint(h, onDeviceUploadFailure?.hashCode ?? 0);
    h = _mixFingerprint(
      h,
      capturedOnDeviceOnly == null ? -1 : (capturedOnDeviceOnly! ? 1 : 0),
    );
    h = _mixFingerprint(h, filePath?.hashCode ?? 0);
    if (audioReclaimed) h = _mixFingerprint(h, 1);
    h = _mixFingerprint(h, seconds);
    h = _mixFingerprint(h, device.hashCode);
    h = _mixFingerprint(h, deviceModel?.hashCode ?? 0);
    h = _mixFingerprint(h, storageOffset);
    h = _mixFingerprint(h, storageTotalBytes);
    h = _mixFingerprint(h, fileNum);
    h = _mixFingerprint(h, totalFrames);
    h = _mixFingerprint(h, frameSize);
    h = _mixFingerprint(h, syncedFrameOffset);
    h = _mixFingerprint(h, originalStorage?.index ?? -1);
    h = _mixFingerprint(h, conversationId?.hashCode ?? 0);
    h = _mixFingerprint(h, recordingSessionId?.hashCode ?? 0);
    if (_splitSession != null) h = _mixFingerprint(h, _splitSession.hashCode);
    if (parkedWithoutSession) h = _mixFingerprint(h, 1);
    h = _mixFingerprint(h, ownerUid?.hashCode ?? 0);
    h = _mixFingerprint(h, captureRoot?.hashCode ?? 0);
    h = _mixFingerprint(h, sourceFrameStart ?? -1);
    h = _mixFingerprint(h, sourceClockEpoch ?? -1);
    h = _mixFingerprint(h, liveRingId ?? -1);
    h = _mixFingerprint(h, liveOrdinalStart ?? -1);
    h = _mixFingerprint(h, liveOrdinalEnd ?? -1);
    h = _mixFingerprint(h, batchLiveSession?.hashCode ?? 0);
    h = _mixFingerprint(h, liveDeviceId?.hashCode ?? 0);
    if (ringPosition != null) h = _mixFingerprint(h, identityHashCode(ringPosition));
    if (micSampleStart != null) h = _mixFingerprint(h, Object.hash(micSampleStart, micEpoch));
    h = _mixFingerprint(h, downloadRingId ?? 0);
    h = _mixFingerprint(h, downloadSeqStart ?? -1);
    h = _mixFingerprint(h, downloadSeqEnd ?? -1);
    h = _mixFingerprint(h, downloadFileBytes ?? -1);
    h = _mixFingerprint(h, fileSha256?.hashCode ?? 0);
    h = _mixFingerprint(h, sealedAtMs ?? -1);
    if (mobileBatchHold case final hold?) h = _mixFingerprint(h, hold.hashCode);
    h = _mixFingerprint(h, liveFileWriteId?.hashCode ?? 0);
    h = _mixFingerprint(h, identityHashCode(geolocation));
    h = _mixFingerprint(h, retryCount);
    h = _mixFingerprint(h, lastRetryAt);
    h = _mixFingerprint(h, autoJobRetryAt);
    h = _mixFingerprint(h, lastDiagnosticReceipt?.hashCode ?? 0);
    h = _mixFingerprint(h, jobId?.hashCode ?? 0);
    h = _mixFingerprint(h, uploadedAt);
    h = _mixFingerprint(h, jobPendingConfirmedAt);
    h = _mixFingerprint(h, syncedAt);
    if (speechDetectedNoText) h = _mixFingerprint(h, 1);
    h = _mixFingerprint(h, allowanceHeldUntil);
    h = _mixFingerprint(h, allowanceHeld ? 1 : 0);
    h = _mixFingerprint(h, keptForAllowance ? 1 : 0);
    h = _mixFingerprint(h, reclaimedServerJobId?.hashCode ?? 0);
    h = _mixFingerprint(h, serverHeld ? 1 : 0);
    if (audioEvidence != null) h = _mixFingerprint(h, audioEvidence!.index + 1);
    if (custodyDigest != null) h = _mixFingerprint(h, custodyDigest.hashCode);
    h = _mixFingerprint(h, keptForTranscriptRecovery ? 1 : 0);
    h = _mixFingerprint(h, clockRun?.hashCode ?? 0);
    h = _mixFingerprint(h, recordWaitCopy ? 1 : 0);
    h = _mixFingerprint(h, recordWaitLongAnswers);
    h = _mixFingerprint(h, recordWaitUntil);
    h = _mixFingerprint(h, uploadRejectionReason?.hashCode ?? 0);
    h = _mixFingerprint(h, uploadRejectionStatusCode);
    h = _mixFingerprint(h, uploadRejectedAt);
    h = _mixFingerprint(h, uploadRefusalLastAttemptAt);
    h = _mixFingerprint(h, clockRecoveryValidBatches);
    return h;
  }

  /// Order-sensitive fingerprint of a persisted index snapshot, so a caller
  /// that rewrites the index can tell an unchanged snapshot from a changed one
  /// without re-encoding it.
  static int persistedIndexFingerprint(List<Wal> wals) {
    var h = wals.length;
    for (final wal in wals) {
      h = _mixFingerprint(h, wal.persistentFingerprint);
    }
    return h;
  }

  static int _mixFingerprint(int h, int v) => (h * 31 + v) & 0x3FFFFFFF;

  getFileName() {
    return getFileNameByTimeStarts(timerStart, clockRun: clockRun);
  }

  /// `_clke<run>` sits directly before the timestamp: older backends read only
  /// `_fs<n>` and the trailing part, so they ignore it.
  getFileNameByTimeStarts(int timestarts, {String? clockRun}) {
    final clock = clockRun == null ? '' : '_clke$clockRun';
    return "audio_${device.replaceAll(RegExp(r'[^a-zA-Z0-9]'), "").toLowerCase()}_${codec}_${sampleRate}_${channel}_fs$frameSize${clock}_$timestarts.bin";
  }

  /// A fresh run name for audio whose recording time the app had to estimate.
  static String newClockRun() {
    final random = Random.secure();
    return List.generate(
      12,
      (_) => '0123456789abcdefghijklmnopqrstuvwxyz'[random.nextInt(36)],
    ).join();
  }

  static Future<String?> getFilePath(String? pathOrName) async {
    if (pathOrName == null || pathOrName.isEmpty) {
      return null;
    }

    if (pathOrName.startsWith('$walPlaybackCopyDirectory/')) {
      // Playback copies live in the app cache, which the OS may clear under storage pressure.
      final cache = await getApplicationCacheDirectory();
      return '${cache.path}/$walPlaybackCopyDirectory/${pathOrName.split('/').last}';
    }
    final directory = await getApplicationDocumentsDirectory();
    if (pathOrName.contains('/')) {
      final filename = pathOrName.split('/').last;
      return '${directory.path}/$filename';
    }
    return '${directory.path}/$pathOrName';
  }
}

/// Refusals are operator feedback: no per-recording gesture can repair them.
class WalRefusalSummary {
  const WalRefusalSummary({
    required this.count,
    required this.seconds,
    required this.reportedCount,
  });
  final int count;
  final int seconds;
  final int reportedCount;
  bool get userActionCanHelp => false;

  factory WalRefusalSummary.from(Iterable<Wal> wals, {int? nowSeconds}) {
    final now = nowSeconds ?? DateTime.now().millisecondsSinceEpoch ~/ 1000;
    var count = 0, seconds = 0, reported = 0;
    for (final wal in wals) {
      if (wal.status != WalStatus.uploadRejected) continue;
      count++;
      seconds += max(0, wal.seconds);
      if (wal.refusalReported(now)) reported++;
    }
    return WalRefusalSummary(
      count: count,
      seconds: seconds,
      reportedCount: reported,
    );
  }
}
