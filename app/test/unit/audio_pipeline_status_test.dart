import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/sync/audio_pipeline_status.dart';

const _now = 1764417600; // 2025-11-29T12:00:00Z

Wal _wal({
  int minutes = 10,
  WalStatus status = WalStatus.miss,
  WalStorage storage = WalStorage.disk,
  String? conversationId,
  bool holdForUser = false,
  bool onDeviceOnly = false,
  int retryCount = 0,
  int syncedAt = 0,
  int uploadedAt = 0,
  int ageMinutes = 30,
}) =>
    Wal(
      timerStart: _now - ageMinutes * 60,
      codec: BleAudioCodec.opus,
      seconds: minutes * 60,
      status: status,
      storage: storage,
      device: 'pendant',
      conversationId: conversationId,
      holdForUser: holdForUser,
      onDeviceOnly: onDeviceOnly,
      retryCount: retryCount,
      syncedAt: syncedAt,
      uploadedAt: uploadedAt,
    );

AudioPipelineStatus _status(
  List<Wal> rows, {
  bool transfer = false,
  bool failing = false,
  bool online = true,
  bool manualSyncOnly = false,
  int ring = 0,
}) =>
    AudioPipelineStatus.of(rows,
        transferActive: transfer,
        uploadsFailing: failing,
        online: online,
        manualSyncOnly: manualSyncOnly,
        ringSeconds: ring,
        nowSeconds: _now);

void main() {
  group('automatic upload off', () {
    test('phone audio that waits for a manual Sync is not uploading, online or offline', () {
      for (final online in [true, false]) {
        final status = _status([_wal(minutes: 12)], manualSyncOnly: true, online: online);
        expect(status.state, AudioPipelineState.autoUploadOff, reason: 'online: $online');
        expect(status.phoneSeconds, 12 * 60);
      }
    });

    test('the same rows upload when automatic upload is on, from the same list', () {
      final rows = [_wal(minutes: 12)];
      expect(_status(rows, manualSyncOnly: true).state, AudioPipelineState.autoUploadOff);
      expect(_status(rows).state, AudioPipelineState.uploading, reason: 'the memo keys on the flag');
      expect(_status(rows, online: false).state, AudioPipelineState.waitingForInternet);
    });

    test('a failure and a pendant transfer still win', () {
      final rows = [_wal(minutes: 12)];
      expect(_status(rows, manualSyncOnly: true, failing: true).state, AudioPipelineState.notUploading);
      expect(_status(rows, manualSyncOnly: true, transfer: true).state, AudioPipelineState.catchingUp);
    });

    test('only a phone recording bound for the cloud counts: pendant audio and backup copies keep their state', () {
      expect(_status([_wal(minutes: 30, storage: WalStorage.sdcard)], manualSyncOnly: true).state,
          AudioPipelineState.onDevice);
      expect(
          _status([_wal(minutes: 5, conversationId: 'conv-1')], manualSyncOnly: true).state, AudioPipelineState.calm);
    });

    test('a recording a Sync already tried is not uploading: no automatic retry comes for it', () {
      for (final tries in [1, 2]) {
        final rows = [_wal(minutes: 5, retryCount: tries)];
        expect(_status(rows, manualSyncOnly: true).state, AudioPipelineState.autoUploadOff, reason: '$tries tries');
        expect(_status(rows, manualSyncOnly: true, online: false).state, AudioPipelineState.autoUploadOff);
        expect(_status(rows).state, AudioPipelineState.uploading, reason: 'automatic upload on: it retries');
      }
      expect(_status([_wal(minutes: 5, retryCount: 1)], manualSyncOnly: true, failing: true).state,
          AudioPipelineState.notUploading,
          reason: 'a failure still wins');
    });
  });

  test('Catching up means audio moving from the pendant, and only that', () {
    final status = _status([_wal(minutes: 70, storage: WalStorage.sdcard), _wal(minutes: 5)], transfer: true);
    expect(status.state, AudioPipelineState.catchingUp);
    expect(status.deviceSeconds, 70 * 60);
    expect(status.phoneSeconds, 5 * 60);
  });

  test('audio waiting on the pendant with nothing moving it is On device, not catching up', () {
    final status = _status([_wal(minutes: 180, storage: WalStorage.sdcard)]);
    expect(status.state, AudioPipelineState.onDevice);
    expect(status.deviceSeconds, 180 * 60);
  });

  test('ring audio announced by the pendant counts while it transfers', () {
    final status = _status(const [], transfer: true, ring: 600);
    expect(status.state, AudioPipelineState.catchingUp);
    expect(status.deviceSeconds, 600);
  });

  group('phone uploads are a plain status or an error, never catching up', () {
    test('a healthy queue is uploading', () {
      final status = _status([_wal(minutes: 83, ageMinutes: 300)]);
      expect(status.state, AudioPipelineState.uploading);
      expect(status.phoneSeconds, 83 * 60);
      expect(status.phoneRecordings, 1);
    });

    test('failing uploads are named, with how many recordings are safe', () {
      final rows = List.generate(56, (_) => _wal(minutes: 1));
      final status = _status(rows, failing: true);
      expect(status.state, AudioPipelineState.notUploading);
      expect(status.phoneRecordings, 56);
      expect(status.phoneSeconds, 56 * 60);
    });

    test('offline wins over failing: no connection is the honest reason', () {
      expect(_status([_wal()], failing: true, online: false).state, AudioPipelineState.waitingForInternet);
    });

    test('a failure is never hidden by a pendant transfer: it wins, and the transfer is kept', () {
      final status = _status([_wal(storage: WalStorage.sdcard), _wal()], transfer: true, failing: true);
      expect(status.state, AudioPipelineState.notUploading);
      expect(status.transferring, isTrue);
      final healthy = _status([_wal(storage: WalStorage.sdcard), _wal()], transfer: true);
      expect(healthy.state, AudioPipelineState.catchingUp);
      expect(healthy.transferring, isTrue);
    });
  });

  group('audio the server already has or that waits on something else never counts', () {
    for (final (name, wal) in [
      ('a backup copy of a saved conversation', _wal(conversationId: 'c1')),
      ('audio kept after the server confirmed it', _wal(status: WalStatus.synced, syncedAt: _now - 60)),
      ('a pendant playback copy (transport-synced)', _wal(status: WalStatus.synced)),
      ('server processing', _wal(status: WalStatus.uploaded, uploadedAt: _now - 60)),
      ('a Transcribe Later hold', _wal(holdForUser: true)),
      ('on-device transcription queue', _wal(onDeviceOnly: true)),
      ('retries exhausted (the bell owns it)', _wal(retryCount: walMaxAutoRetries)),
      ('refused by the server', _wal(status: WalStatus.uploadRejected)),
    ]) {
      test(name, () {
        final status = _status([wal], failing: true);
        expect(status, AudioPipelineStatus.calm, reason: name);
      });
    }

    test('seven days of retained audio next to an hour of copies stays calm', () {
      final rows = [
        for (var day = 0; day < 7; day++)
          _wal(minutes: 600, status: WalStatus.synced, syncedAt: _now - day * 86400, ageMinutes: day * 1440 + 60),
        for (var i = 0; i < 6; i++) _wal(minutes: 10, conversationId: 'c$i'),
      ];
      expect(_status(rows), AudioPipelineStatus.calm);
    });
  });
}
