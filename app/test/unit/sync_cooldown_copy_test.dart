import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/conversations/sync_cooldown_copy.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:shared_preferences/shared_preferences.dart';

Wal _wal({
  WalStorage storage = WalStorage.disk,
  String? filePath = 'audio_1790730000.bin',
  int timerStart = 1790730000,
  WalStatus status = WalStatus.miss,
  bool holdForUser = false,
  bool onDeviceOnly = false,
}) =>
    Wal(
      timerStart: timerStart,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: status,
      storage: storage,
      device: 'omi',
      filePath: filePath,
      holdForUser: holdForUser,
      onDeviceOnly: onDeviceOnly,
    );

void main() {
  final l = AppLocalizationsEn();

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('syncCooldownTitle', () {
    test('never reuses the neutral ready-count copy', () {
      // #10948: backfillPaced mapped to syncCardReadyCount, so a sync stalled
      // behind a re-arming cooldown read as ordinary pending work for a full
      // day. Every reason, present and future, must read as a cooldown.
      final readyCounts = [for (var count = 0; count < 30; count++) l.syncCardReadyCount(count)];

      for (final reason in [null, ...RateLimitReason.values]) {
        final title = syncCooldownTitle(reason, l);
        expect(title, isNotEmpty, reason: '$reason has no cooldown copy');
        expect(readyCounts, isNot(contains(title)), reason: '$reason renders as the benign ready-count');
      }
    });

    test('distinguishes a server capacity pause from a fair-use restriction', () {
      expect(syncCooldownTitle(RateLimitReason.backendBusy, l), l.syncCardBackendBusy);
      expect(syncCooldownTitle(RateLimitReason.fairUse, l), l.syncCardRateLimited);
    });

    test('a dispatch hold reads as a short pause that resumes on its own, not server capacity', () {
      final title = syncCooldownTitle(RateLimitReason.dispatchHold, l);
      expect(title, l.syncCardUploadsPaused);
      expect(title, isNot(l.syncCardBackendBusy));
    });

    for (final prefs in [
      {'autoSyncOfflineRecordings': false},
      {'customSttConfig': '{"provider":"deepgramLive"}'},
    ]) {
      test('no automatic resume with ${prefs.keys.single}', () async {
        SharedPreferences.setMockInitialValues(prefs);
        await SharedPreferencesUtil.init();
        for (final reason in [null, ...RateLimitReason.values]) {
          final paused =
              reason == RateLimitReason.fairUse ? l.fairUseBannerStatus(l.syncCardBackendBusy) : l.syncCardBackendBusy;
          expect(syncCooldownTitle(reason, l), paused, reason: '$reason');
        }
      });
    }

    test('server pacing reads as a pause in every locale: no outage, no location, no dashes', () {
      // Users read "Omi servers are busy" as an outage and stopped recording. The cooldown is
      // account-wide, so the title says nothing about where the audio is.
      expect(l.syncCardBackendBusy.toLowerCase(), isNot(contains('busy')));
      expect(l.syncCardBackendBusy.toLowerCase(), isNot(contains('phone')));
      for (final locale in AppLocalizations.supportedLocales) {
        final loc = lookupAppLocalizations(locale);
        for (final copy in [loc.syncCardBackendBusy, loc.syncCardPausedOnPhone]) {
          expect(copy, isNot(matches(RegExp('[–—]'))), reason: '$locale: $copy');
          expect(copy, isNot(matches(RegExp(r'\d'))), reason: '$locale: count-free, no plural forms');
        }
      }
    });
  });

  group('syncCooldownHint', () {
    String? hint(List<Wal> pending, [RateLimitReason reason = RateLimitReason.backendBusy]) =>
        syncCooldownHint(reason, l, pending: pending);

    test('only server pacing gets a line', () {
      for (final reason in [null, ...RateLimitReason.values]) {
        if (reason == RateLimitReason.backendBusy || reason == RateLimitReason.planRefused) continue;
        expect(syncCooldownHint(reason, l, pending: [_wal()]), isNull, reason: '$reason');
      }
    });

    test('a plan refusal says what ends it, whatever is waiting', () {
      expect(hint(const [], RateLimitReason.planRefused), l.phoneKeptAudioUnsupported);
      expect(hint([_wal(storage: WalStorage.sdcard)], RateLimitReason.planRefused), l.phoneKeptAudioUnsupported);
    });

    test('names the phone only when every waiting recording has a file there, with no count', () {
      // Two fragments of one grouped recording read the same as one: the line has no count.
      final fragments = [_wal(timerStart: 1790730060, filePath: 'b.bin'), _wal(filePath: 'a.bin')];
      expect(hint(fragments), l.syncCardPausedOnPhone);
      expect(hint([_wal()]), l.syncCardPausedOnPhone);

      expect(hint(const []), isNull);
      expect(hint([_wal(storage: WalStorage.sdcard)]), isNull, reason: 'pendant-only audio');
      expect(hint([_wal(), _wal(storage: WalStorage.sdcard)]), isNull, reason: 'part still on the pendant');
      expect(hint([_wal(holdForUser: true)]), isNull, reason: 'held for a manual upload');
      expect(hint([_wal(), _wal(holdForUser: true)]), isNull, reason: 'one held recording');
      // Phone-only custody never joins a cloud drain, so it is not waiting behind the pause.
      expect(hint([_wal(onDeviceOnly: true)]), isNull, reason: 'kept on the phone, never uploaded');
      expect(hint([_wal(), _wal(onDeviceOnly: true)]), isNull, reason: 'one phone-only recording');
      expect(hint([_wal(filePath: null)]), isNull, reason: 'index row without a file path');
      expect(hint([_wal(filePath: '')]), isNull, reason: 'index row with an empty path');
      expect(hint([_wal(), _wal(status: WalStatus.uploaded)]), isNull, reason: 'part already with the server');
    });
  });
}
