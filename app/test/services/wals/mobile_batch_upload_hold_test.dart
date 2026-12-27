import 'dart:async';
import 'dart:io';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/silence_arm.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/experiments/mobile_batch_upload_hold_gate.dart';
import 'package:omi/services/experiments/locked_park_v2.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/mobile_batch_upload_hold.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/upload_trace.dart';
import 'package:omi/services/wals/wal.dart';

import '../../support/custody_test_helpers.dart';

final _start = DateTime.utc(2026, 11, 25);

Wal _wal(int id, int seconds, {String session = 'recording'}) {
  final start = _start.millisecondsSinceEpoch ~/ 1000 + id;
  return Wal(
    timerStart: start,
    seconds: seconds,
    totalFrames: seconds * BleAudioCodec.opus.getFramesPerSecond(),
    codec: BleAudioCodec.opus,
    device: 'omimobilebatch$id',
    filePath: 'audio_omimobilebatch${id}_opus_16000_1_fs160_$start.bin',
    recordingSessionId: session,
    status: WalStatus.miss,
    storage: WalStorage.disk,
    ownerProven: true, // A recovered row is sent only with it.
  );
}

void _publish(MobileBatchUploadHold hold, Wal wal) {
  hold.sealed(wal);
  expect(hold.published(wal), isTrue);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('sealed decisions survive flag changes, retries and restoring preferences without mixing arms', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    bool? answer;
    final writes = <Future<void>>[];
    final hold = MobileBatchUploadHold(
      enabled: () => true,
      silenceEnabled: () => answer,
      rememberArm: (name, arm) async {
        final write = SilenceArm.remember(name, arm);
        writes.add(write);
        await write;
      },
      wake: () {},
      now: () => _start,
    );
    final unknown = _wal(101, 2);
    final control = _wal(102, 2);
    final treatment = _wal(103, 2);
    _publish(hold, unknown);
    answer = false;
    _publish(hold, control);
    answer = true;
    _publish(hold, treatment);
    hold.captureEnded('recording');
    hold.dispose();
    await Future.wait(writes);
    answer = false;
    final files = [unknown, control, treatment].map((w) => File('/documents/${w.filePath}')).toList();
    expect(SilenceArm.headers([files.last]), {SilenceArm.header: 'treatment'});
    await SharedPreferencesUtil.rawPreferences!.reload();
    await SilenceArm.remember(treatment.filePath!, false);
    expect(SilenceArm.headers([files.last]), {SilenceArm.header: 'treatment'});
    expect(SilenceArm.headers([files[1]]), {SilenceArm.header: 'control'});
    expect(SilenceArm.headers([files.first]), isEmpty);
    expect(SilenceArm.headers(files), isEmpty);
    expect(nextSyncUploadBatch([control, treatment], _start.millisecondsSinceEpoch ~/ 1000 + 110), hasLength(1));
  });

  test('later flag enable cannot shorten an earlier control or unknown hold', () {
    fakeAsync((time) {
      bool? answer;
      final hold = MobileBatchUploadHold(
        enabled: () => true,
        silenceEnabled: () => answer,
        wake: () {},
        now: () => _start.add(time.elapsed),
      );
      final unknown = _wal(1, 2);
      final control = _wal(2, 2);
      final treatment = _wal(3, 2);
      _publish(hold, unknown);
      answer = false;
      _publish(hold, control);
      answer = true;
      _publish(hold, treatment);
      hold.silenceChanged('recording', _start);
      time.elapse(const Duration(seconds: 15));
      expect(hold.isHeld(treatment), isFalse);
      expect(hold.isHeld(control), isTrue);
      expect(hold.isHeld(unknown), isTrue);
      hold.dispose();
    });
  });

  test('background radio proxy input for ten isolated utterances 30s apart', () {
    for (final enabled in [false, true]) {
      fakeAsync((time) {
        final wakes = <int>[];
        final hold = MobileBatchUploadHold(
          enabled: () => true,
          foreground: false,
          silenceEnabled: () => enabled,
          wake: () => wakes.add(time.elapsed.inSeconds),
          now: () => _start.add(time.elapsed),
        );
        for (var i = 0; i < 10; i++) {
          final speech = _start.add(time.elapsed);
          hold.silenceChanged('recording', null);
          time.elapse(const Duration(seconds: 2));
          _publish(hold, _wal(i, 30));
          hold.silenceChanged('recording', speech);
          time.elapse(const Duration(seconds: 28));
        }
        expect(wakes, enabled ? List.generate(10, (i) => 25 + 30 * i) : [272]);
        expect(time.nonPeriodicTimerCount, 0);
      });
    }
  });

  for (final (foreground, preview, seconds, header) in [
    (false, false, 25, 'bg300'),
    (true, true, 15, 'fg_preview300'),
    (true, false, 15, 'fg60'),
  ]) {
    test('quiet $header recording wakes once at ${seconds}s from speech', () {
      fakeAsync((time) {
        var wakes = 0;
        var refreshes = 0;
        final hold = MobileBatchUploadHold(
          enabled: () => true,
          silenceEnabled: () => true,
          foreground: foreground,
          wake: () => wakes++,
          now: () => _start.add(time.elapsed),
          refreshFlags: () async {
            refreshes++;
          },
        )..setPreview(preview);
        final other = _wal(3, 4, session: 'other');
        _publish(hold, other);
        _publish(hold, _wal(1, 10));
        time.elapse(const Duration(seconds: 2));
        final tail = _wal(2, 2);
        hold.sealed(tail);
        hold.silenceChanged('recording', _start);
        time.elapse(const Duration(seconds: 10));
        hold.published(tail);
        time.elapse(Duration(milliseconds: (seconds - 12) * 1000 - 1));
        expect(wakes, 0);
        time.elapse(const Duration(milliseconds: 1));
        expect(wakes, 1);
        expect(hold.isHeld(other), isTrue);
        expect(hold.isHeld(tail), isFalse);
        expect(hold.label(tail), header);
        expect(refreshes, foreground ? 1 : 0);
        hold.dispose();
      });
    });
  }

  test('explicit Finish releases a quiet recording immediately without a second wake', () {
    fakeAsync((time) {
      var wakes = 0;
      final hold = MobileBatchUploadHold(
        enabled: () => true,
        silenceEnabled: () => true,
        wake: () => wakes++,
        now: () => _start.add(time.elapsed),
      );
      final wal = _wal(1, 5);
      time.elapse(const Duration(seconds: 2));
      _publish(hold, wal);
      hold.silenceChanged('recording', _start);
      hold.captureEnded('recording');
      expect(wakes, 1);
      expect(hold.releaseFor(wal)?.releasedAtMs, _start.add(time.elapsed).millisecondsSinceEpoch);
      time.elapse(const Duration(seconds: 30));
      expect(wakes, 1);
    });
  });

  test('speech resumption cancels quiet release and rollback restores background deadline', () {
    fakeAsync((time) {
      var enabled = true;
      var wakes = 0;
      final hold = MobileBatchUploadHold(
        enabled: () => true,
        silenceEnabled: () => enabled,
        foreground: false,
        wake: () => wakes++,
        now: () => _start.add(time.elapsed),
      );
      _publish(hold, _wal(1, 5));
      hold.silenceChanged('recording', _start);
      time.elapse(const Duration(seconds: 20));
      hold.silenceChanged('recording', null);
      time.elapse(const Duration(seconds: 10));
      expect(wakes, 0);
      hold.silenceChanged('recording', _start.add(time.elapsed));
      enabled = false;
      time.elapse(const Duration(seconds: 269));
      expect(wakes, 0);
      time.elapse(const Duration(seconds: 1));
      expect(wakes, 1);
    });
  });

  test('overdue quiet tail waits for durable publication, failure never wakes', () {
    fakeAsync((time) {
      var wakes = 0;
      final hold = MobileBatchUploadHold(
        enabled: () => true,
        silenceEnabled: () => true,
        wake: () => wakes++,
        now: () => _start.add(time.elapsed),
      );
      final tail = _wal(1, 5);
      final failed = _wal(2, 3);
      hold.sealed(tail);
      hold.sealed(failed);
      hold.silenceChanged('recording', _start);
      time.elapse(const Duration(seconds: 31));
      hold.forget(failed);
      expect(wakes, 0);
      expect(hold.published(tail), isTrue);
      expect(wakes, 1);
      expect(time.nonPeriodicTimerCount, 0);
    });
  });

  test('release clocks stay per WAL through delayed publication', () {
    fakeAsync((time) {
      var inFlight = false;
      var wakes = 0;
      final hold = MobileBatchUploadHold(
        enabled: () => true,
        wake: () => wakes++,
        now: () => _start.add(time.elapsed),
        transferInFlight: () => inFlight,
      );
      final first = _wal(1, 7);
      final second = _wal(2, 7);
      final delayed = _wal(3, 7);
      _publish(hold, first);
      time.elapse(const Duration(seconds: 5));
      _publish(hold, second);
      hold.sealed(delayed);

      inFlight = true;
      time.elapse(const Duration(seconds: 5));
      hold.captureEnded('recording');
      final releaseAt = _start.add(const Duration(seconds: 10)).millisecondsSinceEpoch;
      expect(wakes, 1);
      for (final wal in [first, second]) {
        expect(hold.releaseFor(wal)?.releasedAtMs, releaseAt);
        expect(hold.releaseFor(wal)?.overlapAtMs, releaseAt);
      }
      expect(hold.releaseFor(delayed)?.releasedAtMs, releaseAt);
      expect(hold.releaseFor(delayed)?.overlapAtMs, isNull);

      time.elapse(const Duration(seconds: 20));
      expect(hold.published(delayed), isTrue);
      expect(wakes, 2);
      expect(hold.releaseFor(delayed)?.releasedAtMs, releaseAt);
      expect(hold.releaseFor(delayed)?.overlapAtMs, releaseAt + 20000);
      expect(hold.releaseFor(_wal(4, 7)), isNull);
    });
  });

  test('hold gate uses the registered mobile flag key', () {
    final registry = File('../config/feature-flags.yaml').readAsStringSync();
    expect(registry, contains('"key":"${MobileBatchUploadHoldGate.enabledFlag}"'));
    expect(registry, contains('"key":"${MobileBatchSilenceReleaseGate.enabledFlag}"'));
    expect(MobileBatchUploadHoldGate.enabledFlag, 'mobile-batch-upload-hold');
  });

  for (final (foreground, preview, limit, label) in [
    (false, false, 300, 'bg300'),
    (true, true, 300, 'fg_preview300'),
    (true, false, 60, 'fg60'),
  ]) {
    test('$label releases at $limit seconds of sealed session audio', () {
      fakeAsync((time) {
        var wakes = 0;
        final hold = MobileBatchUploadHold(
          enabled: () => true,
          wake: () => wakes++,
          now: () => _start.add(time.elapsed),
          foreground: foreground,
        )..setPreview(preview);
        final files = [for (var i = 0; i < limit ~/ 30; i++) _wal(i, i == 0 ? 29 : 30)];
        for (final file in files) {
          _publish(hold, file);
        }
        expect(wakes, 0);
        expect(files.every(hold.isHeld), isTrue);
        final otherSession = _wal(100, 1, session: 'other');
        _publish(hold, otherSession);
        expect(wakes, 0);

        _publish(hold, _wal(99, 1));
        expect(wakes, 1);
        expect(files.any(hold.isHeld), isFalse);
        expect(files.map(hold.label).toSet(), {label});
        expect(hold.isHeld(otherSession), isTrue);
        hold.clear();
      });
    });
  }

  test('foreground transition releases even a file whose index write is in flight', () {
    fakeAsync((time) {
      var wakes = 0;
      final hold = MobileBatchUploadHold(
        enabled: () => true,
        wake: () => wakes++,
        now: () => _start.add(time.elapsed),
        foreground: false,
      );
      final older = _wal(1, 8);
      final publishing = _wal(2, 3);
      _publish(hold, older);
      hold.sealed(publishing);
      hold.setForeground(true);
      expect(wakes, 1);
      expect(hold.isHeld(older), isFalse);
      expect(hold.label(older), 'bg300');
      expect(hold.published(publishing), isTrue);
      expect(wakes, 2);
      expect(hold.label(publishing), 'bg300');

      final newFile = _wal(3, 2);
      _publish(hold, newFile);
      expect(hold.isHeld(newFile), isTrue);
      hold.clear();
    });
  });

  test('capture end releases only that recording and still holds new audio', () {
    fakeAsync((time) {
      var wakes = 0;
      final hold = MobileBatchUploadHold(enabled: () => true, wake: () => wakes++, now: () => _start.add(time.elapsed));
      final ending = _wal(1, 7);
      final unrelated = _wal(2, 7, session: 'other');
      _publish(hold, ending);
      _publish(hold, unrelated);
      hold.captureEnded('recording');
      expect(wakes, 1);
      expect(hold.isHeld(ending), isFalse);
      expect(hold.isHeld(unrelated), isTrue);
      final reopened = _wal(3, 7);
      _publish(hold, reopened);
      expect(hold.isHeld(reopened), isTrue);
      hold.clear();
    });
  });

  test('an idle session wakes at the oldest seal deadline', () {
    fakeAsync((time) {
      var wakes = 0;
      final hold = MobileBatchUploadHold(enabled: () => true, wake: () => wakes++, now: () => _start.add(time.elapsed));
      final first = _wal(1, 12);
      final second = _wal(2, 8);
      _publish(hold, first);
      time.elapse(const Duration(seconds: 30));
      _publish(hold, second);
      time.elapse(const Duration(seconds: 29));
      expect(wakes, 0);
      time.elapse(const Duration(seconds: 1));
      expect(wakes, 1);
      expect([first, second].any(hold.isHeld), isFalse);
    });
  });

  test('preview becoming unavailable re-evaluates the oldest seal against 60 seconds', () {
    fakeAsync((time) {
      var wakes = 0;
      final hold = MobileBatchUploadHold(enabled: () => true, wake: () => wakes++, now: () => _start.add(time.elapsed))
        ..setPreview(true);
      final file = _wal(1, 29);
      _publish(hold, file);
      time.elapse(const Duration(seconds: 65));
      expect(wakes, 0);
      hold.setPreview(false);
      expect(wakes, 1);
      expect(hold.label(file), 'fg60');
    });
  });

  test('disabled holds use the immediate seal wake and the next tick releases queued files', () {
    fakeAsync((time) {
      var enabled = false;
      var wakes = 0;
      final hold = MobileBatchUploadHold(
        enabled: () => enabled,
        wake: () => wakes++,
        now: () => _start.add(time.elapsed),
      );
      final immediate = _wal(1, 7);
      hold.sealed(immediate);
      expect(hold.published(immediate), isFalse, reason: 'the existing publish path wakes immediately');
      expect(hold.isHeld(immediate), isFalse);
      expect(hold.label(immediate), 'none');
      enabled = true;
      final held = _wal(2, 7);
      _publish(hold, held);
      enabled = false;
      time.elapse(const Duration(seconds: 15));
      expect(wakes, 1);
      expect(hold.isHeld(held), isFalse);
      expect(hold.label(held), 'none');
    });
  });

  for (final rollback in [false, true]) {
    test('battery-RC4 background holds wait for release or resume, rollback=$rollback', () {
      LockedParkV2.disabledForTesting = rollback;
      addTearDown(() => LockedParkV2.disabledForTesting = null);
      fakeAsync((time) {
        var checks = 0, wakes = 0;
        final hold = MobileBatchUploadHold(
          enabled: () {
            checks++;
            return true;
          },
          wake: () => wakes++,
          foreground: false,
          now: () => _start.add(time.elapsed),
        );
        _publish(hold, _wal(1, 7));
        checks = 0;
        time.elapse(const Duration(seconds: 59));
        expect(checks, rollback ? 3 : 0);
        expect(wakes, 0);
        hold.setForeground(true);
        hold.setForeground(true);
        time.elapse(const Duration(minutes: 6));
        expect(wakes, 1);
        expect(time.nonPeriodicTimerCount, 0);
      });
    });
  }

  test('in the background held files never fetch flags and still release at the cap', () {
    fakeAsync((time) {
      var wakes = 0;
      var refreshes = 0;
      final hold = MobileBatchUploadHold(
        enabled: () => true,
        wake: () => wakes++,
        now: () => _start.add(time.elapsed),
        refreshFlags: () async => refreshes++,
      )..setPreview(true);
      _publish(hold, _wal(1, 7));
      expect(refreshes, 1);
      hold.setForeground(false);
      time.elapse(const Duration(seconds: 299));
      _publish(hold, _wal(2, 7));
      expect(refreshes, 1);
      expect(wakes, 0);
      time.elapse(const Duration(seconds: 1));
      expect(wakes, 1);
    });
  });

  test('held files refresh the kill switch at most once a minute and release as soon as refresh completes', () {
    fakeAsync((time) {
      var enabled = true;
      var wakes = 0;
      final refreshes = <Duration>[];
      final disableRefresh = Completer<void>();
      final hold = MobileBatchUploadHold(
        enabled: () => enabled,
        wake: () => wakes++,
        now: () => _start.add(time.elapsed),
        refreshFlags: () async {
          refreshes.add(time.elapsed);
          if (refreshes.length == 2) {
            await disableRefresh.future;
            enabled = false;
          }
        },
      )..setPreview(true);
      final file = _wal(1, 7);
      _publish(hold, file);
      time.elapse(const Duration(seconds: 59));
      expect(refreshes, [Duration.zero]);
      time.elapse(const Duration(seconds: 1));
      expect(refreshes, [Duration.zero, const Duration(minutes: 1)]);
      expect(hold.isHeld(file), isTrue);

      disableRefresh.complete();
      time.flushMicrotasks();
      expect(wakes, 1);
      expect(hold.isHeld(file), isFalse);
      time.elapse(const Duration(minutes: 2));
      expect(refreshes, hasLength(2));
    });
  });

  test('a buffer closing after hold disposal publishes its final WAL without rearming the hold', () async {
    final directory = await custodyDirectory();
    addTearDown(() => directory.delete(recursive: true));
    var wakes = 0;
    var refreshes = 0;
    final hold = MobileBatchUploadHold(
      enabled: () => true,
      wake: () => wakes++,
      refreshFlags: () async => refreshes++,
    );
    addTearDown(hold.dispose);
    final published = <Wal>[];
    final buffer = MobileBatchBuffer(
      directory: directory,
      onSealed: hold.sealed,
      publish: (wal) async {
        published.add(wal);
        expect(hold.published(wal), isFalse);
      },
    );
    expect(buffer.append([1], uid: 'owner', codec: BleAudioCodec.opus, now: _start, recordingSessionId: 'r'), isTrue);
    hold.dispose();
    await buffer.close();

    expect(published, hasLength(1));
    expect(hold.isHeld(published.single), isFalse);
    expect(published.single.mobileBatchHold, isNull);
    expect(refreshes, 0);
    expect(wakes, 0);
  });

  for (final (seconds, count, firstBatchSize) in [(55, 6, 5), (14, 22, 20)]) {
    test('one hold release drains every file with $firstBatchSize files in the first bounded request', () {
      fakeAsync((time) {
        final hold = MobileBatchUploadHold(
          enabled: () => true,
          wake: () {},
          now: () => _start.add(time.elapsed),
          foreground: false,
        );
        final files = [for (var i = 0; i < count; i++) _wal(i, seconds)];
        for (final file in files) {
          _publish(hold, file);
        }
        final pending = files.where((file) => !hold.isHeld(file)).toList();
        expect(pending, hasLength(count));
        final now = _start.millisecondsSinceEpoch ~/ 1000 + count;
        final first = nextSyncUploadBatch(pending, now, holdLabel: hold.label);
        expect(first, hasLength(firstBatchSize));
        expect(first.fold(0, (sum, wal) => sum + wal.seconds), lessThanOrEqualTo(300));
        expect(first, hasLength(lessThanOrEqualTo(20)));
        pending.removeWhere(first.contains);
        expect(nextSyncUploadBatch(pending, now, holdLabel: hold.label), hasLength(count - firstBatchSize));
      });
    });
  }

  test('restart re-scans sealed files whose journal had not yet been retired', () async {
    final directory = await Directory.systemTemp.createTemp('batch_hold_restart_');
    addTearDown(() => directory.delete(recursive: true));
    final before = MobileBatchUploadHold(enabled: () => true, wake: () {}, now: () => _start);
    addTearDown(before.clear);
    final journal = MobileBatchBuffer(
      directory: directory,
      onSealed: before.sealed,
      publish: (wal) async {
        expect(before.isHeld(wal), isTrue);
        throw StateError('interrupted before index commit');
      },
    );
    final frames = [
      [1, 2, 3],
      [4, 5, 6],
    ];
    for (var i = 0; i < frames.length; i++) {
      expect(
        journal.append(frames[i],
            uid: 'owner', codec: BleAudioCodec.opus, now: _start.add(Duration(seconds: i)), recordingSessionId: 'a'),
        isTrue,
      );
      journal.seal();
    }
    await journal.pending;
    final recovered = await MobileBatchBuffer.recover(directory, []);
    recovered.sort((a, b) => a.timerStart.compareTo(b.timerStart));
    expect(recovered, hasLength(2));
    final after = MobileBatchUploadHold(enabled: () => true, wake: () {}, now: () => _start);
    for (var i = 0; i < recovered.length; i++) {
      final wal = recovered[i];
      expect(wal.totalFrames, 1);
      expect(wal.ownerUid, 'owner');
      expect(wal.status, WalStatus.miss);
      expect(after.isHeld(wal), isFalse);
      expect(await File('${directory.path}/${wal.filePath}').readAsBytes(), [3, 0, 0, 0, ...frames[i]]);
    }
    expect(await MobileBatchBuffer.recover(directory, recovered), hasLength(2));
  });

  test('a new drain uploads held files from the durable WAL index after restart', () async {
    final directory = await custodyDirectory();
    addTearDown(() => directory.delete(recursive: true));
    final requests = <List<String>>[];
    final claims = <bool>[];
    final traces = <UploadTraceSnapshot?>[];
    final gate = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      fairUseStatusLoader: () async => {'stage': 'none'},
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        requests.add(files.map((file) => file.uri.pathSegments.last).toList());
        claims.add(claimLiveCapture);
        traces.add(UploadTrace.instance.take(files.first.path));
        return UploadFilesResult.queued('synthetic-job');
      },
    );
    final before = MobileBatchUploadHold(enabled: () => true, wake: () {}, now: () => _start);
    addTearDown(before.clear);
    final ledger = await custodyLedger(gate: gate, now: () => _start)
      ..mobileBatchUploadHold = before;
    final buffer = MobileBatchBuffer(
      directory: directory,
      onSealed: before.sealed,
      publish: (wal) async {
        wal.conversationId = 'shared-conversation';
        await ledger.addExternalWal(wal, admittedGeneration: ledger.sessionGeneration);
        expect(await ledger.hasDurableWal(wal, admittedGeneration: ledger.sessionGeneration), isTrue);
        expect(before.published(wal), isTrue);
      },
    );
    expect(buffer.append([1], uid: 'owner', codec: BleAudioCodec.opus, now: _start, recordingSessionId: 'r'), isTrue);
    buffer.seal();
    expect(
        buffer.append([2], uid: 'owner', codec: BleAudioCodec.opus, now: _start, recordingSessionId: 'ready'), isTrue);
    await buffer.close();
    before.captureEnded('ready');
    await ledger.syncAll();
    final wals = await ledger.getAllWals();
    final ready = wals.singleWhere((wal) => wal.recordingSessionId == 'ready');
    final file = wals.singleWhere((wal) => wal.recordingSessionId == 'r');
    expect(requests, [
      [ready.filePath]
    ]);
    expect(claims, [false], reason: 'a held sibling must still prevent an immutable partial capture claim');
    expect(file.status, WalStatus.miss);
    expect(await File('${directory.path}/${file.filePath}.batch-journal').exists(), isFalse);

    final after = MobileBatchUploadHold(enabled: () => true, wake: () {}, now: () => _start);
    final restarted = await custodyLedger(gate: gate, now: () => _start)
      ..mobileBatchUploadHold = after;
    final reloaded = (await restarted.getAllWals()).singleWhere((wal) => wal.filePath == file.filePath);
    expect(reloaded.recoveredMobileBatchHold, isTrue);
    reloaded.recoveredMobileBatchHold = false; // Simulate a bad reported label.
    await restarted.syncAll();
    expect(requests, [
      [ready.filePath],
      [file.filePath],
    ]);
    expect((await restarted.getAllWals()).every((wal) => wal.status == WalStatus.uploaded), isTrue);
    expect(traces.last?.holdState, 'fg60');
    expect(traces.first?.recovered, isFalse);
    expect(traces.first?.journalRecovery, WalJournalRecovery.fresh);
    expect(traces.last?.recovered, isFalse);
    expect(traces.last?.journalRecovery, WalJournalRecovery.recovered);
    expect(traces.last?.holdSealedAtMs, _start.millisecondsSinceEpoch);
    expect(traces.first?.holdDurationMs, 0);
    expect(traces.first?.holdReleasedAtMs, _start.millisecondsSinceEpoch);
    expect(traces.last?.holdDurationMs, isNull);
    expect(traces.last?.holdReleasedAtMs, isNull);
    expect(await File('${directory.path}/${file.filePath}').readAsBytes(), [1, 0, 0, 0, 1]);
  });

  for (final (name, single, missing, hasSeal, previousHold) in [
    ('batch after restart', false, false, true, false),
    ('mixed index after restart', false, true, false, false),
    ('single-file retry after restart', true, false, true, false),
    ('legacy single-file retry after restart', true, true, false, false),
    ('batch released by the kill switch', false, false, false, true),
    ('single-file retry after the kill switch', true, false, false, true),
  ]) {
    test('$name supplies seal age only for a matching explicit none state', () async {
      final directory = await custodyDirectory();
      addTearDown(() => directory.delete(recursive: true));
      final fileCounts = <int>[];
      final traces = <UploadTraceSnapshot?>[];
      final now = _start.add(const Duration(minutes: 2));
      final gate = SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        fairUseStatusLoader: () async => {'stage': 'none'},
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          fileCounts.add(files.length);
          traces.add(UploadTrace.instance.take(files.first.path));
          return UploadFilesResult.queued('synthetic-job');
        },
      );
      final ledger = await custodyLedger(gate: gate, now: () => now);
      var holdEnabled = previousHold;
      final hold = MobileBatchUploadHold(
        enabled: () => holdEnabled,
        wake: () {},
        foreground: false,
        now: () => _start.add(const Duration(seconds: 90)),
      );
      addTearDown(hold.clear);
      if (previousHold) ledger.mobileBatchUploadHold = hold;
      final oldestStamp = _start.add(const Duration(seconds: 90)).millisecondsSinceEpoch;
      final oldest = _wal(1, 30)..sealedAtMs = single && missing ? null : oldestStamp;
      final later = _wal(31, 30)
        ..sealedAtMs = missing ? null : _start.add(const Duration(seconds: 70)).millisecondsSinceEpoch;
      for (final wal in [oldest, if (!single) later]) {
        await File('${directory.path}/${wal.filePath}').writeAsBytes([1, 0, 0, 0, 1]);
        await ledger.addExternalWal(wal, admittedGeneration: ledger.sessionGeneration);
        if (previousHold) _publish(hold, wal);
      }
      final uploader = previousHold ? ledger : await custodyLedger(gate: gate, now: () => now);
      holdEnabled = false;
      hold.tick();
      if (single) {
        await uploader.syncWal(wal: (await uploader.getAllWals()).single);
      } else {
        await uploader.syncAll();
      }
      expect(fileCounts, [single ? 1 : 2]);
      final headers = UploadTrace(now: () => now).holdHeadersAtSend(traces.single, holdEnabled: false);
      expect(headers['X-Omi-Upload-Hold'], 'none');
      expect(headers['X-Omi-Upload-Wal-Seal-Age-Ms'], hasSeal ? '30000' : null);
    });
  }

  for (final single in [true, false]) {
    test('${single ? 'a single upload' : 'a drain'} names the files that had been lost from the list', () async {
      final directory = await custodyDirectory();
      addTearDown(() => directory.delete(recursive: true));
      final traces = <String>[];
      final now = _start.add(const Duration(days: 3));
      final gate = SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        fairUseStatusLoader: () async => {'stage': 'none'},
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          traces.add(UploadTrace.instance.take(files.first.path)!.trace);
          return UploadFilesResult.queued('synthetic-job');
        },
      );
      final ledger = await custodyLedger(gate: gate, now: () => now);
      final wals = [
        for (final (id, lost) in [
          (1, true),
          if (!single) ...[(31, true), (61, false)]
        ])
          Wal.fromJson({..._wal(id, 30).toJson(), if (lost) 'recovered_orphan': true}),
      ];
      for (final wal in wals) {
        await File('${directory.path}/${wal.filePath}').writeAsBytes([1, 0, 0, 0, 1]);
        await ledger.addExternalWal(wal, admittedGeneration: ledger.sessionGeneration);
      }
      single ? await ledger.syncWal(wal: (await ledger.getAllWals()).single) : await ledger.syncAll();
      final returned = [for (final trace in traces) RegExp(r';returned=(\d+)$').firstMatch(trace)?.group(1)];
      expect(returned.map((n) => int.parse(n!)).fold(0, (sum, n) => sum + n), single ? 1 : 2, reason: '$traces');
    });
  }

  test('sealed journal retains the hold stamp if publication is interrupted', () async {
    final directory = await custodyDirectory();
    addTearDown(() => directory.delete(recursive: true));
    final hold = MobileBatchUploadHold(enabled: () => true, wake: () {}, now: () => _start);
    addTearDown(hold.clear);
    final buffer = MobileBatchBuffer(
      directory: directory,
      onSealed: hold.sealed,
      publish: (_) async => throw StateError('test interruption before index write'),
    );
    expect(buffer.append([1], uid: 'owner', codec: BleAudioCodec.opus, now: _start, recordingSessionId: 'r'), isTrue);
    await buffer.close();

    final restarted = await custodyLedger(now: () => _start);
    final recovered = (await restarted.getAllWals()).single;
    expect(recovered.recoveredBatchJournal, isTrue);
    expect(recovered.recoveredMobileBatchHold, isTrue);
    expect(recovered.mobileBatchHold, (sealedAtMs: _start.millisecondsSinceEpoch, state: 'fg60'));
    expect(await File('${directory.path}/${recovered.filePath}').readAsBytes(), [1, 0, 0, 0, 1]);
  });

  test('a recovered WAL never batches with a fresh WAL carrying the same hold state', () {
    final recovered = _wal(0, 1)
      ..mobileBatchHold = (sealedAtMs: 100, state: 'bg300')
      ..recoveredMobileBatchHold = true;
    final fresh = _wal(1, 1)..mobileBatchHold = (sealedAtMs: 101, state: 'bg300');
    final now = _start.add(const Duration(hours: 1)).millisecondsSinceEpoch ~/ 1000;
    final first = nextSyncUploadBatch([fresh, recovered], now, holdLabel: MobileBatchUploadHold.indexedLabel);
    expect(first, hasLength(1));
    final rest = [fresh, recovered]..removeWhere(first.contains);
    final second = nextSyncUploadBatch(rest, now, holdLabel: MobileBatchUploadHold.indexedLabel);
    expect([...first, ...second], unorderedEquals([fresh, recovered]));
  });

  test('oldest seal is picked from the actual request even when a later capture sealed first', () {
    final olderSeal = _wal(10, 1)..mobileBatchHold = (sealedAtMs: 100, state: 'bg300');
    final excluded = _wal(0, 1)..mobileBatchHold = (sealedAtMs: 50, state: 'bg300');
    final newerSeal = _wal(1, 1)..mobileBatchHold = (sealedAtMs: 200, state: 'bg300');
    expect(MobileBatchUploadHold.oldestSealedAtMs([newerSeal, olderSeal]), 100);
    expect(MobileBatchUploadHold.oldestSealedAtMs([excluded, newerSeal, olderSeal]), 50);
  });
}
