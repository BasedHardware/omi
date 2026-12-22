import 'dart:async';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/pendant_journal/store.dart';
import 'package:omi/services/pendant_journal/transport.dart';
import 'package:omi/services/telemetry/capture_intervals.dart';

void main() {
  const owner = 'synthetic-owner';
  final key = (owner: owner, device: 'ab' * 32, epoch: 'cd' * 16, generation: 1);
  late Directory dir;
  late PendantJournalStore store;
  late CaptureIntervals counts;
  late int now;
  late bool enabled;

  void boot({int consent = 1000}) {
    store = PendantJournalStore.open('${dir.path}/journal');
    final file = File('${dir.path}/counts');
    counts = CaptureIntervals.active = CaptureIntervals(
      owner: owner,
      consent: consent,
      now: () => now,
      eligible: () => enabled,
      pendingRanges: () => store.pendingRanges(owner),
      pendingWals: () => null,
      saved: file.existsSync() ? file.readAsStringSync() : '',
      save: (data) async {
        file.writeAsStringSync(data, flush: true);
        return true;
      },
    );
  }

  void restart({int consent = 1000}) {
    store.dispose();
    now += 60000;
    boot(consent: consent);
  }

  setUp(() {
    dir = Directory.systemTemp.createTempSync('counts-');
    enabled = true;
    now = 2000;
    boot();
  });
  tearDown(() {
    CaptureIntervals.active = null;
    store.dispose();
    dir.deleteSync(recursive: true);
  });

  test('only a witnessed silent subscription reports zero after restart', () {
    expect(counts.intervals(1000, now), isEmpty);
    counts.listen(owner, true);
    now += 15000;
    counts.listen(owner, false);
    restart();
    expect(counts.intervals(1000, now).single, {
      'start_ms': 2000,
      'end_ms': 17000,
      'ble_frames': 0,
      'persisted_frames': 0,
      'pending_ranges': 0,
      'upload_attempts': 0,
      'receipts': 0,
    });
    counts.listen(owner, true);
    now += 60000; // No callbacks or continuity witnesses while suspended.
    counts.checkpoint(boundary: true);
    expect(counts.intervals(17000, now), isEmpty);
    restart(consent: now);
    expect(counts.intervals(1000, now), isEmpty);
  });

  test('foreign, revoked and unreadable evidence is unavailable', () {
    counts.listen('other', true);
    now += 15000;
    counts.transfer('other', attempts: 1);
    counts.checkpoint();
    enabled = false;
    counts.listen(owner, true);
    now += 15000;
    counts.transfer(owner, persisted: 1);
    enabled = true;
    restart();
    expect(counts.intervals(1000, now), isEmpty);
    File('${dir.path}/counts').writeAsStringSync('broken');
    restart();
    expect(counts.intervals(1000, now), isEmpty);
  });

  test('background checkpoints freeze counts without claiming the unwitnessed gap', () {
    counts.listen(owner, true);
    counts.receivedFrame(owner);
    now += 15000;
    counts.checkpoint(boundary: true);
    final paused = now;
    now += 120000;
    counts.checkpoint(boundary: true);
    counts.receivedFrame(owner);
    counts.journaledFrame(owner);
    now += 15000;
    counts.listen(owner, false);
    restart();
    final rows = counts.intervals(1000, now);
    expect(rows.length, 2);
    expect(rows.first['end_ms'], paused);
    expect(rows.first['persisted_frames'], 0);
    expect(rows.last['start_ms'], paused + 120000);
    expect(rows.last['persisted_frames'], 1);
    expect(counts.intervals(paused, now), [rows.last]);
  });

  test('repeated checkpoints are bounded and cannot cross a scheduled watermark', () {
    counts.listen(owner, true);
    for (var i = 0; i < 193; i++) {
      now += 15000;
      counts.checkpoint(boundary: true);
    }
    final cutoff = now;
    now += 15000;
    counts.checkpoint();
    restart();
    expect(counts.intervals(1000, now).length, 192);
    expect(counts.intervals(cutoff, now).single['start_ms'], cutoff);
  });

  for (final lostReply in [false, true]) {
    test('restart after ${lostReply ? "lost receipt" : "suspended upload"} drains each range once', () async {
      final source = store.start(key);
      counts.listen(owner, true);
      for (var i = 0; i < 100; i++) {
        counts.receivedFrame(owner);
        expect(store.append(source, i, 0, [0xf8, 0xff, 0xfe]), isTrue);
        counts.journaledFrame(owner);
        now += 20;
      }

      final accepted = <int>{};
      final puts = <int>[];
      var suspended = true;
      final offered = Completer<void>();
      final resume = Completer<void>();
      Future<dynamic> send(Map<String, dynamic> request, bool socket) async {
        final rows = request['leaves'] as List;
        if (request['operation'] == 'put') {
          if (suspended && !lostReply) throw const SocketException('suspended');
          for (final row in rows) {
            final start = row['start'] as int;
            puts.add(start);
            accepted.add(start);
          }
          if (suspended) throw const SocketException('lost reply');
        } else if (!suspended) {
          offered.complete();
          await resume.future;
        }
        return {
          ...request,
          'leaves': [
            for (final row in rows) {...row as Map, 'state': accepted.contains(row['start']) ? 'stored' : 'missing'}
          ],
        };
      }

      var replay = JournalReplay();
      Future<bool> drain() =>
          replay.sendNext(store, owner, 1, live: suspended, authorized: () => true, socket: suspended, send: send);
      await expectLater(drain(), throwsA(isA<SocketException>()));
      restart();
      replay = JournalReplay();
      suspended = false;
      expect(store.pendingFrames(owner), 100);
      expect(counts.intervals(1000, now).single, {
        'start_ms': 2000,
        'end_ms': 4000,
        'ble_frames': 100,
        'persisted_frames': 100,
        'pending_ranges': 2,
        'upload_attempts': 1,
        'receipts': 0,
      });
      final recovery = drain();
      await offered.future;
      expect(await drain(), isFalse); // concurrent reconnect
      resume.complete();
      expect(await recovery, isTrue);
      expect(puts, [0, 50]);
      expect(store.pendingFrames(owner), 0);
      restart();
      expect(await drain(), isFalse);
      final after = counts.intervals(1000, now).last;
      expect(after['ble_frames'], isNull); // upload-only, no subscription
      expect(after['receipts'], 2);
      expect(after['pending_ranges'], 0);
      expect(after['upload_attempts'], lostReply ? 0 : 1);
    });
  }
}
