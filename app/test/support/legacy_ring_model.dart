// A CV1 3.0.20/3.0.21 pendant for ring sync tests: caps 0, 31-byte INFO, no
// ring id, 13-byte bounded READs honoured, and 3.0.21's free-at-DONE.
import 'dart:async';
import 'dart:typed_data';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

class LegacyRingTestListener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class LegacyRingTestProgress implements IWalSyncProgressListener {
  final fractions = <double>[];

  @override
  void onWalSyncedProgress(double percentage,
      {double? speedKBps,
      SyncPhase? phase,
      int? currentFile,
      int? totalFiles,
      int? uploadedBytes,
      int? totalBytesToUpload}) {
    if (phase == SyncPhase.downloadingFromDevice) fractions.add(percentage);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class LegacyRingFakeLocalSync implements LocalWalSync {
  final added = <Wal>[];

  @override
  int sessionGeneration = 1;

  @override
  Future<void> addExternalWal(Wal wal, {required int admittedGeneration}) async {
    wal.ownerUid ??= 'owner-1';
    added.add(wal);
  }

  @override
  Future<void Function()?> reserveStorageSpool(int bytes, {required int admittedGeneration}) async => () {};

  @override
  Future<bool> ensureStorageAdmission({required int bytes, required int admittedGeneration}) async => true;

  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) async => added.contains(wal);

  @override
  void releaseStorageAdmission(int bytes) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

const legacyTestFramesPerRecord = 100;

List<int> legacyTestRecord(int seq, {int? timestamp}) {
  final audio = <int>[];
  for (var i = 0; i < legacyTestFramesPerRecord; i++) {
    audio
      ..add(1)
      ..add(seq & 0xFF);
  }
  audio.addAll(List<int>.filled(440 - audio.length, 0));
  final ts = ByteData(4)..setUint32(0, timestamp ?? 1700000000 + seq, Endian.big);
  return [RingProtocol.notifyData, ...ts.buffer.asUint8List(), ...audio];
}

List<int> legacyTestReadBegin(int startSeq, int packetCount) {
  final bd = ByteData(13)
    ..setUint8(0, RingProtocol.notifyReadBegin)
    ..setUint64(1, startSeq, Endian.big)
    ..setUint32(9, packetCount, Endian.big);
  return bd.buffer.asUint8List();
}

List<int> legacyTestDone(int nextSeq) {
  final bd = ByteData(10)
    ..setUint8(0, RingProtocol.notifyDone)
    ..setUint8(1, 0)
    ..setUint64(2, nextSeq, Endian.big);
  return bd.buffer.asUint8List();
}

/// A caps-0 CV1 pendant on legacy firmware: 31-byte INFO, no ring id. 3.0.21
/// frees a window itself at DONE, leaving its confirmed position up to
/// [confirmLag] records behind; 3.0.20 frees only on the app's ADVANCE, which
/// is accepted at or above the read pointer and rejected below it.
class LegacyRingModel implements DeviceConnection {
  LegacyRingModel({required this.readSeq, required this.writeSeq, required this.firmware});

  int readSeq;
  int writeSeq;
  final String firmware;
  int epoch = 7;
  int confirmLag = 0;
  bool rtcValid = true;
  Duration recordDelay = Duration.zero;

  final reads = <(int, int?)>[];
  final advances = <int>[];
  final advanceStatuses = <int>[];
  final delivered = <int>[];

  /// Drop the link after this many records of the next read (then clears).
  int? dropAfterRecords;

  /// Send READ_BEGIN, then nothing: a pendant that stalls without a link loss.
  bool silentAfterBegin = false;

  void Function(List<int>)? _onBytes;
  StreamController<List<int>> _controller = StreamController<List<int>>.broadcast();

  RingInfo get info => RingInfo(
      readSeq: readSeq,
      writeSeq: writeSeq,
      capacityPackets: 1 << 20,
      droppedPackets: 0,
      packetSize: 444,
      advertisedCaps: 0,
      contractVersion: 0,
      ringId: null,
      infoBytes: 31);

  @override
  Future<RingInfo?> getRingInfo() async => info;

  @override
  Future<RingStatus?> getRingStatus() async =>
      RingStatus(usedBytes: 0, unreadPackets: writeSeq - readSeq, freeBytes: 0, rtcValid: rtcValid ? 1 : 0);

  @override
  Future<bool> supportsCaptureMute() async => true;

  @override
  Future<bool> readRingFromSeq(int startSeq, {int? packetCount, bool Function()? canStart}) async {
    if (canStart?.call() == false) return false;
    reads.add((startSeq, packetCount));
    final available = writeSeq - startSeq;
    final count = (packetCount == null || packetCount > available) ? available : packetCount;
    final dropAt = dropAfterRecords;
    dropAfterRecords = null;
    scheduleMicrotask(() async {
      _onBytes?.call(legacyTestReadBegin(startSeq, count));
      if (silentAfterBegin) return;
      for (var i = 0; i < count; i++) {
        if (dropAt != null && i == dropAt) {
          epoch++;
          await _controller.close();
          _controller = StreamController<List<int>>.broadcast();
          return;
        }
        delivered.add(startSeq + i);
        _onBytes?.call(legacyTestRecord(startSeq + i));
        if (recordDelay > Duration.zero) {
          await Future<void>.delayed(recordDelay);
        } else if (i % 50 == 49) {
          await Future<void>.delayed(Duration.zero);
        }
      }
      // storage.c: 3.0.21 sends DONE, then checkpoints a confirmed position.
      if (firmware == '3.0.21') readSeq = startSeq + count - confirmLag;
      _onBytes?.call(legacyTestDone(startSeq + count));
    });
    return true;
  }

  @override
  Future<bool> stopStorageSync() async => true;

  @override
  Future<RingCommandAck?> advanceRingCustody(int newReadSeq,
      {required int expectedEpoch, required int? expectedRingId}) async {
    if (expectedEpoch != epoch) return const RingCommandAck(status: RingProtocol.ackRingIdMismatch);
    advances.add(newReadSeq);
    final status = newReadSeq < readSeq || newReadSeq > writeSeq ? RingProtocol.ackSeqOutOfRange : RingProtocol.ackOk;
    if (status == RingProtocol.ackOk) readSeq = newReadSeq;
    advanceStatuses.add(status);
    return RingCommandAck(status: status);
  }

  @override
  Future<StreamSubscription?> getBleStorageBytesListener(
      {required void Function(List<int>) onStorageBytesReceived}) async {
    _onBytes = onStorageBytesReceived;
    return _controller.stream.listen((_) {});
  }

  @override
  int get ringCustodyEpoch => epoch;

  @override
  Future<void> get ringCustodyReady => Future.value();

  @override
  int get ringEffectiveCaps => 0;

  @override
  RingInfo? get lastRingInfo => info;

  @override
  bool get ringLivePersistEnabled => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
