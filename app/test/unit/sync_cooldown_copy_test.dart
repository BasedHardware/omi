import 'package:flutter_test/flutter_test.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/conversations/sync_cooldown_copy.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';

void main() {
  final l = AppLocalizationsEn();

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

    test('server pacing reads as a queue with the audio safe, never as an outage', () {
      // Users read "Omi servers are busy" as an outage, stopped recording and filled the pendant.
      final title = syncCooldownTitle(RateLimitReason.backendBusy, l);
      expect(title.toLowerCase(), isNot(contains('busy')));
      expect(title.toLowerCase(), contains('queued'));
      expect(syncCooldownHint(RateLimitReason.backendBusy, l), l.syncCardQueuedHint);
      for (final copy in [title, l.syncCardQueuedHint]) {
        expect(copy, isNot(matches(RegExp('[\u2013\u2014]'))), reason: 'no em or en dashes');
      }
    });

    test('only server pacing gets the keep-wearing line', () {
      for (final reason in [null, ...RateLimitReason.values]) {
        if (reason == RateLimitReason.backendBusy) continue;
        expect(syncCooldownHint(reason, l), isNull, reason: '$reason');
      }
    });
  });
}
