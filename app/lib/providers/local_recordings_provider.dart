import 'dart:io';
import 'dart:async';
import 'package:flutter/foundation.dart';
import 'package:share_plus/share_plus.dart' show ShareResultStatus;
import 'package:omi/backend/preferences.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/services/wals/orphan_audio_export.dart';
import 'package:omi/utils/audio_player_utils.dart';
import 'package:omi/utils/conversation_sync_utils.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/waveform_utils.dart';

enum LocalUploadOutcome { started, fairUseLimited, backendBusy, planRefused, failed, busy }

/// Home's view of explicit Transcribe Later custody. No queue, scanner or uploader.
class LocalRecordingsProvider extends ChangeNotifier {
  LocalRecordingsProvider(
      {LocalWalSyncImpl? ledger,
      bool initialize = true,
      Future<void> Function(SyncLocalFilesResponse)? surfaceConversations,
      Future<List<OrphanAudioExportFile>> Function()? ownerUnknownAudio})
      : _ledgerOverride = ledger,
        _surfaceOverride = surfaceConversations,
        _ownerUnknownOverride = ownerUnknownAudio {
    _audio.addListener(_onAudioChanged);
    if (initialize) {
      _subscribed = true;
      _ledger.heldRevision.addListener(_onLedgerChanged);
      _ledger.conversationCompletions.addListener(_onConversationsCompleted);
      refresh();
    }
  }
  final LocalWalSyncImpl? _ledgerOverride;
  final Future<List<OrphanAudioExportFile>> Function()? _ownerUnknownOverride;
  LocalWalSyncImpl get _ledger => _ledgerOverride ?? ServiceManager.instance().wal.getSyncs().phone as LocalWalSyncImpl;
  final AudioPlayerUtils _audio = AudioPlayerUtils.instance;
  bool _subscribed = false;
  bool _disposed = false;
  int _generation = 0;
  bool _isLoading = false;
  bool get isLoading => _isLoading;
  bool _unavailable = false;

  /// This phone's recordings cannot be read right now, so [recordings] can lack some.
  bool get unavailable => _unavailable;
  List<LocalRecording> _recordings = [];
  List<LocalRecording> get recordings => _recordings;
  bool _hasOwnerUnknownAudio = false;
  bool get hasOwnerUnknownAudio => _hasOwnerUnknownAudio;
  int _exportAvailabilityGeneration = 0;
  final Map<String, Wal> _rows = {};
  final Future<void> Function(SyncLocalFilesResponse)? _surfaceOverride;
  SyncLocalFilesResponse? _lastCompletion;
  ConversationProvider? _conversationProvider;
  void setConversationProvider(ConversationProvider provider) {
    if (identical(_conversationProvider, provider)) return;
    _conversationProvider = provider;
    _onConversationsCompleted();
  }

  void _onConversationsCompleted() {
    if (_disposed || (_conversationProvider == null && _surfaceOverride == null)) return;
    final result = _ledger.conversationCompletions.value;
    if (result == null || identical(result, _lastCompletion)) return;
    _lastCompletion = result;
    unawaited(_surface(result));
  }

  Future<void> _surface(SyncLocalFilesResponse result) async {
    if (result.newConversationIds.isEmpty && result.updatedConversationIds.isEmpty) return;
    final session = _ledger.sessionGeneration;
    final provider = _conversationProvider;
    try {
      final surface = _surfaceOverride;
      if (surface != null) {
        await surface(result);
        return;
      }
      if (provider == null) return;
      final pointers = await ConversationSyncUtils.processConversationIds(
          newConversationIds: result.newConversationIds,
          updatedConversationIds: result.updatedConversationIds,
          onConversation: (requestedId, row) {
            if (!_disposed && session == _ledger.sessionGeneration && identical(provider, _conversationProvider)) {
              if (requestedId != row.id) {
                provider.replaceBridgedConversation(requestedId, row);
              } else if (row.isHiddenFromDefaultList) {
                provider.upsertConversation(row);
              }
            }
          });
      if (_disposed || session != _ledger.sessionGeneration || !identical(provider, _conversationProvider)) return;
      for (final pointer in pointers) {
        provider.upsertConversation(pointer.conversation);
      }
      // A sync response can name only the survivor. Refresh the authoritative
      // list too so older donor IDs disappear when no event names them.
      await provider.forceRefreshConversations();
    } catch (e) {
      Logger.error('LocalRecordings: surfacing confirmed conversations failed: $e');
    }
  }

