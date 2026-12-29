import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'dart:async';
import 'dart:io';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';
import 'package:version/version.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/device_file_log.dart';
import 'package:omi/services/wals/storage_download_checkpoint.dart';
import 'package:omi/services/wals/storage_packet_spool.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart' show walMinPlausibleTimerStartSeconds;

/// A whole packet of a read: [frames] is how many the read had with it.
typedef _PacketEnd = ({int frames, StorageDownloadPosition position});

class SDCardWalSyncImpl implements SDCardWalSync {
  List<Wal> _wals = [];
  BtDevice? _device;

  StreamSubscription? _storageStream;

  IWalSyncListener listener;
  LocalWalSync? _localSync;

  int _attachmentGeneration = 0;
  Future<void>? _listing;

  // Automatic wakes must not repeat a rejected command on the same attachment.
  int? _readRejectedStatus;
  bool get hasReadRejection => _readRejectedStatus != null;
  bool get _usesLegacySdcard =>
      RingProtocol.storageProtocolForFirmware(_device?.firmwareRevision) == DeviceStorageProtocol.legacySdcard;

  static const readRejectionMessagePrefix = 'SD read rejected by device: status=0x';
  String get _readRejection => '$readRejectionMessagePrefix${_readRejectedStatus!.toRadixString(16).padLeft(2, '0')}';

  /// The next sync reads the card however often that failed.
  bool _askedByPerson = false;

  void prepareManualRetry() {
    if (_isSyncing) return;
    _readRejectedStatus = null;
    _askedByPerson = true;
  }

  /// Fail rejected commands before treating any bytes as audio or arming a stall timer.
  bool _handleReadRejection(List<int> value, Completer<bool> completer) {
    final int status;
    if (value.length == 2 && value[0] == RingProtocol.notifyAck) {
      status = value[1];
    } else if (value.length == 1 && value[0] != 4 && value[0] != 100) {
      status = value[0];
    } else {
      return false;
    }
    if (status == 0) return false;
    _readRejectedStatus = status;
    Logger.debug(_readRejection);
    completer.complete(false);
    return true;
  }

  bool _isCancelled = false;
  bool _isSyncing = false;
  @override
  bool get isSyncing => _isSyncing;

  int _totalBytesDownloaded = 0;
  DateTime? _downloadStartTime;
  double _currentSpeedKBps = 0.0;
  @override
  double get currentSpeedKBps => _currentSpeedKBps;

  static final Version _timestampMarkerMinVersion = Version.parse("3.0.16");

  /// How far past "now" a device timestamp may sit and still count as a real
  /// clock: one day absorbs pendant clock skew without reopening the door to
  /// the years-away garbage that split real recordings into fragments.
  static const int _markerFutureToleranceSeconds = 24 * 60 * 60;

  /// Whether a decoded timestamp marker can name a real recording time. The
  /// window matches the backend's filename gate (>= 2024-01-01, not beyond
  /// now): once the packet walk desynchronizes, audio bytes decode as markers
  /// with garbage epochs — years in the future were rejected at upload as
  /// 1-second fragments, and garbage in the past uploaded silently under a
  /// wrong date. An implausible marker is ignored so the recording keeps the
  /// app-estimated clock instead of splitting.
  @visibleForTesting
  static bool markerEpochPlausible(int epoch, {DateTime? now}) {
    if (epoch < walMinPlausibleTimerStartSeconds) return false;
    final ceiling = (now ?? DateTime.now()).millisecondsSinceEpoch ~/ 1000 + _markerFutureToleranceSeconds;
    return epoch <= ceiling;
  }

  /// Parses an 83-byte SD card packet: byte 3 is the frame length, frame data starts at byte 4.
  /// Returns null when the length byte is corrupted (frame would exceed the packet bounds).
  /// Arms [duration] and cancels [previous]. A later packet or the initial 5s
  /// arm must not leave the earlier timer running, or it fires into a transfer
  /// that is still receiving data.
  @visibleForTesting
  static Timer replaceTimer(Timer? previous, Duration duration, void Function() onFire) {
    previous?.cancel();
    return Timer(duration, onFire);
  }

  static List<int>? parseLegacyPacketFrame(List<int> value) {
    final amount = value[3];
    if (amount <= 0 || 4 + amount > value.length) {
      return null;
    }
    return value.sublist(4, 4 + amount);
  }

  SDCardWalSyncImpl(this.listener);

  @visibleForTesting
  set testWals(List<Wal> wals) => _wals = wals;

  @visibleForTesting
  set testDevice(BtDevice? device) => _device = device;

  DeviceConnection? _testConnection;

  @visibleForTesting
  set testConnection(DeviceConnection? connection) => _testConnection = connection;

  bool _supportsTimestampMarkers() {
    if (_device == null) return false;
    try {
      return Version.parse(_device!.firmwareRevision) >= _timestampMarkerMinVersion;
    } catch (e) {
      return false;
    }
  }

  @override
  void setLocalSync(LocalWalSync localSync) {
    _localSync = localSync;
  }

  @override
  void cancelSync() {
    if (_isSyncing) {
      _isCancelled = true;
      Logger.debug("SDCardWalSync: Cancel requested");
    }
  }

  void _resetSyncState() {
    _isCancelled = false;
    _isSyncing = false;
    _totalBytesDownloaded = 0;
    _downloadStartTime = null;
    _currentSpeedKBps = 0.0;
  }

  void _updateSpeed(int bytesDownloaded) {
    _totalBytesDownloaded += bytesDownloaded;
    if (_downloadStartTime != null) {
      final elapsedSeconds = DateTime.now().difference(_downloadStartTime!).inMilliseconds / 1000.0;
      if (elapsedSeconds > 0) {
        _currentSpeedKBps = (_totalBytesDownloaded / 1024) / elapsedSeconds;
      }
    }
  }

  Future<BleAudioCodec> _getAudioCodec(String deviceId) async {
    var connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(deviceId);
    if (connection == null) {
      return BleAudioCodec.pcm8;
    }
    return connection.getAudioCodec();
  }

  Future<List<int>> _getStorageList(String deviceId) async {
    var connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(deviceId);
    if (connection == null) {
      return [];
    }
    return connection.getStorageList();
  }

