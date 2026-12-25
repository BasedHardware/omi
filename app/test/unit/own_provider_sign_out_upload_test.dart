import 'dart:convert';
import 'dart:io';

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
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/own_provider_hold.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/sync/auto_upload_gate.dart';
import 'package:omi/utils/sync_confirmation.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/custody_test_helpers.dart';

/// Audio recorded with the user's own transcription provider never goes to Omi by itself, also after
/// a sign-out has erased that choice. Audio recorded with Omi's transcription still does.
const _own = CustomSttConfig(provider: SttProvider.deepgramLive, apiKey: 'k');

int _now() => DateTime.now().millisecondsSinceEpoch ~/ 1000;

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
    await signOutAndIn('owner');
    await automaticPass([old]);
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
    OwnProviderHold.approveRecorded();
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
    OwnProviderHold.approve(tapped);
    expect(OwnProviderHold.holds(tapped), isFalse);
    expect(OwnProviderHold.holds(other), isTrue);
  });

  test('the sync pages say such a recording waits for a Sync, and only such a recording', () async {
    await SharedPreferencesUtil().saveCustomSttConfig(_own);
    final own = await recording('own.bin', at: _now());
    await signOutAndIn('owner');
    final omi = await recording('omi.bin', at: _now() + 120);
    expect(autoUploadOff(), isNull);
    expect(autoUploadOffShown(syncing: false, rows: [omi, own]), AutoUploadOff.customStt);
    expect(autoUploadOffShown(syncing: true, rows: [omi, own]), isNull);
    expect(autoUploadOffShown(syncing: false, rows: [omi]), isNull);
  });

  test('Omi and on-device transcription record no period; an unreadable value covers what was recorded', () async {
    final prefs = await SharedPreferences.getInstance();
    await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    await SharedPreferencesUtil().saveCustomSttConfig(const CustomSttConfig(provider: SttProvider.onDeviceWhisper));
    await signOutAndIn('owner');
    expect(OwnProviderPeriods.isEmpty, isTrue);
    expect(prefs.containsKey(OwnProviderPeriods.key), isFalse);

    SharedPreferences.setMockInitialValues({'uid': 'owner', OwnProviderPeriods.key: 'broken'});
    await SharedPreferencesUtil.init();
    expect(OwnProviderPeriods.covers(_now() - 86400, 60), isTrue);
    expect(OwnProviderPeriods.covers(_now() + 120, 60), isFalse);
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

  Future<BuildContext> pump(WidgetTester tester, List<Wal> missing) async {
    late BuildContext context;
    await tester.pumpWidget(ChangeNotifierProvider<SyncProvider>.value(
      value: _Sync(missing),
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Builder(builder: (c) {
          context = c;
          return const SizedBox();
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
  _Sync(this.missingWals);

  @override
  final List<Wal> missingWals;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
