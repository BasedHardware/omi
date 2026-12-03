import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/conversations/sync_cooldown_copy.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:shared_preferences/shared_preferences.dart';

Wal _wal({WalStorage storage = WalStorage.disk}) => Wal(
      timerStart: 1790730000,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: storage,
      device: 'omi',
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

    test('server pacing reads as a pause in every locale: no outage, no location, no dashes', () {
      // Users read "Omi servers are busy" as an outage and stopped recording. The cooldown is
      // account-wide, so the title says nothing about where the audio is.
      expect(l.syncCardBackendBusy.toLowerCase(), isNot(contains('busy')));
      expect(l.syncCardBackendBusy.toLowerCase(), isNot(contains('phone')));
      for (final locale in AppLocalizations.supportedLocales) {
        final loc = lookupAppLocalizations(locale);
        for (final copy in [loc.syncCardBackendBusy, loc.syncCardPausedRetries(2), loc.syncCardPausedTapSync(2)]) {
          expect(copy, isNot(matches(RegExp('[–—]'))), reason: '$locale: $copy');
        }
        expect(loc.syncCardPausedRetries(7), contains('7'), reason: '$locale names the count');
      }
    });
  });

  group('syncCooldownHint', () {
    test('only server pacing gets a line, and only with a pending copy on this phone', () {
      for (final reason in [null, ...RateLimitReason.values]) {
        if (reason == RateLimitReason.backendBusy) continue;
        expect(syncCooldownHint(reason, l, pending: [_wal()]), isNull, reason: '$reason');
      }
      expect(syncCooldownHint(RateLimitReason.backendBusy, l, pending: const []), isNull);
      expect(syncCooldownHint(RateLimitReason.backendBusy, l, pending: [_wal(storage: WalStorage.sdcard)]), isNull,
          reason: 'audio still on the pendant is not on this phone');
      expect(syncCooldownHint(RateLimitReason.backendBusy, l, pending: [_wal(), _wal()]), l.syncCardPausedRetries(2));
    });

    test('Auto Sync off points at Sync instead of promising a retry', () {
      SharedPreferencesUtil().autoSyncOfflineRecordings = false;
      expect(syncCooldownHint(RateLimitReason.backendBusy, l, pending: [_wal()]), l.syncCardPausedTapSync(1));
    });
  });
}