  /// Delete a device recording. The wal leaves [_wals] only after the device
  /// confirmed the delete (command accepted AND storage readback shows the
  /// bytes gone); an unconfirmed delete — including when the owning device is
  /// absent or a different device is active — keeps the wal so the recording
  /// cannot resurrect as "new" on the next sync (fail-closed).
  @override
  Future deleteWal(Wal wal) async {
    if (wal.storage != WalStorage.sdcard || !_wals.any((w) => w.id == wal.id)) return;

    if (!_usesLegacySdcard || wal.device != _device?.id) {
      Logger.debug("SDCardWalSync.deleteWal: owning device of ${wal.id} not connected, keeping WAL");
      return;
    }

    final confirmed = await _deleteOnDevice(wal);
    if (!confirmed) {
      Logger.debug("SDCardWalSync.deleteWal: device did not confirm deletion of ${wal.id}, keeping WAL");
      return;
    }

    _wals.removeWhere((w) => w.id == wal.id);
    listener.onWalUpdated();
  }

  /// Send the delete command for [wal] and verify it took effect: read the
  /// storage list back and require totalBytes to have dropped below the
  /// wal's discovered size. `writeToStorage` returning true only means the
  /// BLE write was accepted — the readback is what proves the audio is gone.
  /// An empty readback is ambiguous (no connection vs. empty card) and
  /// counts as unconfirmed.
  Future<bool> _deleteOnDevice(Wal wal) async {
    final generation = _attachmentGeneration;
    final ok = await _writeToStorage(wal.device, wal.fileNum, 1, 0, generation);
    if (!ok || generation != _attachmentGeneration) return false;
    final storageFiles = await _getStorageList(wal.device);
    if (generation != _attachmentGeneration) return false;
    if (storageFiles.isEmpty || storageFiles[0] >= wal.storageTotalBytes) return false;
    await _forgetCard(wal.device);
    return true;
  }

  Future<List<Wal>> _getMissingWals() async {
    final device = _device;
    if (device == null || !_usesLegacySdcard) return [];
    final generation = _attachmentGeneration;
    final deviceId = device.id;
    List<Wal> wals = [];
    var storageFiles = await _getStorageList(deviceId);
    if (generation != _attachmentGeneration || storageFiles.isEmpty) {
      return [];
    }
    var totalBytes = storageFiles[0];
    if (totalBytes <= 0) {
      return [];
    }
    // The card reports how far it has sent. That can lie past audio no phone
    // saved, and the read ends by clearing the card, so only this phone's own
    // record of what it saved lets a read start later.
    var saved = _supportsTimestampMarkers() ? null : await _savedPosition(deviceId, totalBytes);
    if (saved != null && storageFiles.length > 1 && storageFiles[1] < saved.offset) {
      // It never sent that far since it was last cleared: this is another recording.
      await _forgetPosition(deviceId);
      saved = null;
    }
    if (generation != _attachmentGeneration) return [];
    final storageOffset = saved?.offset ?? 0;

    final BleAudioCodec codec;
    try {
      codec = await _getAudioCodec(deviceId);
    } catch (e) {
      Logger.debug('SDCardWalSync: failed to get audio codec, skipping listing: ');
      return [];
    }
    if (generation != _attachmentGeneration) return [];
    // Under ten seconds is noise, unless it is the end of a recording this phone began to save.
    if (saved != null || totalBytes > 10 * codec.getFramesLengthInBytes() * codec.getFramesPerSecond()) {
      final seconds =
          math.max(1, ((totalBytes - storageOffset) / codec.getFramesLengthInBytes()) ~/ codec.getFramesPerSecond());
      // Use device-provided recording start timestamp if available (firmware >= 3.0.16), otherwise estimate
      int timerStart;
      String? clockRun;
      final listedStart = storageFiles.length >= 3 ? storageFiles[2] : 0;
      if (_supportsTimestampMarkers() && markerEpochPlausible(listedStart)) {
        timerStart = listedStart;
      } else {
        if (listedStart > 0) {
          DebugLogManager.logEvent('implausible_timestamp_marker_ignored', {'epoch': listedStart, 'source': 'listing'});
        }
        timerStart = DateTime.now().millisecondsSinceEpoch ~/ 1000 - seconds;
        clockRun = Wal.newClockRun();
      }
      Logger.debug(
        'SDCardWalSync: totalBytes=$totalBytes storageOffset=$storageOffset frameLengthInBytes=${codec.getFramesLengthInBytes()} fps=${codec.getFramesPerSecond()} calculatedSeconds=$seconds timerStart=$timerStart now=${DateTime.now().millisecondsSinceEpoch ~/ 1000}',
      );

      var connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(deviceId);
      if (connection == null) {
        Logger.debug("SDCard: Failed to establish connection for device info");
        return wals;
      }
      final pd = await device.getDeviceInfo(connection);
      if (generation != _attachmentGeneration) return [];
      String deviceModel = pd.modelNumber.isNotEmpty ? pd.modelNumber : "Omi";

      wals.add(
        Wal(
          codec: codec,
          timerStart: timerStart,
          status: WalStatus.miss,
          storage: WalStorage.sdcard,
          seconds: seconds,
          storageOffset: storageOffset,
          storageTotalBytes: totalBytes,
          fileNum: 1,
          device: deviceId,
          deviceModel: deviceModel,
          totalFrames: seconds * codec.getFramesPerSecond(),
          syncedFrameOffset: 0,
          clockRun: clockRun,
        ),
      );
    }

    return wals;
  }

  @override
  Future<List<Wal>> getMissingWals() async {
    if (_usesLegacySdcard) await _listing;
    // Detached inventory is cached metadata. WalSyncs only exposes it while
    // the active device has confirmed legacy firmware.
    if (_device != null && !_usesLegacySdcard) return [];
    return _wals.where((w) => w.status == WalStatus.miss && w.storage == WalStorage.sdcard).toList();
  }

  @override
  Future<void> start() async {
    if (!_usesLegacySdcard) return;
    final generation = _attachmentGeneration;
    final syncingWal = _wals.where((w) => w.isSyncing).firstOrNull;
    final List<Wal> wals;
    try {
      wals = await _getMissingWals();
    } catch (error) {
      Logger.debug('SDCardWalSync: storage listing failed: $error');
      return;
    }
    if (generation != _attachmentGeneration) return;
    _wals = wals;
    // Re-add the syncing WAL if it was lost
    if (syncingWal != null && !_wals.any((w) => w.id == syncingWal.id)) {
      _wals = [syncingWal, ..._wals];
    }
    listener.onWalUpdated();
  }

