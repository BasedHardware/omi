import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/utils/analytics/adapters/posthog_adapter.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_choice.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/firmware_update_telemetry.dart';
import 'package:omi/utils/analytics/product_telemetry.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '2.3.4',
      buildNumber: '567',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
  });

  tearDown(AnalyticsManager.resetForTesting);

  test('a cached legacy email backfills email once per account', () async {
    const channel = MethodChannel('posthog_flutter');
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    final updates = <Map>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'identify' && call.arguments['userProperties'] != null) {
        updates.add(call.arguments['userProperties'] as Map);
      }
      return call.method == 'distinctId' ? SharedPreferencesUtil().uid : null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    const email = 'a@example.org';
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(r'_ph_lastset_a:$email', 's:$email');
    final adapter = PostHogAnalyticsAdapter(apiKey: 'test');
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    for (final uid in ['a', 'b']) {
      SharedPreferencesUtil().uid = uid;
      AnalyticsManager().bindIdentity(uid);
      AnalyticsManager().setUserProperty(r'$email', email);
      AnalyticsManager().setUserProperty(r'$email', email);
      await adapter.deliver(eventName: 'Test', properties: {});
    }
    expect(updates, [
      {'email': email},
      {r'$email': email, 'email': email},
    ]);
  });

  test('init returns when the analytics SDK hangs', () async {
    final adapter = _FakeAnalyticsAdapter(hangInit: true);
    AnalyticsManager.configure(adapter);

    final elapsed = Stopwatch()..start();
    await AnalyticsManager.init(timeout: const Duration(milliseconds: 10));
    elapsed.stop();

    expect(adapter.isInitialized, isFalse);
    expect(elapsed.elapsed, lessThan(const Duration(milliseconds: 250)));
  });

  test('track queues events and flushes them after init', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);

    AnalyticsManager().track('Queued Event', properties: {'count': 1, 'ignored': null});
    expect(adapter.events, isEmpty);
    expect(AnalyticsManager.queuedEventCountForTesting, 1);

    await AnalyticsManager.init();
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events, hasLength(1));
    expect(adapter.events.single.eventName, 'Queued Event');
    // platform/trigger stamping lives at the PostHog SDK boundary now, so the
    // manager's governed emission payload carries only the main-contract globals.
    expect(adapter.events.single.properties, {
      'count': 1,
      'app_platform': 'unknown',
      'app_version': '2.3.4',
      'app_build': '567',
    });
    expect(AnalyticsManager.queuedEventCountForTesting, 0);
  });

  test('capture-wedge family events copy app_build onto build', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();

    AnalyticsManager().track('Mobile Held WAL Backlog', properties: {'held_wal_count': 2});
    AnalyticsManager().track('Local WAL Stuck', properties: {'pending_wal_count': 2});
    AnalyticsManager().track('Recording Start Failed', properties: {'failure_class': 'capture_unavailable'});
    AnalyticsManager().track('Capture Recovery Resolved', properties: {'trigger': 'upload_silence'});
    AnalyticsManager().track('Device Connected', properties: {'type': 'omi'});
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events.map((event) => event.eventName), [
      'Mobile Held WAL Backlog',
      'Local WAL Stuck',
      'Recording Start Failed',
      'Capture Recovery Resolved',
      'Device Connected',
    ]);
    for (final event in adapter.events.take(4)) {
      expect(event.properties['build'], '567', reason: event.eventName);
      expect(event.properties['app_build'], '567', reason: event.eventName);
    }
    expect(adapter.events.last.properties.containsKey('build'), isFalse);
    expect(adapter.events.last.properties['app_build'], '567');
  });

  test('SDK setup completing after caller deadline recovers queued events', () async {
    final adapter = _DelayedAdapter();
    AnalyticsManager.configure(adapter);
    AnalyticsManager().track('late-ready');
    await AnalyticsManager.init(timeout: const Duration(milliseconds: 5));
    expect(AnalyticsManager.healthSnapshot['ready'], false);
    adapter.gate.complete();
    await Future<void>.delayed(const Duration(milliseconds: 20));
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events.map((e) => e.eventName), ['late-ready']);
  });

  test('manager emissions stay attribution-free; classification lives at the SDK boundary', () async {
    // The governed manager payload is pinned exactly by the C7 spine contract, so
    // platform/trigger enrichment must NOT appear at this boundary.
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();

    AnalyticsManager().track('Mobile Background Resource Session');
    AnalyticsManager().track('custom background event', properties: {'trigger': 'background'});
    await AnalyticsManager.flushPending(force: true);

    final byName = {for (final e in adapter.events) e.eventName: e.properties};
    expect(byName['Mobile Background Resource Session']?['trigger'], isNull);
    expect(byName['Mobile Background Resource Session']?['platform'], isNull);
    expect(byName['custom background event']?['trigger'], 'background'); // explicit caller property passes through
  });

  test('account created event carries platform for signup cohort analysis', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();

    AnalyticsManager().accountCreated(authProvider: 'apple');
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events, hasLength(1));
    expect(adapter.events.single.eventName, 'Account Created');
    // attribution now stamps at the PostHog SDK boundary, not the governed emission
    expect(adapter.events.single.properties['platform'], isNull);
    expect(adapter.events.single.properties['trigger'], isNull);
  });

  test('awaited retry preserves occurrence identity and session context', () async {
    final adapter = _DeliveryAdapter()..failures = 1;
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    AnalyticsManager().setSessionContext('session-123');
    AnalyticsManager().track('retried');
    await AnalyticsManager.flushPending(force: true);
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.attempts, hasLength(2));
    expect(adapter.attempts.first, adapter.attempts.last);
    expect(adapter.attempts.last['app_session_id'], 'session-123');
    expect(adapter.attempts.last['event_id'], isNotEmpty);
    expect(adapter.attempts.last[r'$insert_id'], adapter.attempts.last['event_id']);
    expect(DateTime.parse(adapter.attempts.last['occurred_at'] as String).isUtc, true);
  });

  test('switching account discards events that have not reached the SDK', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    AnalyticsManager().bindIdentity('old');
    AnalyticsManager().track('old-identity');
    AnalyticsManager().bindIdentity('new');
    AnalyticsManager().track('new-identity');
    await AnalyticsManager.init();
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events.map((e) => e.eventName), ['new-identity']);
  });

  test('persisted opt out blocks queue and survives init', () async {
    SharedPreferences.setMockInitialValues({'product_analytics_enabled': false});
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    AnalyticsManager().track('before-consent-loaded');
    await AnalyticsManager.init();
    AnalyticsManager().track('after-consent-loaded');
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events, isEmpty);
    expect(AnalyticsManager.trackingEnabled, false);
  });

  // Account deletion passes the same full reset as Use a Different Account.
  for (final (name, leave) in [
    ('sign out', clearPreferencesForSignOut),
    ('use a different account', () => SharedPreferencesUtil().clear()),
  ]) {
    test('analytics stays off after $name and a restart, until someone turns it on', () async {
      var adapter = _FakeAnalyticsAdapter();
      Future<void> restart() async {
        AnalyticsManager.resetForTesting();
        await SharedPreferencesUtil.rawPreferences!.reload();
        AnalyticsManager.configure(adapter = _FakeAnalyticsAdapter());
      }

      Future<List<String>> sent(String event) async {
        AnalyticsManager().track(event);
        await AnalyticsManager.flushPending(force: true);
        return [for (final event in adapter.events) event.eventName];
      }

      await restart();
      await AnalyticsManager.init();
      SharedPreferencesUtil().uid = 'first';
      AnalyticsManager().bindIdentity('first');
      await AnalyticsManager().optOutTracking();

      await leave();
      AnalyticsManager().bindIdentity(null);
      expect(SharedPreferencesUtil().uid, isEmpty);
      expect(await sent('signed out'), isEmpty);

      await restart();
      AnalyticsManager().track('before the choice is loaded');
      await AnalyticsManager.init();
      AnalyticsManager().bindIdentity('second');
      expect(await sent('next account'), isEmpty);
      expect(AnalyticsManager.trackingEnabled, isFalse);

      AnalyticsManager().optInTracking();
      await pumpEventQueue();
      expect(await sent('turned on'), ['turned on']);
      await leave();
      await restart();
      expect(SharedPreferencesUtil().getBool(AnalyticsChoice.key), isTrue);
    });
  }

  test('cold boot waits for auth truth and resets persisted identified SDK state', () async {
    final adapter = _IdentityAdapter();
    AnalyticsManager.configure(adapter);
    final ready = <String?>[];
    AnalyticsManager.identityChanged = (identity, enabled) {
      if (enabled) ready.add(identity);
    };
    await AnalyticsManager.init();
    expect(adapter.transitions, isEmpty);
    AnalyticsManager().bindIdentity(null);
    expect(adapter.transitions.single.reset, true);
    expect(adapter.transitions.single.identity, isNull);
    AnalyticsManager().track('signed-out-event');
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events, isEmpty);
    adapter.transitions.single.result.complete('fresh-anonymous');
    await Future<void>.delayed(Duration.zero);
    await AnalyticsManager.flushPending(force: true);
    expect(ready, ['fresh-anonymous']);
    expect(adapter.events.map((event) => event.eventName), ['signed-out-event']);
  });

  test('identity reset request survives delayed SDK initialization', () async {
    final adapter = _IdentityAdapter();
    AnalyticsManager.configure(adapter);
    AnalyticsManager().bindIdentity('account-b');
    expect(adapter.transitions, isEmpty);
    final initialization = AnalyticsManager.init();
    await Future<void>.delayed(const Duration(milliseconds: 10));
    expect(adapter.transitions.single.identity, 'account-b');
    expect(adapter.transitions.single.reset, true);
    adapter.transitions.single.result.complete('account-b');
    await initialization;
  });

  test('late A to B to A identity completions cannot enable stale assignment', () async {
    final adapter = _IdentityAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    final ready = <String?>[];
    AnalyticsManager.identityChanged = (identity, enabled) {
      if (enabled) ready.add(identity);
    };
    AnalyticsManager().bindIdentity('account-a');
    AnalyticsManager().bindIdentity('account-b');
    AnalyticsManager().bindIdentity('account-a');
    AnalyticsManager().track('current-a');
    adapter.transitions[0].result.complete('account-a');
    adapter.transitions[1].result.complete('account-b');
    await Future<void>.delayed(Duration.zero);
    expect(ready, isEmpty);
    expect(adapter.events, isEmpty);
    adapter.transitions[2].result.complete('account-a');
    await Future<void>.delayed(Duration.zero);
    await AnalyticsManager.flushPending(force: true);
    expect(ready, ['account-a']);
    expect(adapter.events.map((event) => event.eventName), ['current-a']);
  });

  test('sign-in batches new person properties and subsequent calls send only changed fields', () async {
    final adapter = _IdentityAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    SharedPreferencesUtil().uid = 'account-a';
    AnalyticsManager().bindIdentity('account-a');
    adapter.transitions.single.result.complete('account-a');
    await Future<void>.delayed(Duration.zero);
    AnalyticsManager().identify(authMethod: 'email');
    AnalyticsManager().identify(authMethod: 'email');
    expect(adapter.profiles.single, containsPair('auth_method', 'email'));
    expect(adapter.profiles.single, contains('Notifications Enabled'));
    AnalyticsManager().identify(authMethod: 'google');
    expect(adapter.profiles.last, {'auth_method': 'google'});
    expect(adapter.profiles, hasLength(2));
  });

  test('stale preference identity and withdrawn consent cannot enqueue identify', () async {
    final adapter = _IdentityAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    AnalyticsManager().bindIdentity('account-b');
    adapter.transitions.single.result.complete('account-b');
    await Future<void>.delayed(Duration.zero);
    SharedPreferencesUtil().uid = 'account-a';
    AnalyticsManager().setUserProperty('example', true);
    AnalyticsManager().identify();
    expect(adapter.identifies, isEmpty);
    SharedPreferencesUtil().uid = 'account-b';
    AnalyticsManager().setUserProperty('example', true);
    expect(adapter.identifies, ['account-b']);
    AnalyticsManager().optOutTracking();
    AnalyticsManager().setUserProperty('example', false);
    AnalyticsManager().identify();
    expect(adapter.identifies, ['account-b']);
  });

  test('attempt started without consent never emits after consent is restored', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    AnalyticsManager().optOutTracking();
    final attempt = ProductTelemetry().start(ProductJourney.summaryFeedback);
    AnalyticsManager().optInTracking();
    attempt.complete(ProductOutcome.success);
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events.where((event) => event.eventName == 'Product Journey Outcome'), isEmpty);
  });

  test('page opens register context for native interaction events', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();

    AnalyticsManager().pageOpened('Settings');

    expect(adapter.interactionContexts, [const _InteractionContext(screenName: 'Settings', target: 'screen')]);
    expect(AnalyticsManager.currentScreen.value, 'Settings'); // what ScreenContextObserver saves
  });

  test('event-owned app context survives globals; globals fill absent keys', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();

    AnalyticsManager().track(
      'Context Event',
      properties: {'app_platform': 'bad-value', 'app_version': '0.0.0', 'app_build': '0'},
    );
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events.single.properties, containsPair('app_platform', 'bad-value'));
    expect(adapter.events.single.properties, containsPair('app_version', '0.0.0'));
    expect(adapter.events.single.properties, containsPair('app_build', '0'));
    AnalyticsManager().track('Context Missing', properties: {'app_version': 'observed'});
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events.last.properties, containsPair('app_version', 'observed'));
    expect(adapter.events.last.properties, containsPair('app_build', '567'));
  });

  test('explicitly unknown event-owned globals are not filled or replaced at delivery', () async {
    final adapter = _DeliveryAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    AnalyticsManager().track(
      'Capture Wedge Detected',
      properties: {'app_version': null, 'app_build': 'observed-build', 'build': null},
    );
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events.single.properties.containsKey('app_version'), false);
    expect(adapter.events.single.properties.containsKey('build'), false);
    expect(adapter.events.single.properties['app_build'], 'observed-build');
    expect(adapter.events.single.properties['app_platform'], 'unknown');
  });

  test('delivery preserves positive integer event schema versions and defaults invalid ones', () async {
    final adapter = _DeliveryAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    for (final version in <Object?>[2, 3, null, 0, -1, '2', 2.5, true]) {
      AnalyticsManager().track('Schema Event', properties: {'schema_version': version});
    }
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events.map((event) => event.properties['schema_version']), [2, 3, 1, 1, 1, 1, 1, 1]);
  });

  test('recording upload lifecycle keeps one correlation schema through the analytics boundary', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    final analytics = AnalyticsManager();

    analytics.recordingUploadStarted(
      attemptId: 'attempt-1',
      recordingId: 'recording-1',
      fileCount: 2,
      totalBytes: 4096,
      claimsLiveCapture: true,
    );
    analytics.recordingUploadCompleted(
      attemptId: 'attempt-1',
      recordingId: 'recording-1',
      fileCount: 2,
      totalBytes: 4096,
      claimsLiveCapture: true,
      durationSeconds: 1.25,
      result: 'accepted',
    );
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events.map((event) => event.eventName), ['Recording Upload Started', 'Recording Upload Completed']);
    expect(adapter.events.first.properties, {
      'upload_attempt_id': 'attempt-1',
      'recording_id': 'recording-1',
      'file_count': 2,
      'total_bytes': 4096,
      'claims_live_capture': true,
      'held_for_user': false,
      'upload_source': 'offline_audio_queue',
      'app_platform': 'unknown',
      'app_version': '2.3.4',
      'app_build': '567',
    });
    expect(adapter.events.last.properties, {
      ...adapter.events.first.properties,
      'duration_seconds': 1.25,
      'result': 'accepted',
    });
  });

  test('track retries adapter failures without throwing through the caller', () async {
    final adapter = _FakeAnalyticsAdapter(trackFailuresBeforeSuccess: 1);
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();

    AnalyticsManager().track('Retry Event');
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events, isEmpty);
    expect(AnalyticsManager.queuedEventCountForTesting, 1);

    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events, hasLength(1));
    expect(adapter.events.single.eventName, 'Retry Event');
    expect(AnalyticsManager.queuedEventCountForTesting, 0);
  });

  test('retry delay sequence starts with the first backoff slot', () {
    expect(AnalyticsManager.retryDelayForTesting(0), const Duration(seconds: 1));
    expect(AnalyticsManager.retryDelayForTesting(1), const Duration(seconds: 5));
    expect(AnalyticsManager.retryDelayForTesting(2), const Duration(seconds: 30));
    expect(AnalyticsManager.retryDelayForTesting(3), const Duration(seconds: 30));
    expect(AnalyticsManager.retryDelayForTesting(4), const Duration(seconds: 30));
  });

  test('queue is bounded and drops oldest events under pressure', () {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);

    for (var i = 0; i < 205; i++) {
      AnalyticsManager().track('Queued Event $i');
    }

    expect(AnalyticsManager.queuedEventCountForTesting, 200);
    expect(AnalyticsManager.droppedEventCountForTesting, 5);
  });

  test('account creation uses the first-auth credential boundary', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();

    AnalyticsManager().accountCreated(authProvider: 'google');
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events.single.eventName, 'Account Created');
    expect(adapter.events.single.properties, {
      'is_first_auth': true,
      'auth_provider': 'google',
      'acquisition_source': 'mobile_oauth',
      'app_platform': 'unknown',
      'app_version': '2.3.4',
      'app_build': '567',
    });
  });

  test('search events share a content-free result schema', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();

    AnalyticsManager().searchQueryEntered('  two   words  ', 3);
    AnalyticsManager().memorySearched('one', 1);
    AnalyticsManager().conversationDetailSearchQueryEntered(
      conversationId: 'conversation-1',
      query: 'three word query',
      resultsCount: 4,
      activeTab: 'Transcript',
    );
    AnalyticsManager().appsSearched(searchTerm: 'private app name', resultCount: 2);
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events, hasLength(4));
    for (final event in adapter.events) {
      expect(
        event.properties.keys,
        containsAll(['query_length', 'query_word_count', 'results_count', 'search_surface']),
      );
      expect(event.properties, isNot(contains('query')));
      expect(event.properties, isNot(contains('search_query')));
      expect(event.properties, isNot(contains('search_term')));
    }
    expect(adapter.events.first.properties, containsPair('query_word_count', 2));
    expect(adapter.events.last.properties, containsPair('search_surface', 'apps'));
  });

  test('firmware update telemetry emits one terminal outcome', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    final attempt = FirmwareUpdateTelemetry.start(
      device: BtDevice(id: 'transport-id', name: 'Omi', type: DeviceType.omi, rssi: -50, firmwareRevision: '3.1.0'),
      protocol: 'mcumgr',
    );

    attempt.completed(observedVersion: '3.2.0');
    attempt.failed(failureClass: 'late_error');
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events.map((event) => event.eventName), ['Firmware Update Started', 'Firmware Update Completed']);
    expect(adapter.events.last.properties, containsPair('from_version', '3.1.0'));
    expect(adapter.events.last.properties, containsPair('to_version', '3.2.0'));
    expect(adapter.events.last.properties, isNot(contains('transport-id')));
  });

  test('firmware update telemetry normalizes an unavailable firmware revision', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();

    FirmwareUpdateTelemetry.start(
      device: BtDevice(id: 'transport-id', name: 'Omi', type: DeviceType.omi, rssi: -50),
      protocol: 'mcumgr',
    );
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events.single.properties, containsPair('from_version', 'unknown'));
  });

  test('memory telemetry carries the recording device firmware context', () {
    final device = BtDevice(id: 'device-id', name: 'Omi', type: DeviceType.omi, rssi: -50, firmwareRevision: '3.2.1');

    expect(AnalyticsManager.recordingDeviceProperties(device), {
      'recording_hardware_type': 'omi',
      'recording_firmware_revision': '3.2.1',
    });
    expect(AnalyticsManager.recordingDeviceProperties(null), {
      'recording_hardware_type': 'phone',
      'recording_firmware_revision': 'not_applicable',
    });
  });

  test('checkout preserves registered mobile sources and still falls back for unregistered sources', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();

    const sources = ['settings', 'mobile_chat', 'on_device_overflow', 'unregistered'];
    for (final source in sources) {
      AnalyticsManager().checkoutOpened(
        plan: 'plus',
        billingInterval: 'year',
        source: source,
        provider: CheckoutOpenedProvider.stripe,
      );
    }
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events.map((event) => event.eventName), List.filled(sources.length, 'Checkout Opened'));
    expect(adapter.events.map((event) => event.properties['source']), [...sources.take(3), 'unknown']);
  });

  test('successful upgrade records the subscription transition', () async {
    final adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();

    AnalyticsManager().upgradeSucceeded(previousPlan: 'basic', newPlan: 'plus', billingInterval: 'year');
    AnalyticsManager().paywallOpened('Action Item', currentPlan: 'pro');
    AnalyticsManager().upgradePlanSelected(plan: 'yearly', billingInterval: 'yearly', source: 'Usage Page Plan Sheet');
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events.map((event) => event.eventName), [
      'Subscription Plan Changed',
      'Upgrade Succeeded Attributed',
      'Upgrade Succeeded',
      'Paywall Opened',
      'Upgrade Plan Selected',
    ]);
    expect(adapter.events.first.properties, {
      'previous_plan': 'basic',
      'new_plan': 'plus',
      'billing_interval': 'year',
      'change_source': 'mobile_checkout',
      'app_platform': 'unknown',
      'app_version': '2.3.4',
      'app_build': '567',
    });
    expect(adapter.events[1].properties, {
      'plan': 'plus',
      'billing_interval': 'year',
      'app_platform': 'unknown',
      'app_version': '2.3.4',
      'app_build': '567',
    });
    expect(adapter.events[3].properties['source'], 'unknown');
    expect(adapter.events[3].properties['current_plan'], 'unknown');
    expect(adapter.events[4].properties, {
      'plan': 'unknown',
      'billing_interval': 'year',
      'source': 'unknown',
      'app_platform': 'unknown',
      'app_version': '2.3.4',
      'app_build': '567',
    });
  });
}

