// A recording the server refused (400, 409 or 413) is listed on both Offline Sync screens with its
// reason. Render evidence: --dart-define=OMI_RENDER_OUTPUT=<dir> writes the PNGs.
import 'dart:io';
import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/sync_job_cancel.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';

import '../../integration_test/visual_audit/fakes.dart';
import '../helpers/render_shells.dart';

class _EnvFields implements EnvFields {
  const _EnvFields();
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Sync extends InertSyncProvider {
  _Sync(this.wals, {this.due = const [], this.failed});
  final List<Wal> wals;
  final List<Wal> due;
  final Wal? failed;
  final deleted = <Wal>[];
  @override
  Future<SyncJobCancelResult?> deleteWal(Wal wal) async {
    deleted.add(wal);
    return null;
  }

  int syncs = 0;
  @override
  List<Wal> get dueRefusals => due;
  @override
  Future<void> syncWalsAfterConfirmation() async => syncs++;
  @override
  SyncState get syncState => failed == null
      ? const SyncState()
      : const SyncState().toError(message: SyncProvider.pendingUploadErrorCode, failedWal: failed);
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get missingWals => wals;
  @override
  List<Wal> get displaySortedWals => wals;
  @override
  StorageAmounts get storageAmounts => StorageAmounts.of(wals);
  @override
  WalStatusFilter statusFilter = WalStatusFilter.pending;
  @override
  void setStatusFilter(WalStatusFilter filter) {
    statusFilter = filter;
    notifyListeners();
  }

  @override
  String? get syncError => syncState.errorMessage;
  @override
  Wal? get failedWal => failed;
  @override
  bool get isSyncing => false;
  @override
  bool get isLoadingWals => false;
  @override
  bool get isRateLimited => false;
  @override
  bool get syncCompleted => false;
  @override
  Future<void> refreshWals() async {}
  @override
  bool canPlayOrShareWal(Wal wal) => true;
}

final _newest = DateTime.now().subtract(const Duration(hours: 1)).millisecondsSinceEpoch ~/ 1000;

/// One saved row as the phone's index stores it, [hours] before the newest.
Wal _row(int hours, WalStatus status, [Map<String, Object?> stored = const {}]) => Wal.fromJson({
      'timer_start': _newest - hours * 3600,
      'codec': 'opus',
      'channel': 1,
      'sample_rate': 16000,
      'seconds': 240,
      'status': status.name,
      'storage': WalStorage.disk.name,
      'device': 'omi-1',
      'owner_uid': 'owner',
      'file_path': 'audio_omi_$hours.bin',
      ...stored,
    });

Wal _refused(int hours, String reason, int code) =>
    _row(hours, WalStatus.uploadRejected, {'upload_rejection_reason': reason, 'upload_rejection_status_code': code});

/// A 409 leaves the row `miss`; here it also names the conversation it was recorded for.
Wal _kept(int hours, {String? conversation = 'conv', bool confirmed = false}) => _row(hours, WalStatus.miss, {
      'conversation_id': conversation,
      'refused_by_server': true,
      if (confirmed) ...{
        'audio_evidence': 'server_audio',
        'custody_sha256': sha256.convert([1, 2, 3, 4, 5]).toString()
      },
    });

void main() {
  setUpAll(() async {
    Env.init(const _EnvFields());
    await loadFonts();
  });
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
  });

  Future<void> pumpSync(WidgetTester tester, Widget page, _Sync sync) => pumpRenderApp(tester, page,
      viewport: const Size(390, 1040),
      providers: [ChangeNotifierProvider<SyncProvider>(create: (_) => sync)],
      settleFrames: 10);
  Future<void> pump(WidgetTester tester, Widget page, List<Wal> rows) => pumpSync(tester, page, _Sync(rows));

  final pages = <String, (Widget Function(), bool classic)>{
    'two-tabs': (() => const AutoSyncPage(), false),
    'three-tabs': (() => const SyncPage(), true),
  };
  for (final MapEntry(key: name, value: (page, classic)) in pages.entries) {
    testWidgets('$name lists every refused recording with its reason', (tester) async {
      await pump(tester, page(), [
        _refused(0, WalUploadRejection.serverRefused, 400),
        _kept(3),
        _refused(6, WalUploadRejection.tooLarge, 413),
        _refused(9, WalUploadRejection.invalidCaptureTime, 400),
      ]);
      if (classic) await captureRenderFrame(tester, 'refused-$name-pending');
      if (classic) {
        await tester.tap(find.textContaining('Failed'));
        await settleRenderFrames(tester, frames: 10);
      }
      await captureRenderFrame(tester, 'refused-$name');
      expect(find.text('Rejected by server'), findsNWidgets(2));
      expect(find.text('Too large'), findsOneWidget);
      expect(find.text('Invalid recording date'), findsOneWidget);
      expect(find.text('All recordings synced'), findsNothing);
      expect(find.text('All caught up'), findsNothing);
      expect(find.textContaining('Needs attention'), findsNothing);
      expect(find.text('Try Again'), findsNothing);
    });

    testWidgets('$name does not offer to delete audio the server may still take', (tester) async {
      await pump(tester, page(), [_kept(0), _kept(3, conversation: null)]);
      expect(find.text('All recordings synced'), findsNothing);
      expect(find.text('All caught up'), findsNothing);
      expect(find.text('Sync'), findsNothing, reason: 'nothing can be sent yet');
      if (classic) {
        await tester.tap(find.textContaining('Failed'));
        await settleRenderFrames(tester, frames: 10);
      }
      expect(find.text('Rejected by server'), findsNWidgets(2));
      expect(find.text('Delete'), findsNothing);
    });

    for (final change in ['account', 'new job']) {
      testWidgets('$name stops Delete when the recording changes ($change)', (tester) async {
        final row = _kept(0);
        final sync = _Sync([row]);
        await pumpSync(tester, page(), sync);
        if (classic) {
          await tester.tap(find.textContaining('Failed'));
          await settleRenderFrames(tester, frames: 10);
        }
        await tester.drag(find.byType(Dismissible), const Offset(-400, 0));
        await settleRenderFrames(tester, frames: 40);
        expect(find.text('This cannot be undone.'), findsOneWidget);
        if (change == 'account') {
          SharedPreferencesUtil().uid = 'other';
        } else {
          row
            ..status = WalStatus.uploaded
            ..jobId = 'next';
        }
        await tester.tap(find.text('Delete').last);
        await settleRenderFrames(tester, frames: 40);
        expect(sync.deleted, isEmpty);
      });
    }

    testWidgets('$name makes no success claim for a linked file with an unexplained wait', (tester) async {
      final row = _row(0, WalStatus.miss, {'conversation_id': 'conv'})..restoreFileWait(refused: false);
      await pump(tester, page(), [row]);
      expect(find.text('On this phone'), findsWidgets);
      expect(find.byType(Dismissible), findsOneWidget);
      expect(find.text('Sync'), findsNothing);
      expect(find.text('No pending recordings'), findsNothing);
      await captureRenderFrame(tester, 'refused-$name-held');
      expect(find.text('All recordings synced'), findsNothing);
      expect(find.text('All caught up'), findsNothing);
      expect(find.text('Rejected by server'), findsNothing);
    });

    testWidgets('$name keeps Sync available alongside damaged audio', (tester) async {
      await SharedPreferencesUtil().saveBool('autoSyncOfflineRecordings', false);
      final row = _kept(0, conversation: null);
      final sync = _Sync([row, _row(3, WalStatus.corrupted)], due: [row]);
      await pumpSync(tester, page(), sync);
      expect(find.textContaining('Automatic upload is off'), findsOneWidget);
      await tester.tap(find.text('Sync'));
      await settleRenderFrames(tester, frames: 5);
      expect(sync.syncs, 1);
    });

    testWidgets('$name hides a refused recording only when the server confirmed its copy', (tester) async {
      final rows = [
        _kept(0, conversation: null, confirmed: true),
        _kept(3, confirmed: true),
        for (final code in [400, 413])
          _row(code - 394, WalStatus.uploadRejected, {
            'upload_rejection_status_code': code,
            'upload_rejection_reason': code == 400 ? 'server_refused' : 'too_large',
            'audio_evidence': 'server_audio',
            'custody_sha256': sha256.convert([1, 2, 3, 4, 5]).toString(),
          }),
      ];
      await tester.runAsync(() async {
        final dir = await Directory.systemTemp.createTemp('proof');
        const channel = MethodChannel('plugins.flutter.io/path_provider');
        tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (_) async => dir.path);
        try {
          for (final row in rows) {
            await File('${dir.path}/${row.filePath}').writeAsBytes([1, 2, 3, 4, 5]);
            await row.verifyRefusalCopy();
            expect(row.verifiedRefusal, isTrue);
          }
        } finally {
          tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
          await dir.delete(recursive: true);
        }
      });
      await pump(tester, page(), rows);
      await captureRenderFrame(tester, 'refused-$name-confirmed');
      expect(find.text('Too large'), findsNothing);
      expect(find.text('Delete'), findsNothing);
      expect(find.text('All recordings synced'), findsOneWidget);
      expect(find.text('Rejected by server'), findsNothing);
      if (classic) {
        await tester.tap(find.textContaining('Failed'));
        await settleRenderFrames(tester, frames: 10);
        expect(find.text('Rejected by server'), findsNothing);
      }
    });

    // The server may already hold a refused file, and the Omi may still have what it sent: no text claims
    // that this is the only copy.
    for (final (kind, row) in [
      ('400', _refused(0, WalUploadRejection.serverRefused, 400)),
      ('409', _kept(0)),
      ('409 from the Omi', _kept(0)..originalStorage = WalStorage.sdcard),
      ('413', _refused(0, WalUploadRejection.tooLarge, 413)),
      ('413 from the Omi', _refused(0, WalUploadRejection.tooLarge, 413)..originalStorage = WalStorage.sdcard),
    ]) {
      testWidgets('$name asks the plain question before deleting a refused recording, $kind', (tester) async {
        await pump(tester, page(), [row]);
        if (classic) {
          await tester.tap(find.textContaining('Failed'));
          await settleRenderFrames(tester, frames: 10);
        }
        final button = find.text('Delete');
        expect(button, classic || row.refusedByServer ? findsNothing : findsOneWidget);
        if (button.evaluate().isNotEmpty) {
          await tester.tap(button);
          await settleRenderFrames(tester, frames: 40);
          expect(find.text('This cannot be undone.'), findsOneWidget);
          await tester.tap(find.text('Cancel'));
          await settleRenderFrames(tester, frames: 40);
        }
        await tester.drag(find.byType(Dismissible), const Offset(-400, 0));
        await settleRenderFrames(tester, frames: 40);
        if (!kind.contains('Omi')) await captureRenderFrame(tester, 'refused-$name-delete-$kind');
        expect(find.text('This cannot be undone.'), findsOneWidget);
      });
    }

    testWidgets('$name offers Sync for a due 400', (tester) async {
      await SharedPreferencesUtil().saveBool('autoSyncOfflineRecordings', false);
      final row = _refused(0, WalUploadRejection.serverRefused, 400);
      final sync = _Sync([row], due: [row]);
      await pumpSync(tester, page(), sync);
      await captureRenderFrame(tester, 'refused-$name-due400');
      await tester.tap(find.text('Sync'));
      await settleRenderFrames(tester, frames: 5);
      expect(sync.syncs, 1);
    });

    testWidgets('$name offers Sync once a refused recording may be sent again', (tester) async {
      await SharedPreferencesUtil().saveBool('autoSyncOfflineRecordings', false);
      final row = _kept(0, conversation: null);
      final sync = _Sync([row], due: [row]);
      await pumpSync(tester, page(), sync);
      await captureRenderFrame(tester, 'refused-$name-due');
      expect(find.text('4m ready to sync'), findsOneWidget);
      expect(find.textContaining('Automatic upload is off'), findsOneWidget);
      await tester.tap(find.text('Sync'));
      await settleRenderFrames(tester, frames: 5);
      expect(sync.syncs, 1);
    });

    testWidgets('$name offers no Try Again for a refusal the upload gate still blocks', (tester) async {
      for (final row in [_kept(0), _refused(0, WalUploadRejection.tooLarge, 413)]) {
        await pumpSync(tester, page(), _Sync([row], failed: row));
        if (classic) {
          await tester.tap(find.textContaining('Failed'));
          await settleRenderFrames(tester, frames: 10);
        }
        expect(find.text('Upload failed'), findsNothing);
        expect(find.text('Try Again'), findsNothing);
        await tester.pumpWidget(const SizedBox.shrink());
      }
      final other = _row(0, WalStatus.miss, {'retry_count': 1});
      await pumpSync(tester, page(), _Sync([other], failed: other));
      expect(find.text('Try Again'), findsWidgets, reason: 'an ordinary failure keeps its retry');
    });

    testWidgets('$name keeps each reason of one recording and counts its files on Delete', (tester) async {
      final large = _refused(0, WalUploadRejection.tooLarge, 413);
      final server = [
        for (final i in [1, 2])
          _refused(0, WalUploadRejection.serverRefused, 400)
            ..timerStart = _newest - i * 240
            ..filePath = 'audio_omi_part_$i.bin'
      ];
      await pump(tester, page(), [large, ...server]);
      if (classic) {
        expect(find.text('Failed  2'), findsOneWidget);
        await tester.tap(find.textContaining('Failed'));
        await settleRenderFrames(tester, frames: 10);
      }
      expect(find.byType(Dismissible), findsNWidgets(2));
      expect(find.text('Too large'), findsOneWidget);
      expect(find.text('Rejected by server'), findsOneWidget);
      await tester.drag(find.byType(Dismissible).last, const Offset(-400, 0));
      await settleRenderFrames(tester, frames: 40);
      expect(
          find.text('This deletes all 2 audio files in this recording.\n\n'
              'This cannot be undone.'),
          findsOneWidget);
    });

    testWidgets('$name keeps an ordinary backup copy out of the list', (tester) async {
      await pump(tester, page(), [
        _row(0, WalStatus.miss, {'conversation_id': 'conv'}),
        _row(3, WalStatus.miss, {'record_wait_copy': true}),
      ]);
      expect(find.text('All recordings synced'), findsOneWidget);
      expect(find.text('Rejected by server'), findsNothing);
    });
  }
}