  @override
  Future stop() async {
    _attachmentGeneration++;
    _listing = null;
    _wals = [];
    _storageStream?.cancel();
  }

  Future<bool> _writeToStorage(String deviceId, int numFile, int command, int offset, int generation) async {
    final connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(deviceId);
    if (connection == null || generation != _attachmentGeneration) return false;
    return connection.writeToStorage(numFile, command, offset);
  }

  /// The physical link to the pendant. It records only while there is none, so what
  /// is on the card stays the same for as long as this does.
  Future<Object?> _link(String deviceId) async {
    final connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(deviceId);
    return (connection, connection?.connectionEpoch);
  }

  /// Lets an earlier read go quiet before the next one starts: its late packets look like
  /// this one's, and would fill in for one that never arrives.
  Future<void> _waitForQuiet(Wal wal, int generation) async {
    var arrived = 0;
    final packets = await _getBleStorageBytesListener(wal.device, onStorageBytesReceived: (value) {
      if (value.length > 2) arrived++; // Shorter ones are answers to commands.
    });
    try {
      for (var round = 0; round < 10; round++) {
        final before = arrived;
        await Future<void>.delayed(_quiet);
        if (arrived == before) return;
        await _writeToStorage(wal.device, wal.fileNum, _stopCommand, 0, generation);
      }
      throw StateError('SD card is still sending an earlier read');
    } finally {
      await packets?.cancel();
    }
  }

  static const _quiet = Duration(milliseconds: 500);
  static const _stopCommand = 3;

  /// The pendant accepts the command first and clears later. It says 200 only once the
  /// card is empty; if that answer is lost, an empty card says the same.
  Future<bool> _clearCard(Wal wal, Object? link, int generation) async {
    final answer = Completer<bool>();
    final answers = await _getBleStorageBytesListener(wal.device, onStorageBytesReceived: (value) {
      // 0 is the write's own reply and 100 the end of a read.
      if (value case [final status] when status != 0 && status != 100 && !answer.isCompleted) {
        answer.complete(status == _clearedAnswer);
      }
    });
    try {
      if (link != await _link(wal.device) || !await _writeToStorage(wal.device, wal.fileNum, 1, 0, generation)) {
        return false;
      }
      if (await answer.future.timeout(_clearWait, onTimeout: () => false)) return true;
      return (await _getStorageList(wal.device)).firstOrNull == 0 && generation == _attachmentGeneration;
    } finally {
      await answers?.cancel();
    }
  }

  static const _endAnswer = 100;
  static const _clearedAnswer = 200;
  static const _clearWait = Duration(seconds: 10);

  Future<StreamSubscription?> _getBleStorageBytesListener(
    String deviceId, {
    required void Function(List<int>) onStorageBytesReceived,
  }) async {
    var connection = _testConnection ?? await ServiceManager.instance().device.ensureConnection(deviceId);
    if (connection == null) {
      return Future.value(null);
    }
    return connection.getBleStorageBytesListener(onStorageBytesReceived: onStorageBytesReceived);
  }

  int _storageFileSeq = 0;
  int _admittedGeneration = -1;

  /// Non-null while the chunks being flushed carry an app-estimated start
  /// time; see [Wal.clockRun]. A device timestamp marker clears it.
  String? _activeClockRun;

  late DeviceFileLog _log;

  Future<DeviceFileLog> _logOf(Wal wal) async =>
      DeviceFileLog.open(await StorageDownloadCheckpoint.forCard(wal.device));

  /// Saves what no earlier read did of [chunk], which begins [first] frames into the card.
  Future<void> _flushToDisk(Wal wal, List<List<int>> chunk, int timerStart, int first) async {
    final localSync = _localSync;
    if (localSync == null) throw StateError('LocalWalSync unavailable; chunk cannot be proven durable');
    final log = _log, all = chunk.length;
    for (int known; (known = log.known(first, chunk.length, chunk.take)) > 0; first += known) {
      chunk = chunk.sublist(known);
    }
    if (chunk.isEmpty) return;
    await localSync.persistDeviceChunk(
        source: wal,
        frames: chunk,
        timerStart: timerStart + (all - chunk.length) ~/ wal.codec.getFramesPerSecond(),
        admittedGeneration: _admittedGeneration,
        clockRun: _activeClockRun,
        nextCollisionSequence: () => _storageFileSeq++);
    await log.saved(first, chunk.length, DeviceFileLog.digestOf(chunk));
  }

  Future<bool> _readStorageBytesToFile(
    Wal wal,
    Function(int offset, int timerStart, int chunkFrames) callback,
  ) async {
    var complete = false;
    try {
      return complete = _supportsTimestampMarkers()
          ? await _readStorageBytesToFileWithMarkers(wal, callback)
          : await _readStorageBytesToFileLegacy(wal, callback);
    } finally {
      if (!complete && !_isCancelled) await _log.failed(wal.storageTotalBytes);
    }
  }

  /// Whether a packet does not follow the one before it. A numbered one says so. The others are
  /// 440 bytes, and the same one twice in a row hides one that is missing: when the pendant
  /// cannot send a packet it skips it, and at the end of the card repeats the last to make up.
  static bool _isGap(List<int>? previous, List<int> packet) {
    if (previous == null || previous.length != packet.length) return false;
    if (packet.length != 83) return listEquals(previous, packet);
    int number(List<int> of) => of[0] | of[1] << 8;
    return number(packet) != (number(previous) + 1) & 0xffff;
  }

  int _legacyReads = 0;

  Future<StorageDownloadPosition?> _savedPosition(String deviceId, int totalBytes) async =>
      StorageDownloadCheckpoint.read(await StorageDownloadCheckpoint.forCard(deviceId), totalBytes);

  /// The card is empty now. What stays behind is caught by its digests.
  Future<void> _forgetCard(String deviceId) async {
    await _forgetPosition(deviceId);
    try {
      await DeviceFileLog.remove(await StorageDownloadCheckpoint.forCard(deviceId));
    } catch (e) {
      Logger.debug('SDCardWalSync: could not remove the log of the card: $e');
    }
  }