class _FakeAnalyticsAdapter implements AnalyticsAdapter {
  _FakeAnalyticsAdapter({this.hangInit = false, this.trackFailuresBeforeSuccess = 0});

  final bool hangInit;
  int trackFailuresBeforeSuccess;
  final List<_RecordedEvent> events = [];
  final List<_InteractionContext> interactionContexts = [];
  bool _initialized = false;

  @override
  bool get isInitialized => _initialized;

  @override
  Future<void> init() async {
    if (hangInit) {
      await Completer<void>().future;
    }
    _initialized = true;
  }

  @override
  void identify({required String userId, Map<String, Object>? userProperties}) {}

  @override
  void alias({required String newUserId}) {}

  @override
  void track({required String eventName, Map<String, Object>? properties}) {
    if (trackFailuresBeforeSuccess > 0) {
      trackFailuresBeforeSuccess--;
      throw StateError('analytics unavailable');
    }
    events.add(_RecordedEvent(eventName, properties ?? const {}));
  }

  @override
  void setInteractionContext({String? screenName, required String target}) {
    interactionContexts.add(_InteractionContext(screenName: screenName, target: target));
  }

  @override
  void registerSuperProperties(Map<String, Object> properties) {}

  @override
  void enable() {}

  @override
  void disable() {}

