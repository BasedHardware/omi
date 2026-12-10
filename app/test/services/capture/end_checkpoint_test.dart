// End checkpoint: the barrier that closes an End in the audio, the pendant's end marker, the batch
// upload tag and the End request headers (backend/docs/listen_pusher_pipeline/changes/
// 2026-11-30-end-checkpoint.md).
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/capture/end_checkpoint.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/wals/wal.dart';

void main() {
  group('pendant end marker', () {
    test('reads bytes 8-11 of a 12-byte double tap; older firmware and a zero marker give none', () {
      List<int> payload(int marker) => [
            2, 0, 0, 0, // double tap
            0, 0, 0, 0,
            marker & 0xFF, (marker >> 8) & 0xFF, (marker >> 16) & 0xFF, (marker >> 24) & 0xFF,
          ];
      expect(EndCheckpoint.markerFromButtonPayload(payload(0x00010000 | 0xABCD)), 0xABCD);
      expect(EndCheckpoint.markerFromButtonPayload(payload(0x00010000)), 0);
      expect(EndCheckpoint.markerFromButtonPayload(payload(0)), isNull, reason: 'no audio streaming');
      expect(EndCheckpoint.markerFromButtonPayload([2, 0, 0, 0, 0, 0, 0, 0]), isNull, reason: 'older firmware');
    });
  });

  group('closing packet', () {
    test('the pendant marker wins; else the last received packet plus 300 ms; none without pendant audio', () {
      expect(EndCheckpoint.target(pendantMarker: 7, lastReceivedPacket: 100), 7);
      expect(EndCheckpoint.target(lastReceivedPacket: 100), 100 + EndCheckpoint.fallbackPackets);
      expect(EndCheckpoint.target(lastReceivedPacket: 0xFFFA), (0xFFFA + EndCheckpoint.fallbackPackets) & 0xFFFF);
      expect(EndCheckpoint.target(), isNull);
    });

    test('packets close the End at or after the target, across the 16-bit wrap', () {
      final end = EndCheckpoint(endedAt: DateTime(2026, 11, 30), targetPacket: 0xFFFE);
      expect(end.closedBy(0xFFFD), isFalse);
      expect(end.closedBy(0xFFFE), isTrue);
      expect(end.closedBy(0x0003), isTrue, reason: 'wrapped past the target');
      expect(end.closedBy(0xFEFE), isFalse, reason: 'a packet from shortly before the target');
      expect(EndCheckpoint(endedAt: DateTime(2026, 11, 30)).closedBy(5), isTrue, reason: 'no target: now');
    });

    test('names how its closing packet was chosen', () {
      final at = DateTime(2026, 11, 30);
      final marked = EndCheckpoint.at(at, pendantMarker: 7, lastReceivedPacket: 100);
      expect((marked.barrier, marked.targetPacket), (EndBarrier.pendantMarker, 7));
      final estimated = EndCheckpoint.at(at, lastReceivedPacket: 100);
      expect((estimated.barrier, estimated.targetPacket), (EndBarrier.estimate, 100 + EndCheckpoint.fallbackPackets));
      final immediate = EndCheckpoint.at(at);
      expect((immediate.barrier, immediate.targetPacket), (EndBarrier.immediate, null));
    });

    test('completes once, with the lane that carried the closing packet', () async {
      final end = EndCheckpoint(endedAt: DateTime(2026, 11, 30), targetPacket: 1);
      end.complete(EndLane.live);
      end.complete(EndLane.batch);
      expect(await end.reached, EndLane.live);
      expect(end.lane, EndLane.live);
    });

    test('the socket frame names the End and the last frame position', () {
      final endedAt = DateTime.fromMillisecondsSinceEpoch(1796084377123);
      final frame =
          EndCheckpoint(endedAt: endedAt, endId: 'end-1').socketFrame(captureRoot: 'root-1', sourceFrame: 4242);
      expect(frame, {
        'type': 'end_checkpoint',
        'version': 1,
        'end_id': 'end-1',
        'barrier': 'immediate',
        'ended_at': 1796084377.123,
        'capture_root': 'root-1',
        'source_frame': 4242,
      });
    });
  });

  group('batch upload tag', () {
    tearDown(EndCheckpointUploads.clearForTesting);

    test('an upload of the file sealed at an End names it', () {
      EndCheckpointUploads.tag('mobile_batch/abc.bin', 'end-7');
      expect(EndCheckpointUploads.endIdFor(['/data/wals/mobile_batch/abc.bin']), 'end-7');
      expect(EndCheckpointUploads.endIdFor(['/data/wals/mobile_batch/other.bin']), isNull);
    });

    test('pending earlier uploads prevent the closing file from certifying a drained End', () {
      Wal batchWal(int start, WalStatus status) => Wal(
            timerStart: start,
            codec: BleAudioCodec.opus,
            seconds: 1,
            status: status,
            storage: WalStorage.disk,
            recordingSessionId: 'recording',
            filePath: 'audio_omimobilebatch_$start.bin',
          );
      final earlier = batchWal(100, WalStatus.uploaded);
      final closing = batchWal(101, WalStatus.miss);
      final later = batchWal(102, WalStatus.miss);
      EndCheckpointUploads.tag(closing.filePath!, 'end-7');
      clearEndTagForUncommittedPrefix(closing, [closing, later]);
      expect(EndCheckpointUploads.endIdFor([closing.filePath!]), 'end-7');
      final batches = nextSyncUploadBatch([earlier, closing], 102);
      expect(batches, [closing]);
      clearEndTagForUncommittedPrefix(closing, [earlier, closing, later]);
      expect(EndCheckpointUploads.endIdFor([closing.filePath!]), isNull);
      earlier.status = WalStatus.synced;
      EndCheckpointUploads.tag(closing.filePath!, 'end-8');
      clearEndTagForUncommittedPrefix(closing, [earlier, closing, later]);
      expect(EndCheckpointUploads.endIdFor([closing.filePath!]), 'end-8');
    });
  });

  group('End request', () {
    test('carries the End id and lane with the End time; without an End id, neither header', () async {
      Env.overrideApiBaseUrl('https://finish.test/');
      addTearDown(Env.clearApiBaseUrlOverride);
      final requests = <ApiRequest>[];
      Future<http.Response?> send(ApiRequest request) async {
        requests.add(request);
        return http.Response(jsonEncode({'conversation': null, 'messages': []}), 200);
      }

      final endedAt = DateTime.utc(2026, 12, 1, 0, 19, 37, 123);
      await processInProgressConversationOutcome(
          endedAt: endedAt,
          endId: 'end-9',
          endLane: EndLane.live,
          endBarrier: EndBarrier.pendantMarker,
          sendRequest: send);
      await processInProgressConversationOutcome(endedAt: endedAt, sendRequest: send);
      expect(requests[0].headers[endIdHeader], 'end-9');
      expect(requests[0].headers[endLaneHeader], 'live');
      expect(requests[0].headers[endBarrierHeader], 'pendant_marker');
      expect(requests[0].headers[endedAtHeader], '1796084377.123');
      expect(requests[1].headers.containsKey(endIdHeader), isFalse);
      expect(requests[1].headers.containsKey(endLaneHeader), isFalse);
    });

    test('carries the tap instant in its own header, beside or without the End time', () async {
      Env.overrideApiBaseUrl('https://finish.test/');
      addTearDown(Env.clearApiBaseUrlOverride);
      final requests = <ApiRequest>[];
      Future<http.Response?> send(ApiRequest request) async {
        requests.add(request);
        return http.Response(jsonEncode({'conversation': null, 'messages': []}), 200);
      }

      final tappedAt = DateTime.utc(2026, 12, 1, 0, 19, 36, 5);
      final endedAt = DateTime.utc(2026, 12, 1, 0, 19, 37, 123);
      expect(endTappedAtHeader, 'X-Omi-End-Tapped-At');
      expect(endTappedAtHeaders(null), isEmpty);
      expect(endTappedAtHeaders(tappedAt), {endTappedAtHeader: '1796084376.005'});
      // A phone in another time zone sends the same instant.
      expect(endTappedAtHeaders(tappedAt.toLocal()), {endTappedAtHeader: '1796084376.005'});

      await processInProgressConversationOutcome(endTappedAt: tappedAt, sendRequest: send);
      await processInProgressConversationOutcome(
          endTappedAt: tappedAt, endedAt: endedAt, endId: 'end-9', endLane: EndLane.live, sendRequest: send);
      await processInProgressConversationOutcome(endedAt: endedAt, sendRequest: send);
      // With every experiment off the tap is the only End header, and the body is what it always was.
      expect(requests[0].headers, {endTappedAtHeader: '1796084376.005'});
      expect(requests[0].body, '{}');
      // The End time and the checkpoint headers are exactly what they are without the tap.
      expect(requests[1].headers, {
        endedAtHeader: '1796084377.123',
        endIdHeader: 'end-9',
        endLaneHeader: 'live',
        endTappedAtHeader: '1796084376.005',
      });
      expect(requests[2].headers, {endedAtHeader: '1796084377.123'});
    });
  });
}