  Future<void> _forgetPosition(String deviceId) async {
    try {
      await StorageDownloadCheckpoint.remove(await StorageDownloadCheckpoint.forCard(deviceId));
    } catch (e) {
      Logger.debug('SDCardWalSync: could not remove the read position: $e');
    }
  }

  void _setListedOffset(Wal wal, int offset) {
    final from = wal.storageOffset;
    // A reconnect during the read lists the card again from the old offset.
    for (final listed in {wal, ..._wals}) {
      if (listed.device == wal.device && listed.storageOffset == from) listed.storageOffset = offset;
    }
  }

  /// Saves [frames] in chunks that end where a packet does. After each one the
  /// phone can prove that it holds the card up to there. [ends] stops at the
  /// first packet that did not arrive whole; frames after it move nothing.
  Future<void> _saveLegacyFrames(Wal wal, List<List<int>> frames, List<_PacketEnd> ends, File position, int timerStart,
      {required int first, Function(int offset, int timerStart, int chunkFrames)? onChunk}) async {
    final framesPerSecond = wal.codec.getFramesPerSecond();
    var saved = 0;
    Future<void> save(int end, [StorageDownloadPosition? proven]) async {
      final chunk = frames.sublist(saved, end), start = timerStart + saved ~/ framesPerSecond;
      await _flushToDisk(wal, chunk, start, first + saved);
      if (proven != null) await StorageDownloadCheckpoint.commit(position, proven);
      saved = end;
      final offset = wal.storageOffset + end * wal.codec.getFramesLengthInBytes();
      await onChunk?.call(math.min(wal.storageTotalBytes, offset), start, chunk.length);
    }

    for (final end in ends) {
      await save(end.frames, end.position);
    }
    while (saved < frames.length) {
      await save(math.min(saved + _legacyChunkFrames, frames.length));
    }
  }

  static const _legacyChunkFrames = sdcardChunkSizeSecs * 100;

  /// Saves what arrived whole before a read broke off, so the next read continues
  /// from there. If that fails, the next read starts from the last chunk saved.
  Future<void> _keepPartialRead(
      Wal wal, List<List<int>> received, List<_PacketEnd> ends, File position, int first) async {
    if (ends.isEmpty) return;
    final remaining = wal.storageTotalBytes - wal.storageOffset;
    // Like the listing: the end of the card is about now, the start is this far back.
    final timerStart = DateTime.now().millisecondsSinceEpoch ~/ 1000 -
        remaining ~/ wal.codec.getFramesLengthInBytes() ~/ wal.codec.getFramesPerSecond();
    _activeClockRun = wal.clockRun ?? Wal.newClockRun();
    try {
      await _saveLegacyFrames(wal, received.sublist(0, ends.last.frames), ends, position, timerStart, first: first);
    } catch (e) {
      Logger.debug('SDCardWalSync: could not save the partial read: $e');
    }
    final saved = await StorageDownloadCheckpoint.read(position, wal.storageTotalBytes);
    if (saved != null) _setListedOffset(wal, saved.offset);
  }