  @override
  void reset() {}
}

class _RecordedEvent {
  const _RecordedEvent(this.eventName, this.properties);

  final String eventName;
  final Map<String, Object> properties;
}

class _InteractionContext {
  const _InteractionContext({required this.screenName, required this.target});

  final String? screenName;
  final String target;

  @override
  bool operator ==(Object other) =>
      other is _InteractionContext && other.screenName == screenName && other.target == target;

  @override
  int get hashCode => Object.hash(screenName, target);
}

class _DelayedAdapter extends _FakeAnalyticsAdapter {
  final gate = Completer<void>();
  @override
  Future<void> init() async {
    await gate.future;
    await super.init();
  }
}

class _DeliveryAdapter extends _FakeAnalyticsAdapter implements AnalyticsDeliveryAdapter {
  int failures = 0;
  final attempts = <Map<String, Object>>[];
  @override
  Future<void> deliver({required String eventName, required Map<String, Object> properties}) async {
    attempts.add(Map.of(properties));
    await Future<void>.value();
    if (failures-- > 0) throw StateError('async SDK failure');
    track(eventName: eventName, properties: properties);
  }
}

class _IdentityTransition {
  _IdentityTransition(this.identity, this.reset);
  final String? identity;
  final bool reset;
  final result = Completer<String>();
}

class _IdentityAdapter extends _FakeAnalyticsAdapter implements AnalyticsIdentityAdapter {
  final transitions = <_IdentityTransition>[];
  final identifies = <String>[];
  final profiles = <Map<String, Object>>[];
  @override
  Future<String> settleIdentity(String? identity, {required bool reset}) {
    final transition = _IdentityTransition(identity, reset);
    transitions.add(transition);
    return transition.result.future;
  }

  @override
  void identify({required String userId, Map<String, Object>? userProperties}) {
    identifies.add(userId);
    if (userProperties != null) profiles.add(userProperties);
  }
}
