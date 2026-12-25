import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/services/capture/transcription_allowance_cache.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('plugins.flutter.io/path_provider');
  const grant = TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'support_credit', remainingSeconds: 3600);
  final now = DateTime.utc(2026, 12, 11, 20);
  final epoch = now.millisecondsSinceEpoch ~/ 1000;
  late Directory directory;
  late LocalWalSyncImpl sync;
  late Wal row;
  final prefs = SharedPreferencesUtil();

  Wal recording(int n) {
    final file = 'clip-$n.bin';
    File('${directory.path}/$file').writeAsBytesSync([n]);
    return Wal(
        timerStart: epoch - n * 60,
        seconds: 60,
        totalFrames: 6000,
        ownerUid: 'owner',
        filePath: file,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        codec: BleAudioCodec.pcm16,
        onDeviceOnly: true,
        capturedOnDeviceOnly: true);
  }

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    await prefs.saveCustomSttConfig(CustomSttConfig.defaultConfig);
    TranscriptionAllowanceCache.replace(grant, now: now);
    directory = await Directory.systemTemp.createTemp('phone-review-');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, (_) async => directory.path);
    row = recording(1);
    sync = LocalWalSyncImpl(_Listener(), now: () => now, persistWals: (_) async {})..testWals = [row];
  });

  tearDown(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
    TranscriptionAllowanceCache.clear();
    await directory.delete(recursive: true);
  });

  test('changing the provider, ordinary Sync and opening review release nothing', () async {
    await prefs.saveCustomSttConfig(const CustomSttConfig(provider: SttProvider.onDeviceWhisper));
    expect(sync.reviewPhoneRecordings(sync.phoneReviewCandidates), isNull);
    await prefs.saveCustomSttConfig(CustomSttConfig.defaultConfig);
    expect(await sync.releaseDrainedDeviceAudioForUpload(), 0);
    expect(await sync.releaseKeptAudioForUpload(), 0);
    expect(sync.reviewPhoneRecordings(sync.phoneReviewCandidates)!.seconds, 60);
    expect(isAutoUploadEligible(row), isFalse);
  });

  test('confirm only the displayed rows once, excluding later arrivals even on restart', () async {
    final saved = <Wal>[];
    sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (rows) async {
          saved.addAll(rows.map((w) => Wal.fromJson(w.toJson())));
        })
      ..testWals = [row];
    final review = sync.reviewPhoneRecordings(sync.phoneReviewCandidates)!;
    final arriving = recording(2);
    sync.testWals.add(arriving);
    expect(await sync.confirmPhoneRecordings(review), isTrue);
    expect(await sync.confirmPhoneRecordings(review), isFalse);
    expect(saved.map((w) => w.onDeviceOnly), [false, true]);
    expect(saved.first.capturedOnDeviceOnly, isTrue);
    expect(saved.where(isAutoUploadEligible).map((w) => w.id), [row.id]);
    expect(arriving.onDeviceOnly, isTrue);
  });

  for (final entry in <String, void Function(Wal)>{
    'owner': (w) => w.ownerUid = 'other',
    'new transcript': (w) => w.onDeviceConversation = {'id': 'complete'},
    'prepared result': (w) => w.onDevicePreparedUpload = {'id': 'prepared'},
    'hold': (w) => w.holdForUser = true,
    'receipt': (w) => w.jobId = 'job',
    'acknowledged': (w) => w.syncedAt = epoch,
    'cleared receipt': (w) {
      w.jobId = 'job';
      w.jobId = null;
    },
    'live conversation without exact coverage': (w) => w.conversationId = 'stamped',
    'legacy source': (w) => w.capturedOnDeviceOnly = null,
    'local runner': (w) => sync.claimForOnDevice([w]),
    'allowance custody': (w) => w.keptForAllowance = true,
    'device drain': (w) => w.originalStorage = WalStorage.flashPage,
    'transport': (w) => w.syncedFrameOffset = 1,
    'file missing': (w) => File('${directory.path}/${w.filePath}').deleteSync(),
    'file replaced': (w) => w.filePath = recording(3).filePath,
    'same id new object': (w) => sync.testWals = [recording(1)],
    'same name second row': (w) => sync.testWals.add(recording(2)..filePath = w.filePath),
    'legacy alias': (w) => sync.testWals.add(recording(2)..timerStart = w.timerStart),
    'outside server window': (w) => w.timerStart = epoch - 60 * 86400,
    'stale account': (w) => prefs.uid = 'different',
    'same account new generation': (w) {
      sync.clearUserData();
      sync.testWals = [w];
    },
    'no current allowance': (w) => TranscriptionAllowanceCache.clear(),
    'private mode': (w) => prefs.saveBool('onDeviceTranscription.keepEverythingOnDevice', true),
  }.entries) {
    test('review becomes invalid on ${entry.key}', () async {
      final review = sync.reviewPhoneRecordings(sync.phoneReviewCandidates)!;
      entry.value(row);
      expect(await sync.confirmPhoneRecordings(review), isFalse);
      expect(row.onDeviceOnly, isTrue);
      expect(isAutoUploadEligible(row), isFalse);
    });
  }

  test('a sibling receipt fences recordings that overlap its time, even after the job id clears', () async {
    row.recordingSessionId = 'one-session';
    final review = sync.reviewPhoneRecordings(sync.phoneReviewCandidates)!;
    final sibling = recording(2)
      ..recordingSessionId = row.recordingSessionId
      ..timerStart = row.timerStart + 30
      ..jobId = 'accepted'
      ..jobId = null;
    final unrelated = recording(3)..recordingSessionId = 'another-session';
    sync.testWals.addAll([sibling, unrelated]);
    expect(await sync.confirmPhoneRecordings(review), isFalse);
    expect(row.onDeviceOnly, isTrue);
    expect(sync.phoneReviewCandidates, [unrelated]);
    expect(sync.reviewPhoneRecordings([row]), isNull);
    final next = sync.reviewPhoneRecordings(sync.phoneReviewCandidates)!;
    expect(next.count, 1);
    expect(await sync.confirmPhoneRecordings(next), isTrue);
    expect(unrelated.onDeviceOnly, isFalse);
    expect(row.onDeviceOnly, isTrue);
    expect(sibling.onDeviceOnly, isTrue);
  });

  test('a picked recording may go when no transcribed sibling covers its time', () async {
    row.recordingSessionId = 'one-session';
    // The earlier minute of the same session was transcribed; this minute never was.
    final transcribed = recording(2)
      ..recordingSessionId = row.recordingSessionId
      ..jobId = 'accepted';
    sync.testWals.add(transcribed);
    expect(sync.phoneReviewCandidates, [row]);
    final review = sync.reviewPhoneRecordings([row])!;
    expect(await sync.confirmPhoneRecordings(review), isTrue);
    expect(row.onDeviceOnly, isFalse);
    expect(isAutoUploadEligible(row), isTrue);
  });

  test('a transcribed sibling with no known time fences the whole session', () {
    row.recordingSessionId = 'one-session';
    sync.testWals.add(recording(2)
      ..recordingSessionId = row.recordingSessionId
      ..seconds = 0
      ..syncedAt = epoch);
    expect(sync.phoneReviewCandidates, isEmpty);
    expect(sync.reviewPhoneRecordings([row]), isNull);
  });

  test('only the picked recordings are approved, and an ineligible pick refuses the whole selection', () async {
    final other = recording(2), backup = recording(3)..conversationId = 'saved';
    final legacy = recording(4)..capturedOnDeviceOnly = null;
    sync.testWals.addAll([other, backup, legacy]);
    expect(backup.processing, WalProcessing.phoneBackup);
    expect(sync.phoneReviewCandidates, unorderedEquals([row, other]),
        reason: 'backups and legacy rows are never offered');
    expect(sync.reviewPhoneRecordings([row, backup]), isNull);
    expect(sync.reviewPhoneRecordings([row, legacy]), isNull);
    expect(sync.reviewPhoneRecordings(const []), isNull);
    final review = sync.reviewPhoneRecordings([other])!;
    expect(review.seconds, 60);
    expect(await sync.confirmPhoneRecordings(review), isTrue);
    expect(other.onDeviceOnly, isFalse);
    expect(row.onDeviceOnly, isTrue);
    expect(backup.onDeviceOnly, isTrue);
  });

  test('drained pendant audio can be picked on its own and rolls back on a failed save', () async {
    var fail = true;
    final drained = recording(2)..originalStorage = WalStorage.flashPage;
    sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {
          if (fail) throw const FileSystemException('disk full');
        })
      ..testWals = [row, drained];
    expect(drained.processing, WalProcessing.phoneDrain);
    expect(sync.phoneReviewCandidate(drained.id), same(drained));
    expect(await sync.confirmPhoneRecordings(sync.reviewPhoneRecordings([drained])!), isFalse);
    expect(drained.onDeviceOnly, isTrue);
    expect(drained.capturedOnDeviceOnly, isTrue);
    expect(drained.processing, WalProcessing.phoneDrain);
    expect(isAutoUploadEligible(drained), isFalse);
    fail = false;
    expect(await sync.confirmPhoneRecordings(sync.reviewPhoneRecordings([drained])!), isTrue);
    expect(drained.onDeviceOnly, isFalse);
    expect(drained.capturedOnDeviceOnly, isFalse);
    expect(isAutoUploadEligible(drained), isTrue);
    expect(row.onDeviceOnly, isTrue);
  });

  test('a return to cloud does not revive the previous approval or a pendant drain window', () async {
    const phone = CustomSttConfig(provider: SttProvider.onDeviceWhisper);
    final review = sync.reviewPhoneRecordings(sync.phoneReviewCandidates)!;
    await prefs.saveCustomSttConfig(phone);
    DrainedAudioCustody.confirmCloudSync();
    addTearDown(DrainedAudioCustody.debugReset);
    expect(DrainedAudioCustody.phoneOnlyAtPersist(), isFalse);
    await prefs.saveCustomSttConfig(CustomSttConfig.defaultConfig);
    expect(await sync.confirmPhoneRecordings(review), isFalse);
    await prefs.saveCustomSttConfig(phone);
    expect(DrainedAudioCustody.phoneOnlyAtPersist(), isTrue);
    expect(row.onDeviceOnly, isTrue);
    DrainedAudioCustody.confirmCloudSync();
    prefs.uid = 'other';
    await pumpEventQueue();
    await prefs.saveCustomSttConfig(phone);
    expect(DrainedAudioCustody.phoneOnlyAtPersist(), isTrue);
  });

  test('an in-flight or failed index write cannot grant upload eligibility', () async {
    final writing = Completer<void>(), finish = Completer<void>();
    sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {
          writing.complete();
          await finish.future;
          throw const FileSystemException('disk full');
        })
      ..testWals = [row];
    final send = sync.confirmPhoneRecordings(sync.reviewPhoneRecordings(sync.phoneReviewCandidates)!);
    await writing.future;
    expect(row.onDeviceOnly, isTrue);
    expect(row.processing.canRunLocally(overflowEnabled: true), isFalse);
    expect(isAutoUploadEligible(row), isFalse);
    finish.complete();
    expect(await send, isFalse);
    expect(row.onDeviceOnly, isTrue);
    expect(isAutoUploadEligible(row), isFalse);
  });

  test('a release waiting for an earlier save cannot stage consent or outrun a new claim', () async {
    final writing = Completer<void>(), finish = Completer<void>();
    row.keptForAllowance = true;
    sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (rows) async {
          writing.complete();
          await finish.future;
          expect(rows.single.toJson()['on_device_only'], isTrue);
        })
      ..testWals = [row];
    final earlier = sync.persistRetryMetadata(row);
    await writing.future;
    final release = sync.releaseKeptAudioForUpload();
    final before = row.toJson()['on_device_only'];
    sync.claimForOnDevice([row]);
    finish.complete();
    await earlier;
    expect(await release, 0);
    expect(before, isTrue);
    expect(row.processing, WalProcessing.phoneAllowance);
  });

  test('an index save queued behind a failed handoff never persists consent', () async {
    final writing = Completer<void>(), finish = Completer<void>();
    final durable = <bool>[];
    sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (rows) async {
          if (!writing.isCompleted) {
            writing.complete();
            await finish.future;
            throw const FileSystemException('first write fails');
          }
          durable.add(Wal.fromJson(rows.single.toJson()).onDeviceOnly);
        })
      ..testWals = [row];
    final send = sync.confirmPhoneRecordings(sync.reviewPhoneRecordings(sync.phoneReviewCandidates)!);
    await writing.future;
    final queued = sync.persistRetryMetadata(row);
    finish.complete();
    expect(await send, isFalse);
    await queued;
    expect(durable, [true]);
    expect(row.onDeviceOnly, isTrue);
  });

  test('review is offered only while the ledger has an eligible original', () {
    expect(sync.canReviewPhoneRecordings, isTrue);
    sync.claimForOnDevice([row]);
    expect(sync.canReviewPhoneRecordings, isFalse);
    sync.unclaimForOnDevice([row]);
    expect(sync.canReviewPhoneRecordings, isTrue);
    final duplicate = recording(2)..filePath = row.filePath;
    sync.testWals.add(duplicate);
    expect(sync.canReviewPhoneRecordings, isFalse);
    sync.testWals.remove(duplicate);
    expect(sync.canReviewPhoneRecordings, isTrue);
    row.timerStart = epoch - 60 * 86400;
    expect(sync.canReviewPhoneRecordings, isFalse);
    expect(sync.reviewPhoneRecordings(sync.phoneReviewCandidates), isNull);
  });

  test('phone inventory tracks mutations, independently of cloud and kept balances', () {
    final kept = recording(2)..keptForAllowance = true;
    final cloud = recording(3)..onDeviceOnly = false;
    final linked = recording(5)..conversationId = 'saved';
    final rows = [
      row,
      kept,
      cloud,
      recording(4)..onDeviceConversation = {'id': 'local'},
      linked,
    ];
    final views = WalDerivedViews(rows);
    addTearDown(views.dispose);
    // A linked safety copy is a backup of a saved conversation, not audio waiting on the phone.
    expect(linked.processing, WalProcessing.phoneBackup);
    expect(views.phoneOnlyPendingSeconds, 60);
    expect(views.phoneBackupSeconds, 60);
    expect(views.phoneKeptSeconds, 60);
    expect(views.pendingWork, [cloud]);
    expect(views.hasReviewCandidates, isTrue);
    row.seconds = 0;
    views.refresh();
    expect(views.phoneOnlyPendingSeconds, 0);
    expect(views.hasPhoneOnlyPending, isTrue);
    expect(views.hasReviewCandidates, isFalse);
    row.onDeviceConversation = {'id': 'finished'};
    views.refresh();
    expect(views.hasPhoneOnlyPending, isFalse);
    expect(views.hasPhoneKeptWaiting, isTrue);
    views.sync([cloud]);
    expect(views.hasPhoneKeptWaiting, isFalse);
    expect(views.phoneBackupSeconds, 0);
  });
}