  Future<bool> _readStorageBytesToFileLegacy(
    Wal wal,
    Function(int offset, int timerStart, int chunkFrames) callback,
  ) async {
    final generation = _attachmentGeneration;
    var deviceId = wal.device;
    int fileNum = wal.fileNum;
    final position = await StorageDownloadCheckpoint.forCard(deviceId);
    final resume = await StorageDownloadCheckpoint.read(position, wal.storageTotalBytes);
    _setListedOffset(wal, resume?.offset ?? 0);
    int offset = wal.storageOffset;

    Logger.debug("_readStorageBytesToFileLegacy $offset");

    List<List<int>> bytesData = [];
    final ends = <_PacketEnd>[];
    _PacketEnd? lastPacket;
    bool resumeMismatch = false;
    final read = ++_legacyReads;
    await _storageStream?.cancel();
    final completer = Completer<bool>();
    String? readRejection;
    bool hasError = false;
    bool sawEndSignal = false;
    bool parseGap = false;
    List<int>? previous;
    bool firstDataReceived = false;
    Timer? timeoutTimer;

    _storageStream = await _getBleStorageBytesListener(
      deviceId,
      onStorageBytesReceived: (List<int> value) {
        if (completer.isCompleted && value.length > 2) parseGap = true; // The end was not the end.
        if (value.isEmpty || hasError || completer.isCompleted) return;
        if (generation != _attachmentGeneration) {
          completer.complete(false);
          return;
        }
        if (_handleReadRejection(value, completer)) {
          readRejection = _readRejection;
          return;
        }

        if (!firstDataReceived) {
          firstDataReceived = true;
          timeoutTimer?.cancel();
          Logger.debug('First data received, timeout cancelled');
        }
        timeoutTimer = replaceTimer(timeoutTimer, const Duration(seconds: 15), () {
          if (!completer.isCompleted) {
            hasError = true;
            Logger.debug('SD card read stalled: no data for 15s');
            completer.completeError(TimeoutException('SD card read stalled'));
          }
        });

        // Preserve the legacy accepted/end statuses. A zero two-byte ACK is
        // also an acceptance, never an audio packet or a parsing gap.
        if (value.length == 2 && value[0] == RingProtocol.notifyAck) return;
        if (value.length == 1) {
          if (value[0] != 0) {
            sawEndSignal = value[0] == _endAnswer;
            completer.complete(true);
          }
          return;
        }

        if (_isGap(previous, value)) parseGap = true;
        previous = value;
        final packetOffset = offset, framesBefore = bytesData.length;
        // The first three bytes of a short packet only count packets.
        final payload = value.length == 83 ? value.sublist(3) : value;
        final atResumeBoundary = resume != null && packetOffset == resume.offset;
        if (atResumeBoundary && StoragePacketSpool.digestPacket(payload) != resume.packetDigest) {
          // Cleared, replaced or read by another phone: this is not the card we know.
          resumeMismatch = true;
          completer.complete(false);
          return;
        }
        if (value.length == 83) {
          final frame = parseLegacyPacketFrame(value);
          if (frame != null) {
            bytesData.add(frame);
          } else {
            Logger.debug('Skipping corrupted SD card packet: invalid frame length ${value[3]}');
            parseGap = true;
          }
          offset += 80;
        } else if (value.length == 440) {
          var packageOffset = 0;
          while (packageOffset < value.length - 1) {
            var packageSize = value[packageOffset];
            if (packageSize == 0) {
              packageOffset += packageSize + 1;
              continue;
            }
            if (packageOffset + 1 + packageSize >= value.length) {
              break;
            }
            var frame = value.sublist(packageOffset + 1, packageOffset + 1 + packageSize);
            bytesData.add(frame);
            packageOffset += packageSize + 1;
          }
          offset += value.length;
        } else {
          parseGap = true;
        }
        final packetFrames = bytesData.length - framesBefore;
        if (parseGap || packetFrames == 0) return;
        if (atResumeBoundary) {
          bytesData.length = framesBefore; // Saved by an earlier read.
          return;
        }
        lastPacket = (
          frames: bytesData.length,
          position: (
            offset: packetOffset,
            skipFrames: packetFrames,
            frames: (resume?.frames ?? 0) + bytesData.length,
            packetDigest: StoragePacketSpool.digestPacket(payload),
          ),
        );
        if (bytesData.length - (ends.lastOrNull?.frames ?? 0) >= _legacyChunkFrames) ends.add(lastPacket!);
      },
    );

    // Armed first: an answer can come before the write returns, and starts the timer that follows.
    timeoutTimer = replaceTimer(timeoutTimer, const Duration(seconds: 5), () {
      if (!firstDataReceived && !completer.isCompleted) {
        hasError = true;
        final error = TimeoutException('No data received from SD card within 5 seconds');
        Logger.debug('SD card read timeout: ${error.message}');
        DebugLogManager.logWarning('SD card BLE read timeout: no data in 5s', {'offset': offset});
        completer.completeError(error);
      }
    });
    completer.future.ignore(); // It can fail before anything waits for it.

    await _writeToStorage(deviceId, fileNum, 0, offset, generation);

    Future<void> keepPartialRead() async {
      if (read != _legacyReads || resumeMismatch) return;
      final last = lastPacket;
      if (last != null && last != ends.lastOrNull) ends.add(last);
      await _keepPartialRead(wal, bytesData, ends, position, resume?.frames ?? 0);
    }

    bool sawEnd = false;
    try {
      sawEnd = await completer.future;
      if (resumeMismatch) {
        await StorageDownloadCheckpoint.remove(position);
        _setListedOffset(wal, 0);
        throw StateError('SD card changed since the last read; reading it from its start next');
      }
      // Keep this attempt's rejection even if disconnect resets the connection
      // latch while stream cancellation is awaiting native cleanup.
      if (readRejection != null) throw StateError(readRejection!);
      if (!sawEnd) await keepPartialRead();
    } catch (e) {
      await keepPartialRead();
      rethrow;
    } finally {
      await _storageStream?.cancel();
      timeoutTimer?.cancel();
    }

    // After download: compute accurate duration from actual frame count
    if (sawEnd && !hasError && bytesData.isNotEmpty) {
      int totalFrames = bytesData.length;
      int accurateDuration = totalFrames ~/ wal.codec.getFramesPerSecond();
      // This firmware stores no recording time: every chunk's start is an estimate.
      int timerStart = DateTime.now().millisecondsSinceEpoch ~/ 1000 - accurateDuration;
      _activeClockRun = wal.clockRun ?? Wal.newClockRun();

      final last = lastPacket;
      if (last != null && last != ends.lastOrNull) ends.add(last);
      await _saveLegacyFrames(wal, bytesData, ends, position, timerStart,
          first: resume?.frames ?? 0, onChunk: callback);
      if (parseGap || offset != wal.storageTotalBytes) {
        // Packets are missing or from an earlier read, so no saved position is proven.
        await _forgetPosition(deviceId);
        _setListedOffset(wal, 0);
      }
    }

    return sawEnd && sawEndSignal && offset == wal.storageTotalBytes && !hasError && !parseGap && !_isCancelled;
  }

