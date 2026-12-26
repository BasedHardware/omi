import 'dart:convert';
import 'dart:io';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/models/local_recording.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/phone_transcription_choice.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/own_provider_hold.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/sync/audio_pipeline_status.dart';
import 'package:omi/utils/sync/auto_upload_gate.dart';
import 'package:omi/utils/sync_confirmation.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/custody_test_helpers.dart';

/// Audio recorded with the user's own transcription provider never goes to Omi by itself, also after
/// a sign-out has erased that choice. Audio recorded with Omi's transcription still does.
const _own = CustomSttConfig(provider: SttProvider.deepgramLive, apiKey: 'k');
const _onPhone = CustomSttConfig(provider: SttProvider.onDeviceWhisper);

// The app's clock: in a widget test it stands still, so the real time would run ahead of it.
int _now() => clock.now().millisecondsSinceEpoch ~/ 1000;

void main() {
  late Directory dir;
  late List<String> uploads;
  late SyncUploadGate gate;

  setUp(() async {
    dir = await custodyDirectory();
    await WalFileManager.init();
    uploads = [];
    gate = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        uploads.addAll(files.map((f) => f.uri.pathSegments.last));
        return UploadFilesResult.queued('job-${uploads.length}');
      },
      fairUseStatusLoader: () async => {'stage': 'none'},
    );
  });

  tearDown(() => dir.delete(recursive: true));

  Future<Wal> recording(String name, {required int at}) async {
    await File('${dir.path}/$name').writeAsBytes(List<int>.filled(64, 1));
    return Wal(
      timerStart: at,
      codec: BleAudioCodec.opus,
      seconds: 60,
      totalFrames: 3000,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: name,
      ownerUid: SharedPreferencesUtil().uid,
    );
  }

  /// What the transfer coordinator does on its own: nothing while the gate is shut, else a drain.
  Future<void> automaticPass(List<Wal> rows) async {
    if (autoUploadOff() != null) return;
    final ledger = LocalWalSyncImpl(CustodyListener(), uploadGate: gate, freeDiskBytes: () async => 1 << 40);
    ledger.testWals = rows;
    await ledger.syncAll();
  }

  Future<void> signOutAndIn(String uid) async {
    await clearPreferencesForSignOut();
    SharedPreferencesUtil().uid = uid;
  }

  test('own provider: signing out and in does not upload the kept recordings', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final kept = await recording('own.bin', at: _now());
    await automaticPass([kept]);
    expect(uploads, isEmpty, reason: 'the choice is on');

    await signOutAndIn('owner');
    await automaticPass([kept]);
    expect(uploads, isEmpty);
    expect(await File('${dir.path}/own.bin').exists(), isTrue);
  });

  test('own provider: neither does a second account on the same phone', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final at = _now();
    await signOutAndIn('second');
    await automaticPass([await recording('own.bin', at: at)]);
    expect(uploads, isEmpty);
  });

  test('Omi transcription: signing out and in still uploads the kept recordings', () async {
    final kept = await recording('omi.bin', at: _now() - 3600);
    await signOutAndIn('owner');
    await automaticPass([kept]);
    expect(uploads, ['omi.bin']);
  });

  test('an update keeps recordings of a current own-provider user back, however old', () async {
    SharedPreferences.setMockInitialValues({
      'uid': 'owner',
      'customSttConfig': jsonEncode({'provider': 'deepgramLive', 'api_key': 'k'}),
    });
    await SharedPreferencesUtil.init();
    final old = await recording('old.bin', at: _now() - 86400);
    final ahead = await recording('ahead.bin', at: _now() + 86400);
    await signOutAndIn('owner');
    await automaticPass([old, ahead]);
    expect(uploads, isEmpty);
  });

  test('after the sign-in, new recordings with Omi upload and the own-provider ones stay', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final own = await recording('own.bin', at: _now());
    await signOutAndIn('owner');
    final omi = await recording('omi.bin', at: _now() + 120);
    await automaticPass([own, omi]);
    expect(uploads, ['omi.bin']);
  });

  test('the period runs until the next sign-in: nobody chose Omi before that', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    await clearPreferencesForSignOut();
    final signedOut = _now() + 3600;
    expect(OwnProviderPeriods.covers(signedOut, 60), isTrue);
    await SharedPreferencesUtil.init();
    expect(OwnProviderPeriods.covers(signedOut, 60), isTrue, reason: 'also across a restart');
    SharedPreferencesUtil().uid = 'owner';
    expect(OwnProviderPeriods.covers(signedOut, 60), isFalse);
  });

  test('choosing Omi in Settings keeps the earlier own-provider recordings back, also after a restart', () async {
    final before = await recording('before.bin', at: _now() - 3600);
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final own = await recording('own.bin', at: _now());
    await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    await SharedPreferencesUtil.init();
    await automaticPass([before, own]);
    expect(uploads, ['before.bin']);
  });

  test('"Use a Different Account" keeps the periods too', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final at = _now();
    await SharedPreferencesUtil().clear();
    SharedPreferencesUtil().uid = 'second';
    await automaticPass([await recording('own.bin', at: at)]);
    expect(uploads, isEmpty);
  });

  test('a confirmed Sync sends them; what is recorded or left after a sign-out waits again', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final own = await recording('own.bin', at: _now());
    await signOutAndIn('owner');
    OwnProviderHold.approve([own]);
    expect(OwnProviderHold.holds(own), isFalse);
    await automaticPass([own]);
    expect(uploads, ['own.bin']);

    await signOutAndIn('owner');
    expect(OwnProviderHold.holds(own), isTrue);
  });

  test('a recording action covers that recording only', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final tapped = await recording('tapped.bin', at: _now());
    final other = await recording('other.bin', at: _now() + 60);
    OwnProviderHold.approve([tapped]);
    expect(OwnProviderHold.holds(tapped), isFalse);
    expect(OwnProviderHold.holds(other), isTrue);
  });

  test('the sync pages say such a recording waits for a Sync, and only such a recording', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final own = await recording('own.bin', at: _now());
    await signOutAndIn('owner');
    final omi = await recording('omi.bin', at: _now() + 120);
    expect(autoUploadOff(), isNull);
    expect(autoUploadOffShown(syncing: false, rows: [omi, own]), AutoUploadOff.ownProviderRecordings);
    expect(autoUploadOffShown(syncing: true, rows: [omi, own]), AutoUploadOff.ownProviderRecordings,
        reason: 'the Sync that runs does not take it');
    expect(autoUploadOffShown(syncing: false, rows: [omi]), isNull);
  });

  test('Omi and on-device transcription record no period; an unreadable value covers every row without a mark',
      () async {
    final prefs = await SharedPreferences.getInstance();
    await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    await SharedPreferencesUtil().saveCustomSttConfig(_onPhone);
    await signOutAndIn('owner');
    expect(OwnProviderPeriods.covers(_now() - 60, 30), isFalse, reason: 'its recordings carry onDeviceOnly');
    expect(prefs.containsKey(OwnProviderPeriods.phoneKey), isFalse);

    SharedPreferences.setMockInitialValues({'uid': 'owner', OwnProviderPeriods.key: 'broken'});
    await SharedPreferencesUtil.init();
    expect(OwnProviderPeriods.covers(_now() - 86400, 60), isTrue);
    expect(OwnProviderPeriods.covers(_now() + 86400, 60), isTrue);
    await Future<void>.delayed(const Duration(seconds: 2));
    expect(OwnProviderPeriods.stamp(_now(), 60), 0, reason: 'recorded now, with Omi');
  });

  test('raw audio switched off stays off for that account after a sign-out, until it is switched on', () async {
    final off = _own.copyWith(sendRawAudioToOmi: false);
    await SharedPreferencesUtil().saveCustomSttConfig(off);
    await SharedPreferencesUtil().saveConfigForProvider(off.provider, off);
    await signOutAndIn('owner');
    expect(SharedPreferencesUtil().getConfigForProvider(off.provider), isNull, reason: 'the key is erased as before');
    expect(SharedPreferencesUtil().sendRawAudioToOmiByDefault, isFalse);

    await signOutAndIn('second');
    expect(SharedPreferencesUtil().sendRawAudioToOmiByDefault, isTrue, reason: "another account's own default");
    await signOutAndIn('owner');
    expect(SharedPreferencesUtil().sendRawAudioToOmiByDefault, isFalse);

    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    await signOutAndIn('owner');
    expect(SharedPreferencesUtil().sendRawAudioToOmiByDefault, isTrue);
  });

  test('nothing about the raw audio choice of a deleted account stays', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own.copyWith(sendRawAudioToOmi: false));
    await signOutAndIn('owner');
    expect(SharedPreferencesUtil().getStringList(RawAudioChoice.offUidsKey), ['owner']);
    await SharedPreferencesUtil().saveStringList(deletedAccountUidsKey, ['owner']);
    await SharedPreferencesUtil().clear();
    expect(SharedPreferencesUtil().getStringList(RawAudioChoice.offUidsKey), isEmpty);
  });

  group('the mark is set when the audio is saved', () {
    const day = 86400;
    Future<LocalWalSyncImpl> ledger() async =>
        LocalWalSyncImpl(CustodyListener(), uploadGate: gate, freeDiskBytes: () async => 1 << 40);

    /// Sound downloaded from the pendant, dated [at] by the pendant's clock.
    var chunk = 0;
    Future<Wal> fromPendant(int at) async => (await ledger()).persistDeviceChunk(
          source: Wal(
              timerStart: at,
              codec: BleAudioCodec.opus,
              seconds: 60,
              storage: WalStorage.sdcard,
              status: WalStatus.miss,
              device: 'pendant'),
          frames: List.generate(100, (_) => List<int>.filled(40, 1)),
          timerStart: at,
          admittedGeneration: 0,
          nextCollisionSequence: () => ++chunk,
        );

    /// The provider choice ended [ago] seconds ago, after a day of use.
    Future<void> usedOwnProvider({required int endedAgo}) async {
      SharedPreferences.setMockInitialValues({
        'uid': 'owner',
        'batchAudioDir': dir.path,
        OwnProviderPeriods.key: jsonEncode([
          [_now() - endedAgo - day, _now() - endedAgo]
        ]),
      });
      await SharedPreferencesUtil.init();
    }

    test('someone who always used Omi: pendant sound uploads whatever its date', () async {
      for (final at in [_now() - 3 * day, _now() - 60, _now() + day]) {
        final wal = await fromPendant(at);
        expect(wal.ownProviderAt, 0);
        expect(OwnProviderHold.holds(wal), isFalse);
      }
    });

    test('back on Omi, a pendant clock that runs behind does not hold new recordings', () async {
      await usedOwnProvider(endedAgo: 2 * day);
      expect(OwnProviderHold.holds(await fromPendant(_now() - 600)), isFalse, reason: 'dated well after the switch');
      expect(OwnProviderHold.holds(await fromPendant(_now() - 3 * day)), isTrue, reason: 'may be from the period');
      OwnProviderPeriods.pendantEmpty('pendant');
      final fresh = await fromPendant(_now() - 3 * day);
      expect(fresh.ownProviderAt, 0);
      await automaticPass([fresh]);
      expect(uploads, [fresh.filePath]);
    });

    test('a pendant clock that runs ahead does not send own-provider sound', () async {
      await SharedPreferencesUtil().saveCustomSttConfig(_own);
      final during = await fromPendant(_now() + day);
      await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
      final after = await fromPendant(_now() + day);
      final undated = await fromPendant(0);
      await automaticPass([during, after, undated]);
      expect(uploads, isEmpty);
    });

    test('a pendant seen empty too early, or another one, settles nothing', () async {
      await usedOwnProvider(endedAgo: 5);
      OwnProviderPeriods.pendantEmpty('pendant');
      expect(OwnProviderHold.holds(await fromPendant(_now() - 3600)), isTrue, reason: 'last packets still arrive');
      await usedOwnProvider(endedAgo: 3600);
      OwnProviderPeriods.pendantEmpty('other');
      expect(OwnProviderHold.holds(await fromPendant(_now() - 7200)), isTrue);
    });

    test('a later own-provider period holds again on a pendant seen empty before', () async {
      await usedOwnProvider(endedAgo: 3600);
      OwnProviderPeriods.pendantEmpty('pendant');
      await SharedPreferencesUtil().saveCustomSttConfig(_own);
      final at = _now();
      await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
      expect(OwnProviderHold.holds(await fromPendant(at)), isTrue);
    });

    test('a confirmed Sync takes what was still on the pendant, not what it records later', () async {
      final prefs = SharedPreferencesUtil();
      await prefs.saveCustomSttConfig(_own);
      withClock(_Phone(ahead: -600), () => OwnProviderHold.approve(const [], pendant: true));
      expect(OwnProviderHold.holds(await fromPendant(_now() - 3600)), isFalse);
      OwnProviderPeriods.pendantEmpty('pendant');
      final later = await fromPendant(_now() - 3 * day);
      expect(OwnProviderHold.holds(later), isTrue, reason: 'the clock runs behind');
      await prefs.saveCustomSttConfig(CustomSttConfig.defaultConfig);
      await automaticPass([later]);
      expect(uploads, isEmpty);
    });

    for (final (name, leave, waits) in [
      ('a sign-out', () => signOutAndIn('owner'), WalProcessing.cloud),
      ('a second account', () => signOutAndIn('second'), WalProcessing.cloud),
      (
        '"Use a Different Account"',
        () async {
          await SharedPreferencesUtil().clear();
          SharedPreferencesUtil().uid = 'second';
        },
        WalProcessing.cloud
      ),
      (
        'a switch to Omi',
        () => SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig),
        WalProcessing.phoneDrain
      ),
    ]) {
      final sameAccount = waits == WalProcessing.phoneDrain;
      test('"This phone", then $name: sound still on the pendant does not go to Omi', () async {
        await SharedPreferencesUtil().saveCustomSttConfig(_onPhone);
        final at = _now();
        await leave();
        await SharedPreferencesUtil.init();
        final kept = [await fromPendant(at), await fromPendant(0), await fromPendant(_now() + day)];
        await automaticPass(kept);
        expect(uploads, isEmpty);
        expect(kept.map((w) => w.processing).toSet(), {waits},
            reason: 'only the account that chose it gets it transcribed on the phone');
        expect(kept.every(OwnProviderHold.holds), !sameAccount);

        // Omi's own sound afterwards must upload.
        final ended = _now() - 2 * day;
        await (sameAccount
            ? SharedPreferencesUtil().saveInt(OwnProviderPeriods.phoneKey, ended)
            : SharedPreferencesUtil().saveString(OwnProviderPeriods.key, '[[$ended,$ended]]'));
        await SharedPreferencesUtil.init();
        final dated = await fromPendant(_now() - 600);
        OwnProviderPeriods.pendantEmpty('pendant');
        final afterEmpty = await fromPendant(_now() - 3 * day);
        await automaticPass([dated, afterEmpty]);
        expect(uploads.toSet(), {dated.filePath, afterEmpty.filePath});
      });
    }

    for (final next in ['owner', 'second']) {
      for (final (name, choose) in [
        ('chosen by hand', () => SharedPreferencesUtil().saveCustomSttConfig(_onPhone)),
        ('chosen on a free plan', () => PhoneTranscriptionChoice.adopt(_onPhone, SharedPreferencesUtil())),
        (
          'already left for Omi',
          () async {
            await SharedPreferencesUtil().saveCustomSttConfig(_onPhone);
            await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
          }
        ),
      ]) {
        test('"This phone" $name, sign-out, sign-in as $next: the sound on the pendant waits', () async {
          await choose();
          final at = _now() - 600;
          // The order of a sign-out: the providers first, then the preferences.
          UsageProvider().clearUserData();
          await Future<void>.delayed(const Duration(milliseconds: 50));
          await clearPreferencesForSignOut();
          await SharedPreferencesUtil.init(); // a restart before the sign-in
          SharedPreferencesUtil().uid = next;
          for (final restarted in [false, true]) {
            if (restarted) await SharedPreferencesUtil.init();
            final wal = await fromPendant(at);
            expect(wal.processing, WalProcessing.cloud, reason: 'not transcribed for this sign-in');
            await automaticPass([wal]);
            expect(uploads, isEmpty);
          }
        });
      }
    }

    test('on Omi again, a restart of the same account still transcribes that sound on the phone', () async {
      await SharedPreferencesUtil().saveCustomSttConfig(_onPhone);
      final at = _now() - 600;
      await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
      await SharedPreferencesUtil.init();
      SharedPreferencesUtil().uid = 'owner';
      expect((await fromPendant(at)).processing, WalProcessing.phoneDrain);
    });

    test('an own provider chosen after "This phone" and still on: the end of "This phone" does not end it', () async {
      await SharedPreferencesUtil().saveCustomSttConfig(_onPhone);
      await SharedPreferencesUtil().saveCustomSttConfig(_own);
      SharedPreferencesUtil().uid = 'second';
      expect(OwnProviderPeriods.isOpen, isTrue);
    });

    /// A file that native code saved, taken in by the real scan. The watch names the owner in a receipt.
    Future<Wal> nativeFile(LocalWalSyncImpl sync, int at, {required bool watch}) async {
      final session = 'a' * 32;
      final file = watch
          ? 'audio_omibatchwatch${session}s0_pcm16_16000_1_fs160_$at.bin'
          : 'audio_omibatchlimitless_opus_fs320_16000_1_fs320_$at.bin';
      await File('${dir.path}/$file').writeAsBytes([
        for (var i = 0; i < 50; i++) ...[1, 0, 0, 0, 7]
      ]);
      if (watch) {
        final receipt = await File('${dir.path}/.watch-receipts/$file').create(recursive: true);
        await receipt.writeAsString(jsonEncode({
          'metadata': {'version': 1, 'sessionID': session, 'segment': 0, 'startedAt': at, 'ownerUID': 'owner'},
          'digest': 'a' * 64,
        }));
      }
      await NativeRecordingIntake(sync, directory: () async => dir, dedupeOff: () async => true).scan();
      return sync.nativeWalForFileName(file)!;
    }

    for (final watch in [true, false]) {
      for (final choice in [_own, _onPhone]) {
        for (final signOut in [true, false]) {
          for (final savedBefore in [true, false]) {
            test(
                '${watch ? 'watch' : 'old batch'} file, ${choice.provider.name}, then ${signOut ? 'a sign-out' : 'Omi'}, '
                'taken in ${savedBefore ? 'before' : 'after'}: it waits, a later one uploads', () async {
              final sync = await ledger();
              await sync.loadForOnDeviceWorker();
              final at = _now();
              await SharedPreferencesUtil().saveCustomSttConfig(choice);
              final before = savedBefore ? await nativeFile(sync, at, watch: watch) : null;
              await (signOut
                  ? signOutAndIn('owner')
                  : SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig));
              final wal = before ?? await nativeFile(sync, at, watch: watch);
              await Future<void>.delayed(const Duration(milliseconds: 2100)); // periods count in seconds
              final later = await nativeFile(sync, _now(), watch: watch);
              await automaticPass([wal, later]);
              expect(uploads, [later.filePath]);
            });
          }
        }
      }
    }

    test('someone who always used Omi: a watch file uploads', () async {
      final sync = await ledger();
      await sync.loadForOnDeviceWorker();
      final wal = await nativeFile(sync, _now() - 60, watch: true);
      await automaticPass([wal]);
      expect(uploads, [wal.filePath]);
    });

    test('a yes covers neither pendant sound recorded after it nor another account', () async {
      await SharedPreferencesUtil().saveCustomSttConfig(_own);
      OwnProviderHold.approve(const [], pendant: true);
      expect(OwnProviderHold.holds(await fromPendant(_now() - 60)), isFalse);
      expect(OwnProviderHold.holds(await fromPendant(_now() + 5)), isTrue);
      await signOutAndIn('second');
      expect(OwnProviderHold.holds(await fromPendant(_now() - 60)), isTrue);
      expect(OwnProviderPeriods.pendantApproval(_now() - 60, 'pendant'), isNull);
      OwnProviderHold.approve(const []); // the second account's yes names no pendant
      expect(OwnProviderHold.holds(await fromPendant(_now() - 60)), isTrue);
    });

    test('a live recording saved after the choice changed keeps the time it was recorded in', () async {
      Wal live(String device) => Wal(
          timerStart: _now(),
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.mem,
          device: device,
          ownerUid: 'owner',
          data: List.generate(3000, (_) => [0, 0, 0, 1, 2, 3]));
      await SharedPreferencesUtil().saveCustomSttConfig(_own);
      final own = live('omi');
      final sync = await ledger()
        ..testWals = [own];
      await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
      await sync.syncAll();
      expect(own.storage, WalStorage.disk);
      expect(own.ownProviderAt, greaterThan(0));
      await sync.syncAll();
      expect(uploads, isEmpty);
    });

    test('an update while "This phone" is selected covers the sound on the pendant too', () async {
      SharedPreferences.setMockInitialValues({
        'uid': 'owner',
        'batchAudioDir': dir.path,
        'customSttConfig': jsonEncode(_onPhone.toJson()),
      });
      await SharedPreferencesUtil.init();
      final at = _now() - day;
      await signOutAndIn('owner');
      expect(OwnProviderHold.holds(await fromPendant(at)), isTrue);
    });

    test('a Sync confirmed on Omi takes the "This phone" sound still on the pendant', () async {
      await SharedPreferencesUtil().saveCustomSttConfig(_onPhone);
      final at = _now();
      await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
      final onPendant = Wal(
          timerStart: at,
          codec: BleAudioCodec.opus,
          seconds: 60,
          storage: WalStorage.sdcard,
          status: WalStatus.miss,
          device: 'pendant');
      expect(OwnProviderHold.asksBeforeSync(onPendant), isTrue);
      expect(OwnProviderHold.keptForPhone(onPendant), isTrue, reason: 'the question names no other provider');
      OwnProviderHold.approve([onPendant], pendant: true);
      final wal = await fromPendant(at);
      await automaticPass([wal]);
      expect(uploads, [wal.filePath]);
    });

    test('the phone clock was behind at the switch to Omi, then corrected', () async {
      // Switched 10 minutes ago, saved as two hours earlier. The pendant's clock is right.
      await usedOwnProvider(endedAgo: 600 + 7200);
      final own = await fromPendant(_now() - 3600);
      await automaticPass([own]);
      expect(uploads, isEmpty);
      OwnProviderPeriods.pendantEmpty('pendant');
      final omi = await fromPendant(_now() - 60);
      await automaticPass([own, omi]);
      expect(uploads, [omi.filePath]);
    });

    test('a yes for the pendant ends after two hours, a restart, or when the phone clock is set back', () async {
      await SharedPreferencesUtil().saveCustomSttConfig(_own);
      final phone = _Phone();
      Future<bool> waits(int recorded) =>
          withClock(phone, () async => OwnProviderHold.holds(await fromPendant(recorded)));
      void yes() => withClock(phone, () => OwnProviderHold.approve(const [], pendant: true));
      final now = _now();

      yes();
      expect(await waits(now - 60), isFalse);
      phone.pass(7199);
      expect(await waits(now - 60), isFalse);
      phone.pass(1);
      expect(await waits(now - 60), isTrue);

      yes();
      await SharedPreferencesUtil.init();
      expect(await waits(now - 60), isTrue, reason: 'a restart');

      // The clock ran two hours ahead at the tap. Corrected, its date has passed again three hours later.
      phone.ahead += 7200;
      yes();
      phone.ahead -= 7200;
      phone.pass(3 * 3600);
      expect(await waits(now), isTrue);
      yes();
      expect(await waits(now), isFalse, reason: 'a new yes counts');
    });

    test('sound the phone saved itself keeps its mark over a restart, a sign-out and a changed period', () async {
      await SharedPreferencesUtil().saveCustomSttConfig(_own);
      final sync = await ledger();
      final own = await recording('own.bin', at: _now());
      await sync.addExternalWal(own, admittedGeneration: sync.sessionGeneration);
      expect(own.ownProviderAt, greaterThan(0));
      await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
      final omi = await recording('omi.bin', at: _now() + 120);
      await sync.addExternalWal(omi, admittedGeneration: sync.sessionGeneration);
      expect(omi.ownProviderAt, 0);

      SharedPreferences.setMockInitialValues({'uid': 'owner', 'batchAudioDir': dir.path});
      await SharedPreferencesUtil.init();
      await automaticPass([Wal.fromJson(own.toJson()), Wal.fromJson(omi.toJson())]);
      expect(uploads, ['omi.bin']);
    });
  });

  test('a confirmed Sync goes on after a restart, until the sign-out', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final own = await recording('own.bin', at: _now());
    await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    OwnProviderHold.approve([own]);
    await SharedPreferencesUtil.init();
    expect(OwnProviderHold.holds(own), isFalse);
    await signOutAndIn('owner');
    expect(OwnProviderHold.holds(own), isTrue);
    OwnProviderHold.approve([own]);
    await automaticPass([own]);
    expect(uploads, ['own.bin']);
  });

  test('the status names waiting audio only when nothing else is pending', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final own = await recording('own.bin', at: _now());
    await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    final omi = await recording('omi.bin', at: _now() + 120);
    AudioPipelineStatus of(List<Wal> rows, {bool online = true}) => AudioPipelineStatus.of(rows,
        transferActive: false, uploadsFailing: false, online: online, manualSyncOnly: false, ringSeconds: 0);
    expect(of([omi, own]).state, AudioPipelineState.uploading);
    expect(of([omi, own]).phoneSeconds, 60);
    expect(of([omi, own], online: false).state, AudioPipelineState.waitingForInternet);
    final alone = [own];
    expect(of(alone).state, AudioPipelineState.autoUploadOff);
    OwnProviderHold.approve([own]);
    expect(of(alone).state, AudioPipelineState.uploading, reason: 'the same list, after the confirmation');
  });

  Future<BuildContext> pump(WidgetTester tester, List<Wal> missing, {bool saved = true}) async {
    late BuildContext context;
    await tester.pumpWidget(ChangeNotifierProvider<SyncProvider>.value(
      value: _Sync(missing, saved),
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Builder(builder: (c) {
          context = c;
          return const Scaffold();
        }),
      ),
    ));
    return context;
  }

  Wal row(int at) => Wal(
      timerStart: at,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      filePath: 'x.bin');

  testWidgets('Sync asks first when such a recording waits, although Omi is selected now', (tester) async {
    final at = _now();
    await tester.runAsync(() async {
      await SharedPreferencesUtil().saveCustomSttConfig(_own);
      await signOutAndIn('owner');
    });
    final context = await pump(tester, [row(at)]);
    final answer = confirmSyncForCustomStt(context);
    await tester.pumpAndSettle();
    expect(find.text('Sync uses Omi transcription'), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(await answer, isFalse);
    expect(OwnProviderHold.holds(row(at)), isTrue, reason: 'a cancel approves nothing');
  });

  testWidgets('Cancel keeps only the asked recordings; the ones made with Omi go', (tester) async {
    final at = _now();
    await tester.runAsync(() async {
      await SharedPreferencesUtil().saveCustomSttConfig(_own);
      await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    });
    final context = await pump(tester, [row(at), row(at - 3600)]);
    final answer = confirmSyncForCustomStt(context);
    await tester.pumpAndSettle();
    expect(find.textContaining('were made with your own transcription provider'), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(await answer, isTrue);
    expect(OwnProviderHold.holds(row(at)), isTrue);
    expect(OwnProviderHold.holds(row(at - 3600)), isFalse);
  });

  testWidgets('a confirmed Sync approves; on one recording only that one', (tester) async {
    final at = _now();
    await tester.runAsync(() async {
      await SharedPreferencesUtil().saveCustomSttConfig(_own);
      await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    });
    final first = row(at), other = row(at)..device = 'other';
    final context = await pump(tester, [first, other]);
    Future<void> confirm(Future<bool> answer) async {
      await tester.pumpAndSettle();
      await tester.tap(find.text('Sync').last);
      await tester.pumpAndSettle();
      expect(await answer, isTrue);
    }

    await confirm(confirmSyncForCustomStt(context, only: [first]));
    expect(OwnProviderHold.holds(first), isFalse);
    expect(OwnProviderHold.holds(other), isTrue);
    await confirm(confirmSyncForCustomStt(context));
    expect(OwnProviderHold.holds(other), isFalse);
  });

  for (final saved in [true, false]) {
    testWidgets('a yes that ${saved ? 'is' : 'cannot be'} saved', (tester) async {
      await tester.runAsync(() => SharedPreferencesUtil().saveCustomSttConfig(_own));
      final context = await pump(tester, [row(_now())], saved: saved);
      final answer = confirmSyncForCustomStt(context);
      await tester.pumpAndSettle();
      await tester.tap(find.text('Sync').last);
      await tester.pumpAndSettle();
      expect(await answer, isTrue);
      await tester.pump();
      expect(find.text("Couldn't save that change."), saved ? findsNothing : findsOneWidget);
    });
  }

  testWidgets('with the own provider still selected the text and Cancel are as before', (tester) async {
    await tester.runAsync(() => SharedPreferencesUtil().saveCustomSttConfig(_own));
    final context = await pump(tester, [row(_now()), row(_now() - 3600)]);
    final answer = confirmSyncForCustomStt(context);
    await tester.pumpAndSettle();
    expect(find.textContaining('were made with your own transcription provider'), findsNothing);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(await answer, isFalse);
  });

  testWidgets('a tap on one recording asks only for a recording made with the own provider', (tester) async {
    final at = _now();
    await tester.runAsync(() async {
      await SharedPreferencesUtil().saveCustomSttConfig(_own);
      await signOutAndIn('owner');
    });
    LocalRecording kept(int start) => LocalRecording.fromWal(row(start), filePath: '/x.bin', sizeBytes: 1);
    final context = await pump(tester, [row(at)]);
    expect(await confirmTranscribeForCustomStt(context, [kept(at - 3600)]), isTrue);
    final answer = confirmTranscribeForCustomStt(context, [kept(at - 3600), kept(at)]);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(await answer, isFalse);
  });

  testWidgets('Sync does not ask someone who always used Omi', (tester) async {
    final context = await pump(tester, [row(_now() - 3600)]);
    expect(await confirmSyncForCustomStt(context), isTrue);
    await tester.pumpAndSettle();
    expect(find.text('Sync uses Omi transcription'), findsNothing);
  });
}

class _Sync extends ChangeNotifier implements SyncProvider {
  _Sync(this.missingWals, this.saved);

  @override
  final List<Wal> missingWals;
  final bool saved;

  @override
  Future<bool> saveSyncApprovals() async => saved;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// A phone whose clock can be wrong, or corrected, while time passes.
class _Phone extends Clock {
  _Phone({this.ahead = 0});
  int ahead;
  int passed = 0;
  final _start = DateTime.now();

  void pass(int seconds) => passed += seconds;

  @override
  DateTime now() => _start.add(Duration(seconds: ahead + passed));

  @override
  Stopwatch stopwatch() => _Passed(this);
}

class _Passed extends Fake implements Stopwatch {
  _Passed(this.phone) : from = phone.passed;
  final _Phone phone;
  final int from;

  @override
  void start() {}

  @override
  Duration get elapsed => Duration(seconds: phone.passed - from);
}