  void _onLedgerChanged() {
    _readLedger();
  }

  Future<void>? _refreshInFlight;
  String? _refreshOwner;
  int? _refreshSession;
  Future<void> refresh() {
    if (!_subscribed && _ledgerOverride == null) return Future.value();
    final active = _refreshInFlight;
    final uid = SharedPreferencesUtil().uid;
    final session = _ledger.sessionGeneration;
    if (active != null && _refreshOwner == uid && _refreshSession == session) return active;
    _refreshOwner = uid;
    _refreshSession = session;
    final pass = _refresh();
    _refreshInFlight = pass;
    return pass.whenComplete(() {
      if (identical(_refreshInFlight, pass)) _refreshInFlight = null;
    });
  }

  Future<void> _refresh() async {
    if (!_subscribed && _ledgerOverride == null) return;
    final session = _ledger.sessionGeneration;
    final uid = SharedPreferencesUtil().uid;
    _isLoading = true;
    var readable = false;
    try {
      readable = await _ledger.recordingsReadable();
      if (readable) await _ledger.intakeNativeRecordings();
    } catch (e) {
      Logger.error('LocalRecordings: refresh deferred: $e');
    } finally {
      if (session == _ledger.sessionGeneration && uid == SharedPreferencesUtil().uid) {
        await _readLedger();
        _unavailable = !readable && !_ledger.recordingsListed;
        // A start that only took longer than the pull waited still ends the notice.
        if (_unavailable) unawaited(_ledger.walReady.then((_) => _disposed ? null : _readLedger()));
        _isLoading = false;
        if (!_disposed) notifyListeners();
      }
    }
  }

  Future<void> _readLedger() async {
    final generation = ++_generation;
    final currentUid = SharedPreferencesUtil().uid;
    final wals = currentUid.isEmpty ? <Wal>[] : await _ledger.getAllWals();
    final rows = <String, Wal>{};
    final recordings = <LocalRecording>[];
    for (final wal in wals) {
      if (wal.filePath == null) continue;
      final isDeferredBatch = wal.filePath!.split('/').last.startsWith('audio_omibatch');
      if ((wal.ownerUid == null || wal.ownerUid == 'legacy') && isDeferredBatch) continue;
      if (wal.ownerUid != null && wal.ownerUid != 'legacy' && wal.ownerUid != currentUid) {
        continue;
      }
      rows[wal.filePath!] = wal;
      if (!wal.holdForUser || wal.status == WalStatus.synced) continue;
      final path = await Wal.getFilePath(wal.filePath);
      if (path == null) continue;
      var bytes = 0;
      try {
        bytes = await File(path).length();
      } catch (_) {}
      rows[wal.filePath!] = wal;
      recordings.add(LocalRecording.fromWal(wal, filePath: path, sizeBytes: bytes));
    }
    if (_disposed || generation != _generation || currentUid != SharedPreferencesUtil().uid) return;
    recordings.sort((a, b) => b.timerStart.compareTo(a.timerStart));
    if (_audio.currentPlayingId != null) {
      final stopped = _rows.values.where((wal) => _audio.isPlaying(wal.id) && !_ledger.available(wal)).firstOrNull;
      if (stopped != null) unawaited(_audio.togglePlayback(stopped));
    }
    _rows
      ..clear()
      ..addAll(rows);
    _recordings = recordings;
    if (_ledger.recordingsListed) _unavailable = false;
    notifyListeners();
  }

  LocalRecording? getById(String id) {
    for (final rec in _recordings) {
      if (rec.id == id) return rec;
    }
    return null;
  }

  /// Null for a recording that may not be used right now, also while a list still on screen names it.
  Wal? _walFor(LocalRecording r) => switch (_rows[r.fileName]) {
        final wal? when _ledger.available(wal) => wal,
        _ => null,
      };