  Future<bool> _readStorageBytesToFileWithMarkers(
    Wal wal,
    Function(int offset, int timerStart, int chunkFrames) callback,
  ) async {
    final generation = _attachmentGeneration;
    var deviceId = wal.device;
    int fileNum = wal.fileNum;
    int offset = wal.storageOffset;
    int timerStart = wal.timerStart;
    // Estimated until the first device timestamp marker, unless the listing
    // already supplied the device's recording start.
    _activeClockRun = wal.clockRun;

    Logger.debug("_readStorageBytesToFileWithMarkers $offset");

    List<List<int>> bytesData = [];
    var bytesLeft = 0;
    var chunkSize = sdcardChunkSizeSecs * wal.codec.getFramesPerSecond();
    List<MapEntry<int, int>> timestampMarkers = [];
    await _storageStream?.cancel();
    final completer = Completer<bool>();
    String? readRejection;
    bool hasError = false;
    bool sawEndSignal = false;
    bool parseGap = false;
    List<int>? previous;
    bool firstDataReceived = false;
    Timer? timeoutTimer;

    Future<void> cbQueue = Future.value();

    _storageStream = await _getBleStorageBytesListener(
      deviceId,
      onStorageBytesReceived: (List<int> value) {
        if (completer.isCompleted && value.length > 2) parseGap = true; // The end was not the end.
        if (value.isEmpty || hasError || completer.isCompleted) return;
        if (generation != _attachmentGeneration) {
          completer.complete(false);
          return;
        }
        if (_handleReadRejection(value, completer)) {
          readRejection = _readRejection;
          return;
        }

        if (!firstDataReceived) {
          firstDataReceived = true;
          timeoutTimer?.cancel();
          Logger.debug('First data received, timeout cancelled');
        }
        timeoutTimer = replaceTimer(timeoutTimer, const Duration(seconds: 15), () {
          if (!completer.isCompleted) {
            hasError = true;
            Logger.debug('SD card read stalled: no data for 15s');
            completer.completeError(TimeoutException('SD card read stalled'));
          }
        });

        // Preserve the legacy accepted/end statuses. A zero two-byte ACK is
        // also an acceptance, never an audio packet or a parsing gap.
        if (value.length == 2 && value[0] == RingProtocol.notifyAck) return;
        if (value.length == 1) {
          if (value[0] != 0) {
            sawEndSignal = value[0] == _endAnswer;
            completer.complete(true);
          }
          return;
        }

        if (_isGap(previous, value)) parseGap = true;
        previous = value;
        if (value.length == 83) {
          final frame = parseLegacyPacketFrame(value);
          if (frame != null) {
            bytesData.add(frame);
          } else {
            Logger.debug('Skipping corrupted SD card packet: invalid frame length ${value[3]}');
            parseGap = true;
          }
          offset += 80;
        } else if (value.length == 440) {
          var packageOffset = 0;
          while (packageOffset < value.length - 1) {
            var packageSize = value[packageOffset];
            if (packageSize == 0) {
              packageOffset += 1;
              continue;
            }
            // Timestamp marker: 0xFF followed by 4-byte little-endian epoch
            if (packageSize == 0xFF && packageOffset + 5 <= value.length) {
              var epoch = value[packageOffset + 1] |
                  (value[packageOffset + 2] << 8) |
                  (value[packageOffset + 3] << 16) |
                  (value[packageOffset + 4] << 24);
              packageOffset += 5;
              if (markerEpochPlausible(epoch)) {
                timestampMarkers.add(MapEntry(bytesData.length, epoch));
                Logger.debug('Timestamp marker: epoch=$epoch at frame ${bytesData.length}');
              } else {
                // Audio bytes that decoded like a marker: ignoring it keeps the
                // estimated clock and the recording whole instead of splitting
                // it into fragments dated years away.
                DebugLogManager.logEvent('implausible_timestamp_marker_ignored', {'epoch': epoch});
                Logger.debug('Ignored implausible timestamp marker: epoch=$epoch');
              }
              continue;
            }
            if (packageOffset + 1 + packageSize >= value.length) {
              break;
            }
            var frame = value.sublist(packageOffset + 1, packageOffset + 1 + packageSize);
            bytesData.add(frame);
            packageOffset += packageSize + 1;
          }
          offset += value.length;
        } else {
          parseGap = true;
        }

        cbQueue = cbQueue.then((_) async {
          if (hasError) return;
          // Find the next marker boundary (if any) after bytesLeft
          int nextMarkerIdx = bytesData.length;
          for (var m in timestampMarkers) {
            if (m.key > bytesLeft) {
              nextMarkerIdx = m.key;
              break;
            }
          }
          // Chunk up to the next marker boundary or chunkSize, whichever comes first
          while (bytesData.length - bytesLeft >= chunkSize && bytesLeft + chunkSize <= nextMarkerIdx) {
            var chunk = bytesData.sublist(bytesLeft, bytesLeft + chunkSize);
            var chunkFrames = chunk.length;
            var chunkSecs = chunkFrames ~/ wal.codec.getFramesPerSecond();
            bytesLeft += chunkSize;
            try {
              await _flushToDisk(wal, chunk, timerStart, bytesLeft - chunkFrames);
              await callback(offset, timerStart, chunkFrames);
            } catch (e) {
              Logger.debug('Error in callback during chunking: $e');
              hasError = true;
              if (!completer.isCompleted) {
                completer.completeError(e);
              }
              rethrow;
            }
            timerStart += chunkSecs;
          }

          // If we've reached a marker boundary, flush remaining frames before it and advance timerStart
          if (timestampMarkers.any((m) => m.key == nextMarkerIdx) &&
              nextMarkerIdx <= bytesData.length &&
              bytesLeft < nextMarkerIdx) {
            var chunk = bytesData.sublist(bytesLeft, nextMarkerIdx);
            var chunkFrames = chunk.length;
            if (chunkFrames > 0) {
              var chunkSecs = chunkFrames ~/ wal.codec.getFramesPerSecond();
              bytesLeft = nextMarkerIdx;
              try {
                await _flushToDisk(wal, chunk, timerStart, bytesLeft - chunkFrames);
                await callback(offset, timerStart, chunkFrames);
              } catch (e) {
                Logger.debug('Error flushing segment at marker: $e');
                hasError = true;
                if (!completer.isCompleted) completer.completeError(e);
                rethrow;
              }
              timerStart += chunkSecs;
            } else {
              bytesLeft = nextMarkerIdx;
            }
            // Apply the marker's epoch
            for (var m in timestampMarkers) {
              if (m.key == nextMarkerIdx) {
                timerStart = m.value;
                _activeClockRun = null;
                break;
              }
            }
          }
        }).catchError((_) {});
      },
    );

    // Armed first: an answer can come before the write returns, and starts the timer that follows.
    timeoutTimer = replaceTimer(timeoutTimer, const Duration(seconds: 5), () {
      if (!firstDataReceived && !completer.isCompleted) {
        hasError = true;
        final error = TimeoutException('No data received from SD card within 5 seconds');
        Logger.debug('SD card read timeout: ${error.message}');
        DebugLogManager.logWarning('SD card BLE read timeout: no data in 5s', {'offset': offset});
        completer.completeError(error);
      }
    });
    completer.future.ignore(); // It can fail before anything waits for it.

    await _writeToStorage(deviceId, fileNum, 0, offset, generation);

    bool sawEnd = false;
    try {
      sawEnd = await completer.future;
      if (readRejection != null) throw StateError(readRejection!);
    } catch (e) {
      rethrow;
    } finally {
      await _storageStream?.cancel();
      timeoutTimer?.cancel();
      await cbQueue;
    }

    // Flush remaining data, respecting any unprocessed timestamp markers
    if (!hasError && bytesLeft < bytesData.length) {
      List<List<int>> segments = [];
      int segStart = bytesLeft;
      int segEpoch = timerStart;
      // 1 when the segment starts at a device marker, 0 when it continues the
      // current (possibly estimated) clock.
      int segMarked = 0;
      for (var marker in timestampMarkers) {
        if (marker.key > bytesLeft && marker.key < bytesData.length) {
          if (marker.key > segStart) {
            segments.add([segStart, marker.key, segEpoch, segMarked]);
          }
          segStart = marker.key;
          segEpoch = marker.value;
          segMarked = 1;
        }
      }
      if (segStart < bytesData.length) {
        segments.add([segStart, bytesData.length, segEpoch, segMarked]);
      }

      for (var seg in segments) {
        int sStart = seg[0];
        int sEnd = seg[1];
        int sEpoch = seg[2];
        if (seg[3] == 1) _activeClockRun = null;
        var chunk = bytesData.sublist(sStart, sEnd);
        var chunkFrames = chunk.length;
        if (chunkFrames > 0) {
          await _flushToDisk(wal, chunk, sEpoch, sStart);
          await callback(offset, sEpoch, chunkFrames);
        }
      }
    }

    return sawEnd && sawEndSignal && offset == wal.storageTotalBytes && !hasError && !parseGap && !_isCancelled;
  }

