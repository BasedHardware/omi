import 'dart:async';
import 'dart:typed_data';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';

import '../capture/scripted_device_connection.dart';
import 'journal_fixture.dart';

/// A pendant that also writes every live frame to its ring, and frees a record only on an advance it received.
class RingPendant extends ScriptedDeviceConnection {
  RingPendant(this.id, this.custody);

  static const framesPerRecord = 48; // Of [journalPacket]s: nine bytes each in 440.
  static const _ringId = 42;

  final String id;
  final PendantRingCustody custody;
  final _records = <List<int>>[];
  final _filling = <int>[];
  void Function(List<int>)? _storage;
  int _epoch = 0;
  int _readSeq = 0;

  /// Whether an advance still reaches the pendant.
  bool hears = true;

  int get unread => _records.length - _readSeq;

  Future<void> arrive() async {
    _epoch++;
    hears = true;
    Future<int?> advance(int seq) async =>
        (await advanceRingCustody(seq, expectedEpoch: _epoch, expectedRingId: _ringId))?.status;
    await custody.beginConnection(id, _epoch, lastRingInfo!,
        effectiveCaps: RingProtocol.capMaskV1, replayAdvance: advance, onAdvanceReady: advance);
    custody.setLivePersistEnabled(id, _epoch, true);
  }

  void leave() {
    hears = false;
    custody.endConnection(id, _epoch);
  }

  /// Sends [frame] live and writes it to the ring, with a live mark after each full record.
  void say(int frame) {
    final packet = journalPacket(frame);
    emitRawAudio([frame & 255, frame >> 8 & 255, 0, ...packet]);
    if (frame == 0) _mark(0);
    _filling.addAll([packet.length, ...packet]);
    if (_filling.length < framesPerRecord * 9) return;
    final time = ByteData(RingProtocol.timestampBytes)..setUint32(0, 1772366400 + frame ~/ 50);
    _records.add([...time.buffer.asUint8List(), ..._filling, ...List.filled(440 - _filling.length, 0)]);
    _filling.clear();
    _mark(frame + 1);
  }

  void _mark(int nextFrame) => custody.observeLiveMark(
      id, _epoch, LiveMarkNotification(ringId: _ringId, ringSeq: _records.length, liveIndex: nextFrame & 0xFFFF));

  @override
  RingInfo? get lastRingInfo => RingInfo(
        readSeq: _readSeq,
        writeSeq: _records.length,
        capacityPackets: 1 << 16,
        droppedPackets: 0,
        packetSize: RingProtocol.recordSize,
        advertisedCaps: RingProtocol.capMaskV1,
        contractVersion: 1,
        ringId: _ringId,
        infoBytes: 41,
      );
  @override
  Future<RingInfo?> getRingInfo() async => lastRingInfo;
  @override
  int get ringCustodyEpoch => _epoch;
  @override
  int get ringEffectiveCaps => RingProtocol.capMaskV1;
  @override
  Future<void> get ringCustodyReady async {}
  @override
  bool get ringLivePersistEnabled => true;
  @override
  Future<RingStatus?> getRingStatus() async =>
      RingStatus(usedBytes: 0, unreadPackets: unread, freeBytes: 0, rtcValid: 1);
  @override
  Future<BleAudioCodec> getAudioCodec() async => BleAudioCodec.opusFS320;
  @override
  Future<bool> stopStorageSync() async => true;

  @override
  Future<RingCommandAck?> advanceRingCustody(int newReadSeq,
      {required int expectedEpoch, required int? expectedRingId}) async {
    if (!hears) return null;
    if (newReadSeq > _readSeq) _readSeq = newReadSeq;
    return const RingCommandAck(status: RingProtocol.ackOk);
  }

  @override
  Future<StreamSubscription?> getBleStorageBytesListener(
      {required void Function(List<int>) onStorageBytesReceived}) async {
    _storage = onStorageBytesReceived;
    return const Stream<void>.empty().listen(null);
  }

  @override
  Future<bool> readRingFromSeq(int startSeq, {int? packetCount, bool Function()? canStart}) async {
    final end = packetCount == null ? _records.length : startSeq + packetCount;
    final begin = ByteData(13)
      ..setUint8(0, RingProtocol.notifyReadBegin)
      ..setUint64(1, startSeq)
      ..setUint32(9, end - startSeq);
    final done = ByteData(10)
      ..setUint8(0, RingProtocol.notifyDone)
      ..setUint64(2, end);
    Timer.run(() {
      _storage!(begin.buffer.asUint8List());
      for (final record in _records.getRange(startSeq, end)) {
        _storage!([RingProtocol.notifyData, ...record]);
      }
      _storage!(done.buffer.asUint8List());
    });
    return true;
  }
}