  Future<LocalUploadOutcome> upload(LocalRecording rec) async {
    final wal = _walFor(rec);
    if (wal == null || wal.isSyncing || wal.status == WalStatus.uploaded) return LocalUploadOutcome.busy;
    final session = _ledger.sessionGeneration;
    try {
      final result = await _ledger.syncWal(wal: wal);
      if (_disposed || session != _ledger.sessionGeneration) return LocalUploadOutcome.busy;
      final accepted = wal.status == WalStatus.uploaded || wal.status == WalStatus.synced;
      if (accepted) {
        unawaited(RecordingTransferCoordinator.instance.wake(WakeTrigger.userRetry));
      }
      if (result != null) await _surface(result);
      return accepted ? LocalUploadOutcome.started : LocalUploadOutcome.failed;
    } on SyncRateLimitedException catch (e) {
      return switch (e.kind) {
        SyncRateLimitKind.fairUse => LocalUploadOutcome.fairUseLimited,
        SyncRateLimitKind.backendCapacity => LocalUploadOutcome.backendBusy,
        SyncRateLimitKind.edgeThrottle => LocalUploadOutcome.busy,
        SyncRateLimitKind.planRefused => LocalUploadOutcome.planRefused,
      };
    } on SyncOfflineQueueQuarantinedException {
      return LocalUploadOutcome.backendBusy;
    } catch (e) {
      Logger.error('LocalRecordings: manual sync failed: $e');
      return LocalUploadOutcome.failed;
    } finally {
      await _readLedger();
    }
  }

  Future<void> delete(LocalRecording rec) async {
    final wal = _walFor(rec);
    if (wal == null) return;
    if (isPlaying(rec)) await togglePlayback(rec);
    await _ledger.deleteWal(wal);
    await _readLedger();
  }

  String? get currentPlayingId => _audio.currentPlayingId;
  bool get isProcessingAudio => _audio.isProcessingAudio;
  Duration get currentPosition => _audio.currentPosition;
  Duration get totalDuration => _audio.totalDuration;
  double get playbackProgress => _audio.playbackProgress;

  bool isPlaying(LocalRecording r) {
    final wal = _walFor(r);
    return wal != null && _audio.isPlaying(wal.id);
  }

  bool canPlay(LocalRecording r) {
    final wal = _walFor(r);
    return wal != null && _audio.canPlayOrShare(wal);
  }

  Future<void> togglePlayback(LocalRecording r) async {
    final wal = _walFor(r);
    if (wal != null) await _audio.togglePlayback(wal);
  }

  bool _isPreparingShare = false;
  bool get isPreparingShare => _isPreparingShare;

  Future<void> share(LocalRecording r) async {
    if (_isPreparingShare) return;
    final wal = _walFor(r);
    if (wal == null) return;
    _isPreparingShare = true;
    notifyListeners();
    try {
      await Future.delayed(const Duration(milliseconds: 16));
      await _audio.ensureAudioFileExists(wal);
    } catch (e) {
      Logger.error('LocalRecordings: preparing share failed for ${r.fileName}: $e');
    } finally {
      _isPreparingShare = false;
      if (!_disposed) notifyListeners();
    }
    try {
      await _audio.shareAsAudio(wal);
    } catch (e) {
      Logger.error('LocalRecordings: share failed for ${r.fileName}: $e');
    }
  }

  /// Saves the audio of [recordings] as WAV files through one system share sheet (Save to Files on
  /// iOS). Reads only: the recordings, their WALs and their custody stay as they were. Throws when
  /// none of them has audio on this phone or a WAV cannot be built.
  Future<ShareResultStatus> saveAudio(List<LocalRecording> recordings) async {
    final wals = [
      for (final r in recordings)
        if (_walFor(r) case final wal? when _audio.canPlayOrShare(wal)) wal,
    ];
    if (wals.isEmpty) throw StateError('No audio on this phone to save');
    return _audio.shareWalsAsAudio(wals);
  }

  Future<List<OrphanAudioExportFile>> _readOwnerUnknownAudio() =>
      _ownerUnknownOverride?.call() ?? ownerUnknownAudioForExport(_ledger);