  Future<SyncLocalFilesResponse> _syncWal(final Wal wal, Function(int offset, double speedKBps)? updates) async {
    if (!_usesLegacySdcard || wal.device != _device?.id) {
      throw StateError('Legacy SD read unavailable on this device');
    }
    if (_readRejectedStatus != null) throw StateError(_readRejection);
    final generation = _attachmentGeneration;
    Logger.debug("SDCard sync (two-phase): ${wal.id} byte offset: ${wal.storageOffset} ts ${wal.timerStart}");

    if (_localSync == null) {
      Logger.debug("SDCard: ERROR - LocalWalSync not available, aborting to preserve data safety");
      DebugLogManager.logError('SD card sync aborted: LocalWalSync not available', null, null);
      throw Exception('Local sync service not available. Cannot safely download SD card data.');
    }

    final admittedGeneration = _localSync!.sessionGeneration;
    _admittedGeneration = admittedGeneration;
    _log = await _logOf(wal);

    final link = await _link(wal.device);
    await _waitForQuiet(wal, generation);
    int chunksDownloaded = 0;
    int lastOffset = wal.storageOffset;
    int totalBytesToDownload = wal.storageTotalBytes - wal.storageOffset;

    Logger.debug(
      "SDCard Phase 1: Downloading ~${(totalBytesToDownload / 1024).toStringAsFixed(1)} KB to phone storage",
    );
    DebugLogManager.logEvent('sdcard_ble_download_started', {
      'walId': wal.id,
      'totalBytes': totalBytesToDownload,
      'codec': wal.codec.toString(),
    });

    _downloadStartTime = DateTime.now();
    _totalBytesDownloaded = 0;

    bool readComplete = false;
    try {
      readComplete = await _readStorageBytesToFile(wal, (int offset, int timerStart, int chunkFrames) async {
        if (_isCancelled) {
          throw Exception('Sync cancelled by user');
        }

        int bytesInChunk = offset - lastOffset;
        _updateSpeed(bytesInChunk);
        chunksDownloaded++;
        lastOffset = offset;

        listener.onWalUpdated();
        if (updates != null) {
          updates(offset, _currentSpeedKBps);
        }

        Logger.debug(
          "SDCard: Chunk $chunksDownloaded downloaded (ts: $timerStart, speed: ${_currentSpeedKBps.toStringAsFixed(1)} KB/s)",
        );
      });
    } catch (e) {
      await _storageStream?.cancel();
      Logger.debug('SDCard download failed: $e');
      DebugLogManager.logError(e, null, 'SD card BLE download failed: ${e.toString()}', {
        'chunksDownloaded': chunksDownloaded,
        'walId': wal.id,
      });
      if (chunksDownloaded > 0) {
        Logger.debug("SDCard: $chunksDownloaded chunks saved before failure");
      }
      rethrow;
    }

    if (generation != _attachmentGeneration) throw StateError('Legacy SD device changed during read');
    if (_readRejectedStatus != null) throw StateError(_readRejection);

    // A read that continued at the last packet can end without anything new.
    if (chunksDownloaded == 0 && !(readComplete && wal.storageOffset > 0)) {
      Logger.debug("SDCard: No chunks downloaded");
      DebugLogManager.logWarning('SD card BLE download: no chunks received', {'walId': wal.id});
      return SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: []);
    }

    Logger.debug("SDCard Phase 1 complete: $chunksDownloaded chunks downloaded");
    DebugLogManager.logInfo('SD card BLE download complete', {'chunks': chunksDownloaded});

    if (!readComplete) {
      Logger.debug('SDCard: read incomplete — leaving card contents intact');
      throw StateError('SD card read incomplete; refusing to clear');
    }
    // While the link was down the pendant may have recorded more, or another phone emptied it.
    final card = await _getStorageList(wal.device);
    if (card.isEmpty) await _log.failed(wal.storageTotalBytes);
    if (generation != _attachmentGeneration || card.isEmpty || card[0] != wal.storageTotalBytes) {
      throw StateError('SD card is not the one that was read; refusing to clear');
    }
    Logger.debug("SDCard Phase 3: Clearing SD card storage");
    final cleared = await _clearCard(wal, link, generation);
    if (!cleared) {
      Logger.debug('SDCard: CLEAR not acknowledged — leaving wal as miss');
      await _log.failed(wal.storageTotalBytes);
      throw StateError('SD card clear not acknowledged');
    }
    await _forgetCard(wal.device);

