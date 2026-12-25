import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/pendant_journal/store.dart';
import 'package:omi/services/telemetry/capture_intervals.dart';

void main() {
  const owner = 'synthetic-owner';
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
}