  /// Activity checks availability without taking custody or building WAVs. Export reads a fresh
  /// census when tapped, since the files can change after this check.
  Future<void> refreshExportAvailability() async {
    if (_disposed || (!_subscribed && _ledgerOverride == null)) return;
    final generation = ++_exportAvailabilityGeneration;
    final session = _ledger.sessionGeneration;
    final uid = SharedPreferencesUtil().uid;
    final available = uid.isNotEmpty && (await _readOwnerUnknownAudio()).isNotEmpty;
    if (_disposed ||
        generation != _exportAvailabilityGeneration ||
        session != _ledger.sessionGeneration ||
        uid != SharedPreferencesUtil().uid) {
      return;
    }
    final unavailable = _unavailable || _ledger.waitingAudioUnreadable;
    if (_hasOwnerUnknownAudio == available && _unavailable == unavailable) return;
    _hasOwnerUnknownAudio = available;
    _unavailable = unavailable;
    notifyListeners();
  }

  /// Save All, the phone's one audio export: the audio of [recordings] plus every owner_unknown file
  /// on this phone (David's 2026-12-08 decision, REQ-004), as WAV files in one share sheet. Reads
  /// only: nothing is adopted, uploaded or deleted. A file that cannot be decoded is skipped and
  /// counted in the result; [onProgress] reports files built of the total. Orphan reclaim is held off
  /// for the whole export. Files no record matches to the signed-in account may be another
  /// account's, so [confirmUnmatched] is asked first with how many there are; when it declines,
  /// nothing is built and the result reads as a closed share sheet.
  /// Throws when there is nothing to save, and [AudioExportNoSpace] when the phone lacks room.
  Future<({ShareResultStatus status, int saved, int skipped})> saveAllAudio(List<LocalRecording> recordings,
      {required Future<bool> Function(int count) confirmUnmatched,
      void Function(int done, int total)? onProgress}) async {
    // Reclaim waits until the WAVs are built: a file listed here is never unlinked mid-export.
    return _ledger.holdingReclaimForExport(() async {
      final orphans = await _readOwnerUnknownAudio();
      final wals = [
        for (final r in recordings)
          if (_walFor(r) case final wal? when _audio.canPlayOrShare(wal)) wal,
      ];
      if (wals.isEmpty && orphans.isEmpty) throw StateError('No audio on this phone to save');
      final unmatched = orphans.where((f) => !f.matchesAccount).length;
      if (unmatched > 0 && !await confirmUnmatched(unmatched)) {
        return (status: ShareResultStatus.dismissed, saved: 0, skipped: 0);
      }
      return _audio.shareLocalAudio(wals, orphans, onProgress: onProgress);
    });
  }

  Future<void> seekTo(Duration position) => _audio.seekToPosition(position);
  Future<void> skipForward() => _audio.skipForward();
  Future<void> skipBackward() => _audio.skipBackward();

  Future<List<double>?> getWaveform(LocalRecording r) async {
    final wal = _walFor(r);
    if (wal == null) return null;
    String? wavPath = _audio.getCachedAudioPath(wal.id);
    if (wavPath == null && _audio.canPlayOrShare(wal)) {
      wavPath = await _audio.ensureAudioFileExists(wal);
    }
    return compute(_generateWaveform, {'id': wal.id, 'path': wavPath});
  }

  static Future<List<double>?> _generateWaveform(Map<String, dynamic> params) {
    return WaveformUtils.generateWaveform(params['id'] as String, params['path'] as String?);
  }

  void clearUserData() {
    _generation++;
    _exportAvailabilityGeneration++;
    _hasOwnerUnknownAudio = _unavailable = false;
    _refreshInFlight = null;
    _isLoading = false;
    _rows.clear();
    _recordings = [];
    _lastCompletion = null;
    if (!_disposed) notifyListeners();
  }

  void _onAudioChanged() {
    if (!_disposed) notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    _generation++;
    if (_subscribed) {
      _ledger.heldRevision.removeListener(_onLedgerChanged);
      _ledger.conversationCompletions.removeListener(_onConversationsCompleted);
    }
    _audio.removeListener(_onAudioChanged);
    super.dispose();
  }
}