    return SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: []);
  }

  @override
  Future<SyncLocalFilesResponse?> syncAll({IWalSyncProgressListener? progress}) async {
    final asked = _askedByPerson;
    _askedByPerson = false;
    var wals = _wals.where((w) => w.status == WalStatus.miss && w.storage == WalStorage.sdcard).toList();
    if (wals.isEmpty) {
      Logger.debug("SDCardWalSync: All synced!");
      return null;
    }

    _resetSyncState();
    _isSyncing = true;

    var resp = SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: []);

    for (var i = wals.length - 1; i >= 0; i--) {
      if (_isCancelled) {
        Logger.debug("SDCardWalSync: Sync cancelled before processing WAL ${wals[i].id}");
        break;
      }

      var wal = wals[i];
      if (!asked && !(await _logOf(wal)).mayRead(wal.storageTotalBytes)) continue;

      wal.isSyncing = true;
      wal.syncStartedAt = DateTime.now();
      wal.syncMethod = SyncMethod.ble;
      listener.onWalUpdated();

      final storageOffsetStarts = wal.storageOffset;
      final totalBytes = wal.storageTotalBytes - storageOffsetStarts;

      try {
        var partialRes = await _syncWal(wal, (offset, speedKBps) {
          wal.syncSpeedKBps = speedKBps;

          final bytesRemaining = wal.storageTotalBytes - offset;
          if (speedKBps > 0) {
            wal.syncEtaSeconds = (bytesRemaining / 1024 / speedKBps).round();
          }

          final bytesDownloaded = offset - storageOffsetStarts;
          final progressPercent = totalBytes > 0 ? bytesDownloaded / totalBytes : 0.0;
          wal.deviceDownloadFraction = progressPercent.clamp(0.0, 1.0);

          progress?.onWalSyncedProgress(progressPercent.clamp(0.0, 1.0), speedKBps: speedKBps);
          listener.onWalUpdated();
        });

        resp.newConversationIds.addAll(
          partialRes.newConversationIds.where((id) => !resp.newConversationIds.contains(id)),
        );
        resp.updatedConversationIds.addAll(
          partialRes.updatedConversationIds.where(
            (id) => !resp.updatedConversationIds.contains(id) && !resp.newConversationIds.contains(id),
          ),
        );

        wal.status = WalStatus.synced;
      } catch (e) {
        Logger.debug("SDCardWalSync: Error syncing WAL ${wal.id}: $e");
        DebugLogManager.logError(e, null, 'SD card syncAll WAL failed: ${e.toString()}', {'walId': wal.id});
        wal.isSyncing = false;
        wal.syncStartedAt = null;
        wal.syncEtaSeconds = null;
        wal.syncSpeedKBps = null;
        wal.deviceDownloadFraction = null;
        wal.syncMethod = SyncMethod.ble;
        listener.onWalUpdated();
        _resetSyncState();
        rethrow;
      }

      wal.isSyncing = false;
      wal.syncStartedAt = null;
      wal.syncEtaSeconds = null;
      wal.syncSpeedKBps = null;
      wal.deviceDownloadFraction = null;
      wal.syncMethod = SyncMethod.ble;
      listener.onWalUpdated();
    }

    _resetSyncState();
    return resp;
  }

  @override
  Future<SyncLocalFilesResponse?> syncWal({required Wal wal, IWalSyncProgressListener? progress}) async {
    // setDevice() and start() rebuild _wals with new Wal objects on every
    // connection, so a recording page opened before a reconnect holds an object
    // that is no longer listed. Match by id, as deleteWal does, and by storage,
    // because a phone copy of the recording can share its id.
    var walToSync = _wals.where((w) => w.storage == wal.storage && w.id == wal.id).firstOrNull;
    if (walToSync == null) {
      Logger.debug("SDCardWalSync: WAL not found in _wals, skipping sync");
      // Transfer to Phone reports any normal return as a completed transfer.
      throw Exception('Device recording list changed; go back and try again');
    }

    _askedByPerson = false;
    _resetSyncState();
    _isSyncing = true;

    var resp = SyncLocalFilesResponse(newConversationIds: [], updatedConversationIds: []);
    walToSync.isSyncing = true;
    walToSync.syncStartedAt = DateTime.now();
    walToSync.syncMethod = SyncMethod.ble;
    listener.onWalUpdated();

    final storageOffsetStarts = walToSync.storageOffset;
    final totalBytes = walToSync.storageTotalBytes - storageOffsetStarts;

    try {
      var partialRes = await _syncWal(walToSync, (offset, speedKBps) {
        walToSync.syncSpeedKBps = speedKBps;

        final bytesRemaining = walToSync.storageTotalBytes - offset;
        if (speedKBps > 0) {
          walToSync.syncEtaSeconds = (bytesRemaining / 1024 / speedKBps).round();
        }

        final bytesDownloaded = offset - storageOffsetStarts;
        final progressPercent = totalBytes > 0 ? bytesDownloaded / totalBytes : 0.0;
        walToSync.deviceDownloadFraction = progressPercent.clamp(0.0, 1.0);

        progress?.onWalSyncedProgress(progressPercent.clamp(0.0, 1.0), speedKBps: speedKBps);
        listener.onWalUpdated();
      });

      resp.newConversationIds.addAll(
        partialRes.newConversationIds.where((id) => !resp.newConversationIds.contains(id)),
      );
      resp.updatedConversationIds.addAll(
        partialRes.updatedConversationIds.where(
          (id) => !resp.updatedConversationIds.contains(id) && !resp.newConversationIds.contains(id),
        ),
      );

      walToSync.status = WalStatus.synced;
    } catch (e) {
      Logger.debug("SDCardWalSync: Error syncing WAL ${wal.id}: $e");
      DebugLogManager.logError(e, null, 'SD card single WAL sync failed: ${e.toString()}', {'walId': wal.id});
      walToSync.isSyncing = false;
      walToSync.syncStartedAt = null;
      walToSync.syncEtaSeconds = null;
      walToSync.syncSpeedKBps = null;
      walToSync.deviceDownloadFraction = null;
      walToSync.syncMethod = SyncMethod.ble;
      listener.onWalUpdated();
      _resetSyncState();
      rethrow;
    }

    walToSync.isSyncing = false;
    walToSync.syncStartedAt = null;
    walToSync.syncEtaSeconds = null;
    walToSync.syncSpeedKBps = null;
    walToSync.deviceDownloadFraction = null;
    walToSync.syncMethod = SyncMethod.ble;

    listener.onWalUpdated();
    _resetSyncState();
    return resp;
  }

  @override
  void setDevice(BtDevice? device) {
    _device = device;
    _attachmentGeneration++;
    _listing = null;
    _readRejectedStatus = null;
    if (device != null) _wals = [];
    if (!_usesLegacySdcard) {
      listener.onWalUpdated();
      return;
    }
    _listing = start();
  }

  @override
  Future<void> deleteAllSyncedWals() async {
    final syncedWals = _wals.where((w) => w.status == WalStatus.synced).toList();
    for (final wal in syncedWals) {
      await deleteWal(wal);
    }
  }

  @override
  Future<void> deleteAllPendingWals() async {
    final pendingWals = _wals.where((w) => w.status == WalStatus.miss || w.status == WalStatus.corrupted).toList();
    for (final wal in pendingWals) {
      await deleteWal(wal);
    }
  }
}
