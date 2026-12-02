import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/summary_fixtures.dart';
import '../support/recording_analytics.dart';

/// Conversation Reprocess Requested is the churn quality KPI's source: every regeneration reports
/// what asked for it and what the server returned, next to the legacy Re-process Memory.
void main() {
  late RecordingAnalytics analytics;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
  });

  tearDown(AnalyticsManager.resetForTesting);

  Future<void> run(
    ReprocessResult result, {
    String? appId,
    ConversationReprocessRequestedTrigger? trigger,
  }) async {
    final provider = summaryProvider(
      summaryConversation(),
      reprocess: (id, {appId, requireSpeakerReceipt = false, forceOmi = false}) async => result,
      catalog: [summaryApp('pg', 'Paul Graham')],
    );
    addTearDown(provider.dispose);
    if (trigger == null) {
      await provider.reprocessConversation(appId: appId);
    } else {
      await provider.reprocessConversation(appId: appId, trigger: trigger);
    }
    await AnalyticsManager.flushPending(force: true);
  }

  test('a summary the reader asked for reports its trigger and success', () async {
    await run(
      ReprocessSuccess(summaryConversation(overview: 'Done')),
      trigger: ConversationReprocessRequestedTrigger.overflowMenu,
    );
    analytics.expectSingle('Conversation Reprocess Requested', {'trigger': 'overflow_menu', 'result': 'success'});
    expect(analytics.names, contains('Re-process Memory'));
  });

  test('a 200 without the requested summary is a failed result', () async {
    await run(
      ReprocessSuccess(summaryConversation(overview: 'Omi wrote this')),
      appId: 'pg',
      trigger: ConversationReprocessRequestedTrigger.templateSwitch,
    );
    analytics.expectSingle('Conversation Reprocess Requested', {'trigger': 'template_switch', 'result': 'failed'});
  });

  test('direct retries classify a 200 without an Omi summary as failed', () async {
    final result = ReprocessSuccess(summaryConversation());
    final manager = PlatformManager.instance.analytics;
    for (final trigger in [
      ConversationReprocessRequestedTrigger.activityRetry,
      ConversationReprocessRequestedTrigger.listRetry,
      ConversationReprocessRequestedTrigger.syncedListRetry,
    ]) {
      manager.conversationReprocessRequested(trigger, result);
    }
    await AnalyticsManager.flushPending(force: true);

    expect(
      analytics.propertiesOf('Conversation Reprocess Requested').map((event) => (event['trigger'], event['result'])),
      [('activity_retry', 'failed'), ('list_retry', 'failed'), ('synced_list_retry', 'failed')],
    );
  });

  test('server refusals keep their own result, and an unnamed caller is unknown', () async {
    await run(const ReprocessBusy());
    await run(const ReprocessRateLimited());
    await run(const ReprocessTranscriptionPending());
    await run(const ReprocessFailed(statusCode: 500));
    await run(const ReprocessProviderAccountFailure(code: ReprocessProviderAccountCode.invalidKey));
    expect(
        analytics
            .propertiesOf('Conversation Reprocess Requested')
            .map((p) => {'trigger': p['trigger'], 'result': p['result']})
            .toList(),
        [
          {'trigger': 'unknown', 'result': 'busy'},
          {'trigger': 'unknown', 'result': 'rate_limited'},
          {'trigger': 'unknown', 'result': 'transcription_pending'},
          {'trigger': 'unknown', 'result': 'failed'},
          {'trigger': 'unknown', 'result': 'failed'},
        ]);
  });

  test('a regeneration that finishes after the reader left still reports', () async {
    final pending = Completer<ReprocessResult>();
    final provider = summaryProvider(
      summaryConversation(),
      reprocess: (id, {appId, requireSpeakerReceipt = false, forceOmi = false}) => pending.future,
    );
    final request =
        provider.reprocessConversation(trigger: ConversationReprocessRequestedTrigger.transcriptFailedRetry);
    provider.dispose();
    pending.complete(ReprocessSuccess(summaryConversation(overview: 'Done')));
    await request;
    await AnalyticsManager.flushPending(force: true);
    analytics
        .expectSingle('Conversation Reprocess Requested', {'trigger': 'transcript_failed_retry', 'result': 'success'});
  });
}
