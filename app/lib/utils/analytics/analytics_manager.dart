// Analytics fan-out: the typed event registry, adapter plumbing, and the
// PostHog/telemetry gates deciding what leaves the device.
//
// Events go through the typed registry (registry/typed_events.dart) instead of
// free-form properties, flags dual-read the Omi flag store with a PostHog
// fallback, and session replay ships with all text and images masked --
// privacy masking is enforced here, not left to call sites.
export 'registry/typed_events.dart';

import 'dart:async';
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:package_info_plus/package_info_plus.dart';

import 'package:omi/backend/http/api/flags.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/env/env.dart';
import 'package:omi/env/physical_qualification.dart';
import 'package:omi/utils/analytics/adapters/posthog_adapter.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_choice.dart';
import 'package:omi/utils/analytics/device_health_telemetry.dart';
import 'package:omi/utils/analytics/intercom.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/experiments/default_on_flags.dart';
import 'package:omi/services/experiments/locked_uplink_park_gate.dart';
import 'package:omi/services/experiments/reliability_flags.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/auth/sign_in_failure.dart';
import 'package:omi/utils/build_provenance.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/platform/platform_service.dart';
import 'package:omi/utils/speech_profile_enroll_events.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:uuid/uuid.dart';
import 'package:omi/utils/debugging/crashlytics_manager.dart';
import 'package:omi/services/telemetry/client_telemetry.dart';
import 'package:omi/services/telemetry/client_telemetry_flags.dart';
import 'package:omi/services/telemetry/custody_audit_fleet.dart';
import 'package:omi/utils/analytics/background_checkpoint_store.dart';

part 'analytics_flag_reader.dart';

enum ProductErrorKind { flutterFramework, uncaughtDart, startup }

/// Forwards only a real resume. An injected foreground override owns the tests, so a
/// binding event must not flush a queue the test is holding.
class _AnalyticsForegroundObserver with WidgetsBindingObserver {
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (AnalyticsManager._foregroundOverride != null) return;
    if (state == AppLifecycleState.resumed) AnalyticsManager._onAnalyticsForeground();
    // One delivery as the app leaves, while the radio is still up. The microtask runs after every
    // observer of this change, so it includes the events they track.
    if (state == AppLifecycleState.paused) scheduleMicrotask(AnalyticsManager._flushQueuedEvents);
  }
}

class AnalyticsManager {
  static final AnalyticsManager _instance = AnalyticsManager._internal();
  static AnalyticsAdapter? _adapter;
  static bool _initStarted = false;
  static final SharedPreferencesUtil _preferences = SharedPreferencesUtil();
  static final Map<String, DateTime> _pendingTimedEvents = {};
  static const Duration _pendingTimedEventTtl = Duration(hours: 1);
  static const Duration _initTimeout = Duration(seconds: 2);
  static const Duration _settleTimeout = Duration(seconds: 6); // reset + identify + id over the channel
  static int _settleAttempts = 0;
  static const int _maxQueuedEvents = 200;
  static const int _flushBatchSize = 20;
  static const int _maxDeliveryAttempts = 3;
  static const List<Duration> _retryDelays = [Duration(seconds: 1), Duration(seconds: 5), Duration(seconds: 30)];
  static final List<_QueuedAnalyticsEvent> _queuedEvents = [];
  static bool _flushScheduled = false;
  static bool _flushInProgress = false;
  static Timer? _retryTimer;
  static bool? _foregroundOverride;
  static bool _analyticsLifecycleObserved = false;
  static final WidgetsBindingObserver _analyticsLifecycleObserver = _AnalyticsForegroundObserver();

  /// While the app is in the background events wait for the return to the foreground: the phone's radio
  /// tail is about 12s, so deliveries during capture keep it awake. A queue this long is delivered in
  /// full instead, before [_maxQueuedEvents] would drop any.
  @visibleForTesting
  static const int backgroundFlushThreshold = 100;

  static int _droppedEvents = 0;
  static Map<String, Object> _globalEventProperties = {'app_platform': _mobilePlatformName};

  /// Events whose PostHog rows were missing the release build (same `app_build` super-property as Device Connected).
  static const Set<String> _captureWedgeFamilyEvents = {
    'Capture Wedge Detected',
    'Local WAL Stuck',
    'Mobile Held WAL Backlog',
    'Recording Start Failed',
    'Capture Recovery Prompt Shown',
    'Capture Recovery Actioned',
    'Capture Recovery Resolved',
    'Capture Ingress Health',
  };
  static bool _analyticsReady = false;
  static bool _trackingEnabled = true;
  static int _consentRevision = 0;
  static String _clientAppNamespace = 'unknown';
  static String? _settledDistinctId;
  static int _identityEpoch = 0;
  static String? _boundIdentity;
  static bool _identityKnown = false;
  static bool _identityResetNeeded = false;
  static Future<void>? _initialization;
  static int _initFailures = 0;
  static int _handoffFailures = 0;
  static final Map<String, Object> _eventContext = {};

  static void Function(String? identity, bool enabled)? identityChanged;
  static int get identityEpoch => _identityEpoch;
  static final ValueNotifier<int> _identityChanges = ValueNotifier(0);
  static ValueListenable<int> get identityChanges => _identityChanges;
  static bool get identityKnown => _identityKnown;
  static bool get trackingEnabled => _trackingEnabled;
  static final _trackingConsent = ValueNotifier(true)..addListener(CustodyAuditFleet.onConsentChanged);
  static ValueListenable<bool> get trackingConsent => _trackingConsent;
  static final ValueNotifier<String?> _settledIdentity = ValueNotifier(null);

  /// The SDK distinct id once an identity settles; null while one settles or tracking is off.
  static ValueListenable<String?> get settledIdentity => _settledIdentity;
  static String? get currentIdentity => _boundIdentity;
  static String get appBuild => _globalEventProperties['app_build']?.toString() ?? 'unknown';
  static bool get deviceHealthRecordingEnabled => _trackingEnabled && (!_identityKnown || _boundIdentity != null);
  static String get mobilePlatform => _mobilePlatformName;
  static Map<String, Object> get healthSnapshot => {
        'ready': _analyticsReady,
        'queue_depth': _queuedEvents.length,
        'dropped_events': _droppedEvents,
        'initialization_failures': _initFailures,
        'handoff_failures': _handoffFailures,
      };

  void setRunningPatch(int number) => _eventContext['shorebird_patch'] = number;

  void setSessionContext(String sessionId, {bool foreground = true}) {
    _eventContext['app_session_id'] = sessionId;
    try {
      CrashlyticsManager.instance.setUserAttribute('app_session_id', sessionId);
    } catch (_) {}
    setForeground(foreground);
  }

  void setForeground(bool foreground) {
    _eventContext['app_state'] = foreground ? 'foreground' : 'background';
    try {
      CrashlyticsManager.instance.setUserAttribute('app_state', foreground ? 'foreground' : 'background');
    } catch (_) {}
  }

  /// Fence synchronously, before any SDK identify/reset operation is scheduled.
  void bindIdentity(String? identity) {
    if (_identityKnown && _boundIdentity == identity) return;
    final previousOwner = _identityKnown ? _boundIdentity : null;
    final hadSession = _eventContext.containsKey('app_session_id');
    _identityResetNeeded = _identityResetNeeded || !_identityKnown || _boundIdentity != null;
    // Keep a durable epoch across relaunch of the same account (native session markers survive), retire on change.
    final savedIdentity = _preferences.getString('device_health_identity');
    final savedEpoch = _preferences.getInt('device_health_identity_epoch');
    final sameOnRestart = !_identityKnown && identity != null && savedIdentity == identity && savedEpoch > 0;
    _identityEpoch = sameOnRestart ? savedEpoch - 1 : (_identityEpoch > savedEpoch ? _identityEpoch : savedEpoch);
    _identityKnown = true;
    _identityEpoch++;
    _settleAttempts = 0;
    _boundIdentity = identity;
    _identityChanges.value = _identityEpoch;
    ClientTelemetry.instance.onOwnerChanged(previous: previousOwner, next: identity);
    _droppedEvents += _queuedEvents.length;
    _queuedEvents.clear();
    _pendingTimedEvents.clear();
    _eventContext.remove('app_session_id');
    try {
      CrashlyticsManager.instance.setUserAttribute('app_session_id', '');
    } catch (_) {}
    _settledDistinctId = null;
    unawaited(_preferences.saveString('device_health_identity', identity ?? ''));
    unawaited(_preferences.saveInt('device_health_identity_epoch', _identityEpoch));
    unawaited(DeviceHealthTelemetry.syncPolicy(enabled: _trackingEnabled && identity != null, retire: !sameOnRestart));
    _notifyIdentity(null, false);
    unawaited(_settleIdentity());
    if (hadSession && _trackingEnabled) {
      final sessionId = const Uuid().v4();
      setSessionContext(sessionId, foreground: _eventContext['app_state'] != 'background');
    }
  }

  static void _notifyIdentity(String? distinctId, bool enabled) {
    _settledIdentity.value = enabled ? distinctId : null;
    identityChanged?.call(distinctId, enabled);
  }

  static Future<void> _settleIdentity() async {
    if (PhysicalQualification.enabled) return;
    final adapter = _adapter;
    if (adapter == null || !adapter.isInitialized || !_trackingEnabled) return;
    if (adapter is AnalyticsIdentityAdapter && !_identityKnown) return;
    final reset = _identityResetNeeded;
    final epoch = _identityEpoch;
    if (reset) currentScreen.value = null; // the SDK reset drops its saved screen too
    try {
      String? distinctId = _boundIdentity;
      if (adapter is AnalyticsIdentityAdapter) {
        distinctId = await (adapter as AnalyticsIdentityAdapter)
            .settleIdentity(_boundIdentity, reset: reset)
            .timeout(_settleTimeout);
      } else {
        if (reset) adapter.reset();
        if (_boundIdentity != null) adapter.identify(userId: _boundIdentity!);
      }
      if (epoch != _identityEpoch || !identical(adapter, _adapter) || !_trackingEnabled) return;
      _identityResetNeeded = false;
      _settleAttempts = 0;
      _settledDistinctId = distinctId;
      _scheduleFlush();
      _notifyIdentity(distinctId, true);
    } catch (_) {
      if (epoch != _identityEpoch) return;
      _notifyIdentity(null, false);
      // A slow or failed SDK round trip (fresh install, first sign-in) must not strand the session.
      if (_settleAttempts < _retryDelays.length) {
        Timer(_retryDelays[_settleAttempts++], () {
          if (epoch == _identityEpoch && _settledDistinctId == null) unawaited(_settleIdentity());
        });
      }
    }
  }

  void recordProductError(ProductErrorKind kind) => track(
        'Product Error',
        properties: {
          'error_kind': switch (kind) {
            ProductErrorKind.flutterFramework => 'flutter_framework',
            ProductErrorKind.uncaughtDart => 'uncaught_dart',
            ProductErrorKind.startup => 'startup',
          },
          'diagnostic_source': 'crashlytics',
        },
      );

  /// Periodic operational signal; does not recursively emit on queue failures.
  void recordTelemetryHealth() {
    _reportHealth();
    track(
      'Mobile Telemetry Health',
      properties: {...healthSnapshot, 'delivery_semantics': 'sdk_handoff_only', 'queue_persistence': 'memory'},
    );
  }

  static void _reportHealth() {
    try {
      CrashlyticsManager.instance.setUserAttribute('mobile_telemetry_health', jsonEncode(healthSnapshot));
    } catch (_) {}
  }

  /// Inject the analytics adapter at boot. Must be called before [init].
  /// Calling without ever configuring leaves every method as a no-op, which
  /// is the right behavior for environments without an analytics key (e.g.
  /// local dev with no PostHog token).
  static void configure(AnalyticsAdapter adapter) {
    assert(!_initStarted, 'AnalyticsManager.configure() must be called before init().');
    _adapter = adapter;
  }

  static Future<void> init({Duration timeout = _initTimeout}) async {
    if (PhysicalQualification.enabled) return;
    _initStarted = true;
    if (_adapter == null && Env.posthogApiKey != null) {
      _adapter = PostHogAnalyticsAdapter(
        apiKey: Env.posthogApiKey!,
        omiFlags: () async => switch (await const OmiFlagsApi().getClientFlags()) {
          ApiSuccess(:final data) => {
              for (final f in data) f.key: (enabled: f.enabled, variant: f.variant, payloadJson: f.payloadJson),
            },
          // Failed refreshes keep this account's last Omi answers; missing keys use caller defaults.
          ApiFailure() => null,
        },
        exposedFlags: {
          ...ReliabilityFlags.keys.values,
          LockedUplinkParkGate.enabledFlag,
          EndOpenConversation.enabledFlag,
          EndButtonByDevice.enabledFlag,
          InstantLiveText.enabledFlag,
          EarlyTitleIcon.enabledFlag,
          NoLivePlayer.enabledFlag,
          RetentionTuning.flag,
        },
      );
    }
    final adapter = _adapter;
    if (adapter == null || _analyticsReady) return;
    final existing = _initialization;
    if (existing != null) {
      try {
        await existing.timeout(timeout);
      } catch (_) {}
      return;
    }
    // Let a slow setup finish after the caller's deadline without requiring another app launch.
    final operation = () async {
      try {
        final consentRevision = _consentRevision;
        final on = await AnalyticsChoice.load(await SharedPreferences.getInstance());
        if (consentRevision == _consentRevision) {
          _trackingEnabled = on;
          _trackingConsent.value = on;
          if (!on) await DeviceHealthTelemetry.syncPolicy(enabled: false, retire: true);
        }
        // Off never starts the SDK: a started one also sends what it saved before the choice.
        if (!_trackingEnabled) {
          _queuedEvents.clear();
          return;
        }
        await PlatformService.executeIfSupportedAsync(PlatformService.isAnalyticsSupported, adapter.init);
        if (!identical(_adapter, adapter)) return;
        if (!_trackingEnabled) _queuedEvents.clear();
        _registerBuildProvenance(adapter);
        // Optional package metadata must not strand an initialized SDK queue.
        _analyticsReady = true;
        if (!_trackingEnabled) adapter.disable();
        await _loadGlobalEventProperties(timeout: timeout ~/ 2);
        await _loadPersonPropertyCache();
        if (!identical(_adapter, adapter)) return;
        _analyticsReady = true;
        if (!_trackingEnabled) adapter.disable();
        await _settleIdentity();
        _retryTimer?.cancel();
        _retryTimer = null;
        _scheduleFlush();
        _reportHealth();
      } catch (_) {
        if (identical(_adapter, adapter)) {
          _initFailures++;
          _reportHealth();
        }
      }
    }();
    _initialization = operation;
    unawaited(
      operation.whenComplete(() {
        if (identical(_initialization, operation)) _initialization = null;
      }),
    );
    try {
      await operation.timeout(timeout);
    } on TimeoutException {
      _initFailures++;
      _reportHealth();
    }
  }

  static void _registerBuildProvenance(AnalyticsAdapter adapter) {
    try {
      adapter.registerSuperProperties(BuildProvenance.fromEnvironment().asProperties);
    } catch (_) {}
  }

  static Future<void> flushPending({bool force = false}) => _flushQueuedEvents(force: force);

  @visibleForTesting
  static int get queuedEventCountForTesting => _queuedEvents.length;

  @visibleForTesting
  static int get droppedEventCountForTesting => _droppedEvents;

  @visibleForTesting
  static Duration retryDelayForTesting(int attempts) => _retryDelayForAttempt(attempts);

  /// `null` clears the override and follows the binding again. `false` holds delivery until
  /// the next `true`, without dropping the queued events.
  @visibleForTesting
  static void debugSetForeground(bool? foreground) {
    final wasForeground = _analyticsInForeground;
    _foregroundOverride = foreground;
    if (_analyticsInForeground == wasForeground) return;
    if (_analyticsInForeground) _onAnalyticsForeground();
  }

  @visibleForTesting
  static void resetForTesting() {
    _adapter = null;
    currentScreen.value = null;
    _initStarted = false;
    _pendingTimedEvents.clear();
    _lastSentPersonProperty.clear();
    _personPropertyCacheLoaded = false;
    _queuedEvents.clear();
    _flushScheduled = false;
    _flushInProgress = false;
    _retryTimer?.cancel();
    _retryTimer = null;
    _foregroundOverride = null;
    if (_analyticsLifecycleObserved) {
      WidgetsBinding.instance.removeObserver(_analyticsLifecycleObserver);
      _analyticsLifecycleObserved = false;
    }
    _droppedEvents = 0;
    _globalEventProperties = {'app_platform': _mobilePlatformName};
    _analyticsReady = false;
    _trackingEnabled = true;
    _trackingConsent.value = true;
    _clientAppNamespace = 'unknown';
    _settledDistinctId = null;
    _settledIdentity.value = null;
    _identityEpoch++;
    _boundIdentity = null;
    _identityKnown = false;
    _identityResetNeeded = false;
    _initialization = null;
    _initFailures = 0;
    _handoffFailures = 0;
    _eventContext.clear();
    identityChanged = null;
  }

  factory AnalyticsManager() {
    return _instance;
  }

  AnalyticsManager._internal();

  void setUserAttribute(String key, dynamic value) {
    setUserProperty(key, value);
    PlatformService.executeIfSupported(PlatformService.isIntercomSupported, () {
      IntercomManager.instance.updateCustomAttributes({key: value});
    });
  }

  void setUserAttributes() {
    setPeopleValues();
    PlatformService.executeIfSupported(PlatformService.isIntercomSupported, () {
      IntercomManager.instance.setUserAttributes();
    });
  }

  void trackEvent(String eventName, {Map<String, dynamic>? properties}) {
    track(eventName, properties: properties);
  }

  /// The code-defined page name now registered; read by ScreenContextObserver.
  static final ValueNotifier<String?> currentScreen = ValueNotifier(null);

  void setInteractionContext({String? screenName, required String target}) =>
      PlatformService.executeIfSupported(PlatformService.isAnalyticsSupported, () {
        final adapter = _adapter;
        if (adapter == null || !adapter.isInitialized) return;
        if (screenName != null) currentScreen.value = screenName;
        try {
          adapter.setInteractionContext(screenName: screenName, target: target);
        } catch (_) {}
      });

  void setPeopleValues() => _setUserPropertiesBatch(_peopleValues());

  Map<String, dynamic> _peopleValues() => {
        'Notifications Enabled': _preferences.notificationsEnabled,
        'Location Enabled': _preferences.locationEnabled,
        'Apps Enabled Count': _preferences.enabledAppsCount,
        'Apps Integrations Enabled Count': _preferences.enabledAppsIntegrationsCount,
        'Speaker Profile': _preferences.hasSpeakerProfile,
        'Calendar Enabled': _preferences.calendarEnabled,
        'Primary Language': _preferences.userPrimaryLanguage,
        'Authorized Storing Recordings': _preferences.permissionStoreRecordingsEnabled,
        if (PlatformService.isIOS || PlatformService.isAndroid)
          'auto_sync_offline_recordings': _preferences.autoSyncOfflineRecordings,
      };

  void setSubscriptionTier(String tier) => setUserProperty('Subscription Tier', tier);

  setUserProperty(String key, dynamic value) => _setUserPropertiesBatch({key: value});

  void _setUserPropertiesBatch(Map<String, dynamic> properties) =>
      PlatformService.executeIfSupported(PlatformService.isAnalyticsSupported, () {
        final adapter = _adapter;
        // Only cache properties once the SDK can accept identify calls.
        if (adapter == null || !adapter.isInitialized) return;
        final uid = _preferences.uid;
        if (!_trackingEnabled || !_identityKnown || uid.isEmpty || uid != _boundIdentity) return;
        var normalized = <String, Object>{
          for (final e in properties.entries)
            if (_coerceProperty(e.value) case final value?) e.key: value,
        };
        final fresh = <String, Object>{};
        final pending = <String, String>{};
        if (adapter is PostHogAnalyticsAdapter) normalized = PostHogAnalyticsAdapter.personProperties(normalized);
        normalized.forEach((k, v) {
          final cacheKey = '$uid:$k';
          final serialized = _serializePersonPropertyValue(v);
          if (_lastSentPersonProperty[cacheKey] == serialized) return;
          fresh[k] = v;
          pending[cacheKey] = serialized;
        });
        if (fresh.isEmpty) return;
        // Keep this batch’s explicit email alongside a fresh $email even if the cache filtered it out.
        if (adapter is PostHogAnalyticsAdapter && fresh.containsKey(r'$email') && normalized['email'] != null) {
          fresh['email'] = normalized['email']!;
        }
        try {
          adapter.identify(userId: uid, userProperties: fresh);
          _lastSentPersonProperty.addAll(pending);
          pending.forEach(_persistPersonPropertyCacheEntry);
        } catch (_) {}
      });

  static const String _personPropertyCachePrefix = '_ph_lastset_';
  static final Map<String, String> _lastSentPersonProperty = {};
  static bool _personPropertyCacheLoaded = false;

  static Future<void> _loadPersonPropertyCache() async {
    if (_personPropertyCacheLoaded) return;
    try {
      final prefs = await SharedPreferences.getInstance();
      for (final key in prefs.getKeys()) {
        if (!key.startsWith(_personPropertyCachePrefix)) continue;
        final v = prefs.getString(key);
        if (v == null) continue;
        _lastSentPersonProperty[key.substring(_personPropertyCachePrefix.length)] = v;
      }
    } catch (_) {}
    _personPropertyCacheLoaded = true;
  }

  static Future<void> _persistPersonPropertyCacheEntry(String cacheKey, String value) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString('$_personPropertyCachePrefix$cacheKey', value);
    } catch (_) {}
  }

  // Tagged so the bool `true` doesn't collide with the string `"true"`.
  static String _serializePersonPropertyValue(Object value) {
    if (value is bool) return 'b:$value';
    if (value is num) return 'n:$value';
    if (value is String) return 's:$value';
    return 'x:${value.runtimeType}:$value';
  }

  static Future<void> _clearPersonPropertyCache() async {
    _lastSentPersonProperty.clear();
    _personPropertyCacheLoaded = false;
    try {
      final prefs = await SharedPreferences.getInstance();
      final keys = prefs.getKeys().where((k) => k.startsWith(_personPropertyCachePrefix)).toList();
      for (final k in keys) {
        await prefs.remove(k);
      }
    } catch (_) {}
  }

  static Future<void> _persistTrackingPreference(bool enabled) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setBool(AnalyticsChoice.key, enabled);
      if (!enabled) await PreferencesBackgroundCheckpointStore().clear();
    } catch (_) {}
  }

  void optInTracking() {
    _consentRevision++;
    if (!_trackingEnabled) _identityEpoch++;
    unawaited(_preferences.saveInt('device_health_identity_epoch', _identityEpoch));
    _trackingEnabled = true;
    unawaited(DeviceHealthTelemetry.syncPolicy(enabled: !_identityKnown || _boundIdentity != null, retire: false));
    _trackingConsent.value = true;
    final saved = _persistTrackingPreference(true);
    _notifyIdentity(null, false);
    PlatformService.executeIfSupported(PlatformService.isAnalyticsSupported, () {
      final adapter = _adapter;
      if (adapter == null) return;
      void enable() {
        try {
          adapter.enable();
        } catch (_) {}
        identify();
        unawaited(_settleIdentity());
      }

      if (adapter.isInitialized) return enable();
      // Off kept the SDK from starting.
      unawaited(saved.then((_) => init()).then((_) {
        if (_trackingEnabled && adapter.isInitialized) enable();
      }));
    });
  }

  Future<void> optOutTracking() async {
    _consentRevision++;
    _trackingEnabled = false;
    final revokeTiming = _preferences.saveInt('chunk_diagnostics_revoked_at', DateTime.now().millisecondsSinceEpoch);
    _trackingConsent.value = false;
    final persistConsent = _persistTrackingPreference(false);
    _identityEpoch++;
    unawaited(_preferences.saveInt('device_health_identity_epoch', _identityEpoch));
    unawaited(DeviceHealthTelemetry.syncPolicy(enabled: false, retire: true));
    _queuedEvents.clear();
    _pendingTimedEvents.clear();
    _settledDistinctId = null;
    _notifyIdentity(null, false);
    PlatformService.executeIfSupported(PlatformService.isAnalyticsSupported, () {
      final adapter = _adapter;
      if (adapter == null) return;
      try {
        adapter.disable();
        adapter.reset();
        currentScreen.value = null;
      } catch (_) {}
      unawaited(_clearPersonPropertyCache());
    });
    await Future.wait([revokeTiming, persistConsent]);
  }

  void identify({String? authMethod, DateTime? userCreatedAt, String userRole = 'member'}) {
    final identity = _preferences.uid;
    if (!_trackingEnabled || identity.isEmpty) return;
    if (_identityKnown && identity != _boundIdentity) return;
    if (!_identityKnown) bindIdentity(identity);
    PlatformService.executeIfSupported(PlatformService.isAnalyticsSupported, () {
      final adapter = _adapter;
      if (adapter == null) return;
      final uid = _preferences.uid;
      if (uid.isEmpty) return;
      try {
        adapter.identify(userId: uid);
      } catch (_) {
        return;
      }
      _setUserPropertiesBatch({
        ..._peopleValues(),
        ..._nameAndEmail(),
        if (authMethod != null) 'auth_method': authMethod,
        if (userCreatedAt != null) 'user_created_at': userCreatedAt.toUtc().toIso8601String(),
        'user_role': userRole,
      });
    });
  }

  void accountCreated({required String authProvider, String acquisitionSource = 'mobile_oauth'}) {
    track(
      'Account Created',
      properties: {'is_first_auth': true, 'auth_provider': authProvider, 'acquisition_source': acquisitionSource},
    );
  }

  void migrateUser(String newUid) {
    // Account transitions use the same fence; aliasing unrelated accounts is not a supported policy.
    bindIdentity(newUid);
    unawaited(_clearPersonPropertyCache());
  }

  void setNameAndEmail() => _setUserPropertiesBatch(_nameAndEmail());

  Map<String, dynamic> _nameAndEmail() => {'\$name': _preferences.fullName, '\$email': _preferences.email};

  /// Off-path refresh updates the account's Omi flag snapshot.
  /// Set [requireSuccessfulReload] when a cached answer cannot authorize the operation.
  Future<bool> refreshBooleanFeatureFlag(String key, {bool requireSuccessfulReload = false}) async =>
      await _readFlag((a) async {
        final reloaded = await _reloadFlags(a);
        if (requireSuccessfulReload && !reloaded) return false;
        return a is AnalyticsBooleanFlagAdapter &&
            (a as AnalyticsBooleanFlagAdapter).isBooleanFeatureEnabledCached(key);
      }, timeout: const Duration(seconds: 6)) ??
      false;

  /// Returns null while an authenticated flag answer is unavailable.
  Future<bool?> resolvedBooleanFeatureFlag(String key, {required bool refresh}) => _readFlag<bool?>((adapter) async {
        if (adapter is! AnalyticsBooleanFlagAdapter) return null;
        final boolean = adapter as AnalyticsBooleanFlagAdapter;
        if (refresh && await _reloadFlags(adapter)) return boolean.isBooleanFeatureEnabledCached(key);
        if (adapter is AnalyticsResolvedFlagAdapter &&
            await (adapter as AnalyticsResolvedFlagAdapter).resolvedFeatureEnabled(key) != null) {
          return boolean.isBooleanFeatureEnabledCached(key);
        }
        return null;
      }, timeout: const Duration(seconds: 6));

  bool? resolvedCachedBoolean(String key) {
    final adapter = _adapter;
    if (!_trackingEnabled || _settledDistinctId == null || adapter is! PostHogAnalyticsAdapter) return null;
    return adapter.cachedBoolean(key);
  }

  bool isBooleanFeatureEnabledCached(String key) {
    final adapter = _adapter;
    return _trackingEnabled &&
        _settledDistinctId != null &&
        adapter is AnalyticsBooleanFlagAdapter &&
        (adapter as AnalyticsBooleanFlagAdapter).isBooleanFeatureEnabledCached(key);
  }

  Future<bool> isBooleanFeatureEnabled(String key) async =>
      await _readFlag((a) => a is AnalyticsBooleanFlagAdapter
          ? (a as AnalyticsBooleanFlagAdapter).isBooleanFeatureEnabled(key)
          : Future.value(false)) ??
      false;

  Future<bool> isFeatureEnabled(String key, {bool fallback = false}) async =>
      await _readFlag<bool?>((a) => fallback
          ? (a is AnalyticsResolvedFlagAdapter
              ? (a as AnalyticsResolvedFlagAdapter).resolvedFeatureEnabled(key)
              : Future<bool?>.value(null))
          : a.isFeatureEnabled(key)) ??
      fallback;
  Future<Object?> getFeatureFlagPayload(String key) => _readFlag<Object?>((a) => a.getFeatureFlagPayload(key));
  Future<String?> getFeatureFlagVariant(String key) => _readFlag<String?>((a) => a.getFeatureFlagVariant(key));

  /// Re-fetches flags for the settled identity (a read right after sign-in would otherwise see the anonymous id's).
  Future<bool> reloadFeatureFlags() async => await _readFlag<bool>(_reloadFlags) ?? false;
  String? get settledDistinctId => _settledDistinctId; // null until an identity settles
  final Set<String> _recordedFlagExposures = {};

  /// PostHog Experiments exposure (`$feature_flag_called`), once per identity/flag/arm; also sets `$feature/<key>`.
  bool recordFeatureFlagExposure(String key, String variant, {DateTime? occurredAt}) {
    final identity = _settledDistinctId;
    if (identity == null || !_trackingEnabled) return false;
    if (!_recordedFlagExposures.add('$identity:$key:$variant')) return false;
    _adapter?.registerSuperProperties({'\$feature/$key': variant});
    _track(r'$feature_flag_called', {r'$feature_flag': key, r'$feature_flag_response': variant}, occurredAt);
    return true;
  }

  static bool get deviceSignalTrackingEnabled =>
      ClientTelemetryFlags.migrationEnabled &&
      PlatformService.isAnalyticsSupported &&
      _trackingEnabled &&
      (_consentRevision != 0 || _preferences.getBool('product_analytics_enabled', defaultValue: true));

  static void mirrorDeviceSignal(String eventName, Map<String, dynamic>? properties) {
    if (!deviceSignalTrackingEnabled) return;
    ClientTelemetry.instance.observeDeviceSignal(eventName, properties);
  }

  void track(String eventName, {Map<String, dynamic>? properties}) => _track(eventName, properties);
  void _track(String eventName, Map<String, dynamic>? properties, [DateTime? occurredAt]) =>
      PlatformService.executeIfSupported(PlatformService.isAnalyticsSupported, () {
        final adapter = _adapter;
        if (!_trackingEnabled) return;
        mirrorDeviceSignal(eventName, properties);
        if (adapter == null) return;
        final props = <String, Object>{};
        final ownedKeys = properties?.keys.toSet() ?? <String>{};
        if (properties != null) {
          properties.forEach((k, v) {
            final coerced = _coerceProperty(v);
            if (coerced != null) props[k] = coerced;
          });
        }
        _evictStaleTimedEvents();
        final start = _pendingTimedEvents.remove(eventName);
        if (start != null) {
          props['\$duration'] = DateTime.now().difference(start).inMilliseconds / 1000.0;
        }
        for (final entry in _eventContext.entries) {
          if (!ownedKeys.contains(entry.key)) props.putIfAbsent(entry.key, () => entry.value);
        }
        // Only positive integer schema versions are valid. Invalid versions
        // use the default delivery envelope rather than entering the wire.
        final schemaVersion = props['schema_version'];
        if (schemaVersion != null && (schemaVersion is! int || schemaVersion < 1)) {
          props.remove('schema_version');
        }
        if (eventName == 'Product Journey Outcome' || eventName == 'Product Value') {
          props['experiment_context_verified'] = true;
        }
        _enqueueEvent(
          _QueuedAnalyticsEvent(
            eventName: eventName,
            properties: props,
            ownedKeys: ownedKeys,
            eventId: const Uuid().v4(),
            occurredAt: (occurredAt ?? DateTime.now()).toUtc(),
            identityEpoch: _identityEpoch,
          ),
        );
      });

  static void _enqueueEvent(_QueuedAnalyticsEvent event) {
    while (_queuedEvents.length >= _maxQueuedEvents) {
      _queuedEvents.removeAt(0);
      _droppedEvents++;
      _reportHealth();
    }
    _queuedEvents.add(event);
    _scheduleFlush();
  }

  static bool get _analyticsInForeground {
    final override = _foregroundOverride;
    if (override != null) return override;
    final state = _bindingLifecycle();
    return state == null || state == AppLifecycleState.resumed;
  }

  static AppLifecycleState? _bindingLifecycle() {
    try {
      return WidgetsBinding.instance.lifecycleState;
    } on Object {
      // No binding yet (early startup, a bare unit test): deliver, matching a visible app.
      return null;
    }
  }

  static void _ensureAnalyticsLifecycle() {
    if (_analyticsLifecycleObserved) return;
    try {
      WidgetsBinding.instance.addObserver(_analyticsLifecycleObserver);
      _analyticsLifecycleObserved = true;
    } on Object {
      // Delivery still follows [_analyticsInForeground] when there is no binding.
    }
  }

  static void _onAnalyticsForeground() {
    if (_queuedEvents.isNotEmpty) _scheduleFlush();
  }

  static void _scheduleFlush() {
    _ensureAnalyticsLifecycle();
    if (!_analyticsInForeground && _queuedEvents.length < backgroundFlushThreshold) return;
    if (_flushScheduled || _flushInProgress || (_retryTimer?.isActive ?? false)) return;
    _flushScheduled = true;
    unawaited(
      Future<void>.microtask(() async {
        _flushScheduled = false;
        await _flushQueuedEvents();
      }),
    );
  }

  static Future<void> _flushQueuedEvents({bool force = false}) async {
    if (_flushInProgress) return;
    if (force) {
      _retryTimer?.cancel();
      _retryTimer = null;
    } else if (_retryTimer?.isActive ?? false) {
      return;
    }
    var retryLater = false;
    var flushAgain = false;
    var retryDelay = _retryDelays.last;
    _flushInProgress = true;
    try {
      final adapter = _adapter;
      if (adapter == null || !adapter.isInitialized || !_analyticsReady) {
        retryLater = _queuedEvents.isNotEmpty;
        retryDelay = _retryDelays.last;
        if (adapter != null && _initialization == null && _initFailures < _maxDeliveryAttempts) {
          unawaited(init());
        }
        return;
      }

      if (adapter is AnalyticsIdentityAdapter && (!_identityKnown || _settledDistinctId == null)) {
        retryLater = _queuedEvents.isNotEmpty;
        return;
      }
      var delivered = 0;
      final batchSize = _analyticsInForeground ? _flushBatchSize : backgroundFlushThreshold;
      while (_queuedEvents.isNotEmpty && delivered < batchSize) {
        final event = _queuedEvents.removeAt(0);
        try {
          if (!_trackingEnabled || event.identityEpoch != _identityEpoch) continue;
          final properties = <String, Object>{
            for (final entry in _globalEventProperties.entries)
              if (!event.ownedKeys.contains(entry.key)) entry.key: entry.value,
            ...event.properties,
          };
          // Device lifecycle events already carry this value as `app_build`.
          // Capture-wedge events were emitted without it, so fleet queries on
          // `build` could not attribute a wedge to a release.
          final build = _globalEventProperties['app_build'];
          if (build != null &&
              _captureWedgeFamilyEvents.contains(event.eventName) &&
              !event.ownedKeys.contains('build')) {
            properties.putIfAbsent('build', () => build);
          }
          if (adapter is AnalyticsDeliveryAdapter) {
            await (adapter as AnalyticsDeliveryAdapter).deliver(
              eventName: event.eventName,
              properties: {
                ...properties,
                'event_id': event.eventId,
                r'$insert_id': event.eventId,
                'occurred_at': event.occurredAt.toIso8601String(),
                'schema_version': properties['schema_version'] ?? 1,
                'client_app_namespace': _clientAppNamespace,
                'client_app_profile': Env.profile.name,
              },
            ).timeout(_initTimeout);
          } else {
            adapter.track(eventName: event.eventName, properties: properties);
          }
          delivered++;
        } catch (_) {
          _handoffFailures++;
          _reportHealth();
          if (!_trackingEnabled || event.identityEpoch != _identityEpoch) continue;
          final retriedEvent = event.nextAttempt();
          _requeueOrDrop(retriedEvent);
          retryLater = _queuedEvents.isNotEmpty;
          retryDelay = _retryDelayForAttempt(event.attempts);
          return;
        }
      }
      flushAgain = _queuedEvents.isNotEmpty;
    } finally {
      _flushInProgress = false;
      if (retryLater) {
        _scheduleRetry(retryDelay);
      } else if (flushAgain) {
        _scheduleFlush();
      }
    }
  }

  static void _requeueOrDrop(_QueuedAnalyticsEvent event) {
    if (event.attempts >= _maxDeliveryAttempts) {
      _droppedEvents++;
      _reportHealth();
      return;
    }
    _queuedEvents.insert(0, event);
  }

  static Duration _retryDelayForAttempt(int attempts) {
    final delayIndex = attempts <= 0 ? 0 : attempts;
    if (delayIndex >= _retryDelays.length) return _retryDelays.last;
    return _retryDelays[delayIndex];
  }

  static void _scheduleRetry(Duration delay) {
    if (_retryTimer?.isActive ?? false) return;
    _retryTimer = Timer(delay, _scheduleFlush);
  }

  void startTimingEvent(String eventName) =>
      PlatformService.executeIfSupported(PlatformService.isAnalyticsSupported, () {
        if (_adapter == null) return;
        _evictStaleTimedEvents();
        _pendingTimedEvents[eventName] = DateTime.now();
      });

  // Drop pending starts that exceeded the TTL — guards against unbounded growth
  // when a startTimingEvent has no matching track() (navigation away, crash, short-circuit).
  static void _evictStaleTimedEvents() {
    if (_pendingTimedEvents.isEmpty) return;
    final cutoff = DateTime.now().subtract(_pendingTimedEventTtl);
    _pendingTimedEvents.removeWhere((_, started) => started.isBefore(cutoff));
  }

  void onboardingCompleted() => const TypedEvents().emit(const OnboardingCompleted());

  void onboardingWelcomeShown() => const TypedEvents().emit(const OnboardingWelcomeShown());

  void onboardingGetStartedTapped() => const TypedEvents().emit(const OnboardingGetStartedTapped());

  void signInStarted(String provider) {
    final value = signInProvider(provider);
    if (value == null) return;
    const TypedEvents().emit(SignInStarted(provider: value));
  }

  void signInFailed(String provider, {Object? error, bool cancelled = false}) =>
      signInFailureEvents(provider, error: error, cancelled: cancelled).forEach(const TypedEvents().emit);

  /// Whether the web fallback after Apple's error 1000 was used and how it ended.
  void appleWebFallback(SignInFailureDetailErrorCode step) =>
      const TypedEvents().emit(SignInFailureDetail(provider: SignInFailureDetailProvider.apple, errorCode: step));

  void onboardingPermissionResult({
    required OnboardingPermissionResultPermission permission,
    required bool granted,
    required bool permanentlyDenied,
    required bool servicesDisabled,
  }) =>
      const TypedEvents().emit(OnboardingPermissionResult(
        permission: permission,
        granted: granted,
        permanentlyDenied: permanentlyDenied,
        servicesDisabled: servicesDisabled,
      ));

  void devicePairingBlocked({
    required DevicePairingBlockedReason reason,
    required int androidSdk,
    required int iosVersion,
  }) =>
      const TypedEvents().emit(DevicePairingBlocked(
        reason: reason,
        androidSdk: androidSdk < 0 ? 0 : androidSdk,
        iosVersion: iosVersion < 0 ? 0 : iosVersion,
      ));

  void deviceScanEmpty({required int afterSeconds}) =>
      const TypedEvents().emit(DeviceScanEmpty(afterSeconds: afterSeconds < 0 ? 0 : afterSeconds));

  void deviceConnectFailed(DeviceConnectFailedErrorClass errorClass) =>
      const TypedEvents().emit(DeviceConnectFailed(errorClass: errorClass));

  void recordingProducedNoConversation({
    required RecordingSurface source,
    required int durationSeconds,
    required bool transcriptObserved,
    required EmptyRecordingReason reason,
  }) =>
      const TypedEvents().emit(RecordingProducedNoConversation(
        source: switch (source) {
          RecordingSurface.phone => RecordingProducedNoConversationSource.phone,
          RecordingSurface.omi => RecordingProducedNoConversationSource.omi,
          RecordingSurface.watch => RecordingProducedNoConversationSource.watch,
        },
        durationSeconds: durationSeconds < 0 ? 0 : durationSeconds,
        transcriptObserved: transcriptObserved,
        reason: switch (reason) {
          EmptyRecordingReason.emptyDeleted => RecordingProducedNoConversationReason.emptyDeleted,
          EmptyRecordingReason.discarded => RecordingProducedNoConversationReason.discarded,
          EmptyRecordingReason.nullResult => RecordingProducedNoConversationReason.nullResult,
        },
      ));

  void onboardingStepCompleted(String step) => track('Onboarding Step $step Completed');

  void onboardingUserAcquisitionSource(String source) =>
      track('User Acquisition Source', properties: {'source': source});

  // Interactive device onboarding
  void deviceOnboardingStarted({String source = 'auto'}) =>
      track('Device Onboarding Started', properties: {'source': source});

  void deviceOnboardingStepCompleted(String step) =>
      track('Device Onboarding Step Completed', properties: {'step': step});

  void deviceOnboardingCompleted() => const TypedEvents().emit(const DeviceOnboardingCompleted());

  void deviceOnboardingAbandoned(int step) => const TypedEvents().emit(DeviceOnboardingAbandoned(step: step));

  void deviceOnboardingDoubleTapConfigured(int action) =>
      const TypedEvents().emit(DeviceOnboardingDoubleTapConfigured(action: action));

  void settingsSaved({bool hasWebhookConversationCreated = false, bool hasWebhookTranscriptReceived = false}) =>
      const TypedEvents().emit(
        DeveloperSettingsSaved(
          hasWebhookMemoryCreated: hasWebhookConversationCreated,
          hasWebhookTranscriptReceived: hasWebhookTranscriptReceived,
        ),
      );

  void pageOpened(String name) {
    setInteractionContext(screenName: name, target: 'screen');
    track('$name Opened');
  }

  void appEnabled(String appId) {
    track('App Enabled', properties: {'app_id': appId});
    setUserProperty('Apps Enabled Count', _preferences.enabledAppsCount);
  }

  void appPurchaseStarted(String appId) => track('App Purchase Started', properties: {'app_id': appId});

  void appPurchaseCompleted(String appId) => track('App Purchase Completed', properties: {'app_id': appId});

  void privateAppSubmitted(Map<String, dynamic> properties) => track('Private App Submitted', properties: properties);

  void publicAppSubmitted(Map<String, dynamic> properties) => track('Public App Submitted', properties: properties);

  void appDisabled(String appId) {
    track('App Disabled', properties: {'app_id': appId});
    setUserProperty('Apps Enabled Count', _preferences.enabledAppsCount);
  }

  void appRated(String appId, double rating) {
    track('App Rated', properties: {'app_id': appId, 'rating': rating});
  }

  void phoneMicRecordingStarted() => const TypedEvents().emit(const PhoneMicRecordingStarted());

  void phoneMicRecordingStopped() => const TypedEvents().emit(const PhoneMicRecordingStopped());

  void recordingUploadStarted({
    required String attemptId,
    required int fileCount,
    required int totalBytes,
    required bool claimsLiveCapture,
    String? recordingId,
    bool heldForUser = false,
  }) =>
      track(
        'Recording Upload Started',
        properties: {
          'upload_attempt_id': attemptId,
          if (recordingId != null) 'recording_id': recordingId,
          'file_count': fileCount,
          'total_bytes': totalBytes,
          'claims_live_capture': claimsLiveCapture,
          'held_for_user': heldForUser,
          'upload_source': 'offline_audio_queue',
        },
      );

  void recordingUploadCompleted({
    required String attemptId,
    required int fileCount,
    required int totalBytes,
    required bool claimsLiveCapture,
    required double durationSeconds,
    required String result,
    String? recordingId,
    bool heldForUser = false,
  }) =>
      track(
        'Recording Upload Completed',
        properties: {
          'upload_attempt_id': attemptId,
          if (recordingId != null) 'recording_id': recordingId,
          'file_count': fileCount,
          'total_bytes': totalBytes,
          'claims_live_capture': claimsLiveCapture,
          'held_for_user': heldForUser,
          'upload_source': 'offline_audio_queue',
          'duration_seconds': durationSeconds,
          'result': result,
        },
      );

  // Transcribe Later (batch / offline capture)
  void transcribeLaterToggled({required bool enabled}) =>
      const TypedEvents().emit(TranscribeLaterToggled(enabled: enabled));

  void transcribeLaterRecordingCaptured({int? durationSeconds}) =>
      track('Transcribe Later Recording Captured', properties: {'duration_seconds': durationSeconds});

  void transcribeLaterRecordingProcessed() => const TypedEvents().emit(const TranscribeLaterRecordingProcessed());

  // Phone Calls (VoIP)
  void phoneCallPageOpened() => const TypedEvents().emit(const PhoneCallPageOpened());

  void phoneCallVerificationStarted() => const TypedEvents().emit(const PhoneCallVerificationStarted());

  void phoneCallVerificationCompleted() => const TypedEvents().emit(const PhoneCallVerificationCompleted());

  void phoneCallStarted({String? contactName}) =>
      const TypedEvents().emit(PhoneCallStarted(hasContactName: contactName != null));

  void phoneCallConnected() => const TypedEvents().emit(const PhoneCallConnected());

  void phoneCallEnded({required int durationSeconds}) =>
      const TypedEvents().emit(PhoneCallEnded(durationSeconds: durationSeconds));

  /// End-of-call (or stall) snapshot of the live-transcript session.
  /// Aggregate counts and closed status strings only — no raw audio samples,
  /// contact/phone numbers, transcripts, or ids are tracked.
  void phoneCallTranscriptSession({
    required bool wsAccepted,
    required int audioFramesSent,
    required int audioBytesSent,
    required int audioChannel1Frames,
    required int audioChannel2Frames,
    required int eventChannelErrors,
    required int eventChannelCoerced,
    required String transcriptionStatusFinal,
    required int durationSeconds,
    String? reason,
  }) =>
      track(
        'Phone Call Transcript Session',
        properties: {
          'ws_accepted': wsAccepted,
          'audio_frames_sent': audioFramesSent,
          'audio_bytes_sent': audioBytesSent,
          'audio_channel_1_frames': audioChannel1Frames,
          'audio_channel_2_frames': audioChannel2Frames,
          'event_channel_errors': eventChannelErrors,
          'event_channel_coerced': eventChannelCoerced,
          'transcription_status_final': transcriptionStatusFinal,
          'duration_seconds': durationSeconds,
          if (reason != null) 'reason': reason,
        },
      );

  void phoneCallFailed({String? error}) =>
      track('Phone Call Failed', properties: {'failure_class': 'call_start_failed'});

  // Phone Calls Dialpad
  void phoneCallDialpadOpened() => const TypedEvents().emit(const PhoneCallDialpadOpened());

  void phoneCallDialpadDigitPressed(String digit) => track('Phone Call Dialpad Digit Pressed');

  // Phone Calls Upsell
  void phoneCallUpsellShown({required String source}) =>
      track('Phone Call Upsell Shown', properties: {'source': source});

  void phoneCallUpsellUpgradeTapped() => const TypedEvents().emit(const PhoneCallUpsellUpgradeTapped());

  void phoneCallUpsellDismissed() => const TypedEvents().emit(const PhoneCallUpsellDismissed());

  void appResultExpanded(ServerConversation conversation, String appId) {
    track('App Result Expanded', properties: getConversationEventProperties(conversation)..['app_id'] = appId);
  }

  void languageChanged(String language) {
    track('App Language Changed', properties: {'language': language});
    setUserProperty('App Primary Language', language);
  }

  void recordingLanguageChanged(String language) {
    track('Recording Language Changed', properties: {'language': language});
    setUserProperty('Recordings Language', language);
  }

  void calendarEnabled() {
    const TypedEvents().emit(const CalendarEnabled());
    setUserProperty('Calendar Enabled', true);
  }

  void calendarDisabled() {
    const TypedEvents().emit(const CalendarDisabled());
    setUserProperty('Calendar Enabled', false);
  }

  void calendarModePressed(String mode) => track('Calendar Mode $mode Pressed');

  void calendarSelected() => const TypedEvents().emit(const CalendarSelected());

  void bottomNavigationTabClicked(String tab) {
    setInteractionContext(screenName: tab, target: 'bottom_navigation');
    track('Bottom Navigation Tab Clicked', properties: {'tab': tab});
  }

  void deviceConnected(BtDevice device) {
    final vendor = device.type.analyticsVendor;
    final hardwareFamily = DeviceUtils.analyticsHardwareFamily(device);
    track(
      'Device Connected',
      properties: {..._deviceConnectionEventProperties(device), if (device.rssi < 0) 'rssi': device.rssi},
    );
    setUserProperty('device_vendor', vendor);
    setUserProperty('hardware_family', hardwareFamily);
  }

  void devicePaired(String firstPairedAt) {
    final device = _preferences.btDevice;
    final hardwareFamily = DeviceUtils.analyticsHardwareFamily(device);
    track('Device Paired', properties: _deviceConnectionEventProperties(device));
    _setUserPropertiesBatch({
      'has_paired_device': true,
      'first_paired_at': firstPairedAt,
      'device_vendor': device.type.analyticsVendor,
      'hardware_family': hardwareFamily,
    });
  }

  /// Enriched replacement for the deprecated property-less `Device Disconnected`
  /// emission. [reason], [reasonCode] and [appState] come from the disconnect
  /// event native persists before notifying Dart; nulls map to `unknown`/-1.
  void deviceDisconnected({String? reason, int? reasonCode, String? appState}) {
    const TypedEvents().emit(
      DeviceDisconnectedDetailed(
        reason: disconnectReasonFromNative(reason),
        reasonCode: reasonCode ?? -1,
        appState: disconnectAppStateFromNative(appState),
      ),
    );
  }

  /// Maps native reasons to the registry, grouping `gatt_error_<code>` as `gatt_error` with a separate `reason_code`.
  @visibleForTesting
  static DeviceDisconnectedDetailedReason disconnectReasonFromNative(String? reason) {
    switch (reason) {
      case 'clean_disconnect':
        return DeviceDisconnectedDetailedReason.cleanDisconnect;
      case 'connection_timeout':
        return DeviceDisconnectedDetailedReason.connectionTimeout;
      case 'discovery_timeout':
        return DeviceDisconnectedDetailedReason.discoveryTimeout;
      case 'remote_device_terminated':
        return DeviceDisconnectedDetailedReason.remoteDeviceTerminated;
      case 'connection_failed_instant_passed':
        return DeviceDisconnectedDetailedReason.connectionFailedInstantPassed;
      case 'paired_to_another_phone':
        return DeviceDisconnectedDetailedReason.pairedToAnotherPhone;
      case 'link_key_mismatch':
        return DeviceDisconnectedDetailedReason.linkKeyMismatch;
      case 'pairing_lost':
        return DeviceDisconnectedDetailedReason.pairingLost;
      case 'app_closed':
        return DeviceDisconnectedDetailedReason.appClosed;
      case 'manual':
        return DeviceDisconnectedDetailedReason.manual;
      default:
        if (reason != null && reason.startsWith('gatt_error_')) {
          return DeviceDisconnectedDetailedReason.gattError;
        }
        return DeviceDisconnectedDetailedReason.unknown;
    }
  }

  @visibleForTesting
  static DeviceDisconnectedDetailedAppState disconnectAppStateFromNative(String? appState) {
    switch (appState) {
      case 'foreground':
        return DeviceDisconnectedDetailedAppState.foreground;
      case 'background':
        return DeviceDisconnectedDetailedAppState.background;
      case 'inactive':
        return DeviceDisconnectedDetailedAppState.inactive;
      default:
        return DeviceDisconnectedDetailedAppState.unknown;
    }
  }

  /// Device Diagnostics bundle accepted by the support backend. Never carries
  /// bundle content or device identifiers — only sizes and counts.
  void diagnosticsSent({required int bundleBytes, required int disconnectCount, required int schemaVersion}) {
    const TypedEvents().emit(
      DiagnosticsSent(bundleBytes: bundleBytes, disconnectCount: disconnectCount, schemaVersion: schemaVersion),
    );
  }

  /// Device Diagnostics bundle that never reached the support backend. Bundle
  /// metrics are 0 when the failure precedes the build; [statusCode] is the HTTP
  /// status when the failure is the upload, else 0.
  void diagnosticsSendFailed({
    required DiagnosticsSendFailedFailureStage failureStage,
    int bundleBytes = 0,
    int disconnectCount = 0,
    int schemaVersion = 0,
    int statusCode = 0,
  }) {
    const TypedEvents().emit(
      DiagnosticsSendFailed(
        bundleBytes: bundleBytes,
        disconnectCount: disconnectCount,
        schemaVersion: schemaVersion,
        failureStage: failureStage,
        statusCode: statusCode,
      ),
    );
  }

  void deviceSessionEnded({required BtDevice device, required Duration duration, String? reason, int? hciReasonCode}) {
    // The migrated device_session family has no firmware/model dimensions.
    // Retain this event until it can preserve fleet adoption measurements.
    final properties = <String, Object>{
      'duration_seconds': duration.inMilliseconds / Duration.millisecondsPerSecond,
      'reason': _knownDeviceValue(reason ?? ''),
      'device_vendor': device.type.analyticsVendor,
      'hardware_family': DeviceUtils.analyticsHardwareFamily(device),
      'model': _knownDeviceValue(device.modelNumber),
      'firmware_revision': _knownDeviceValue(device.firmwareRevision),
    };
    if (hciReasonCode != null && hciReasonCode >= 0) {
      properties['hci_reason_code'] = hciReasonCode;
    }
    track('Device Session Ended', properties: properties);
  }

  static String _knownDeviceValue(String value) => value.isEmpty || value == 'Unknown' ? 'unknown' : value;

  /// Closed Device Connected / Device Paired properties. Persistence fields
  /// from [BtDevice.toJson] (raw id, name, serial, locator, RSSI) stay off
  /// the analytics channel; hashed identity is the join key.
  static Map<String, Object> _deviceConnectionEventProperties(BtDevice device) => {
        'type': device.type.name,
        'firmware_revision': _knownDeviceValue(device.firmwareRevision),
        'model': _knownDeviceValue(device.modelNumber),
        'device_vendor': device.type.analyticsVendor,
        'hardware_family': DeviceUtils.analyticsHardwareFamily(device),
        ..._deviceIdentityProperties(device),
      };

  static Map<String, Object> _deviceIdentityProperties(BtDevice device) {
    final serial = device.serialNumber?.trim();
    String hash(String value) => sha256.convert(utf8.encode(value)).toString().substring(0, 16);
    final transportIdKind = switch (device.type) {
      DeviceType.appleWatch => 'watch_identifier',
      DeviceType.limitless => 'limitless_identifier',
      DeviceType.raybanMeta => 'rayban_identifier',
      _ => 'ble_identifier',
    };
    return {
      'transport_device_id': hash(device.id),
      'transport_id_kind': transportIdKind,
      'transport_id_stability': 'platform_dependent',
      if (serial != null && serial.isNotEmpty && serial != 'Unknown') ...{
        'hardware_id': hash(serial),
        'hardware_id_kind': 'manufacturer_serial',
        'hardware_id_stable': true,
      } else ...{
        'hardware_id_kind': 'unavailable',
        'hardware_id_stable': false,
      },
    };
  }

  void memoriesPageCategoryOpened(MemoryCategory category) =>
      track('Fact Page Category Opened', properties: {'category': category.toString().split('.').last});

  void memoriesPageDeletedMemory(Memory memory) =>
      track('Fact Page Deleted Fact', properties: {'fact_category': memory.category.toString().split('.').last});

  void memoriesPageEditedMemory() => const TypedEvents().emit(const MemoriesPageEditedMemory());

  void memoriesPageCreateMemoryBtn() => const TypedEvents().emit(const MemoriesPageCreateMemoryBtn());

  void memoriesPageCreatedMemory(MemoryCategory category) =>
      track('Fact Page Created Fact', properties: {'fact_category': category.toString().split('.').last});

  void memorySearched(String query, int resultsCount) {
    track(
      'Fact Searched',
      properties: _searchProperties(query: query, resultsCount: resultsCount, surface: 'facts'),
    );
  }

  void memorySearchCleared(int totalFactsCount) {
    const TypedEvents().emit(MemorySearchCleared(totalFactsCount: totalFactsCount));
  }

  void memoryListItemClicked(Memory memory) {
    track(
      'Fact List Item Clicked',
      properties: {'fact_id': memory.id, 'fact_category': memory.category.toString().split('.').last},
    );
  }

  void memoryVisibilityChanged(Memory memory, MemoryVisibility newVisibility) {
    track(
      'Fact Visibility Changed',
      properties: {
        'fact_id': memory.id,
        'fact_category': memory.category.toString().split('.').last,
        'new_visibility': newVisibility.name,
      },
    );
  }

  /// "Things I learned today" card became visible. Counts only — the card's
  /// content and memory ids never leave the device through analytics.
  void memoryReviewCardShown({required int itemCount, required String source}) {
    track('memory_review_card_shown', properties: {'item_count': itemCount, 'source': source});
  }

  /// One accept / reject / edit verdict on a learned memory.
  ///
  /// [action] is accept|reject|edit, [outcome] is ok|error, [source] is
  /// chat_block|daily_summary_detail. `memory_category` is the coarse category
  /// label; no memory content and no raw memory id are ever attached.
  void memoryReviewAction({
    required String source,
    required String action,
    required String outcome,
    required String memoryCategory,
  }) {
    track(
      'memory_review_action',
      properties: {'source': source, 'action': action, 'outcome': outcome, 'memory_category': memoryCategory},
    );
  }

  /// The one grounded follow-up chip under an answer was tapped.
  ///
  /// Mobile has no `question_asked` event to attribute to, so the origin is
  /// carried by this event instead of as a property on a send event.
  void followUpChipTapped({required String source}) {
    track('followup_chip_tapped', properties: {'source': source});
  }

  void memoriesAllVisibilityChanged(MemoryVisibility newVisibility, int count) {
    const TypedEvents().emit(
      MemoriesAllVisibilityChanged(
        newVisibility: switch (newVisibility) {
          MemoryVisibility.private => MemoriesAllVisibilityChangedNewVisibility.private,
          MemoryVisibility.public => MemoriesAllVisibilityChangedNewVisibility.public,
          MemoryVisibility.shared => MemoriesAllVisibilityChangedNewVisibility.shared,
        },
        factsCount: count,
      ),
    );
  }

  void memoriesAllDeleted(int countBeforeDeletion) {
    const TypedEvents().emit(MemoriesAllDeleted(factsCountBeforeDeletion: countBeforeDeletion));
  }

  void memoriesFiltered(String filter) => track('Facts Filtered', properties: {'filter': filter});
  void memoriesManagementSheetOpened() => const TypedEvents().emit(const MemoriesManagementSheetOpened());

  Map<String, dynamic> _getTranscriptProperties(String transcript) {
    String transcriptCopy = transcript.substring(0, transcript.length);
    int speakersCount = 0;
    for (int i = 0; i < 5; i++) {
      if (transcriptCopy.contains('Speaker $i:')) speakersCount++;
      transcriptCopy = transcriptCopy.replaceAll('Speaker $i:', '');
    }
    transcriptCopy = transcriptCopy.replaceAll('  ', ' ').trim();
    return {
      'transcript_length': transcriptCopy.length,
      'transcript_word_count': transcriptCopy.split(' ').length,
      'speaker_count': speakersCount,
    };
  }

  Map<String, dynamic> getConversationEventProperties(ServerConversation convo) {
    var properties = _getTranscriptProperties(convo.getTranscript());
    int hoursAgo = DateTime.now().difference(convo.createdAt).inHours;
    properties['memory_hours_since_creation'] = hoursAgo;
    properties['memory_id'] = convo.id;
    properties['memory_discarded'] = convo.discarded;
    return properties;
  }

  void conversationCreated(ServerConversation conversation, {BtDevice? recordingDevice}) {
    // Named fields only. getConversationEventProperties reads getTranscript()
    // to derive counts; Memory Created must not pull user content into analytics.
    final properties = <String, dynamic>{
      'memory_id': conversation.id,
      'memory_discarded': conversation.discarded,
      'memory_hours_since_creation': DateTime.now().difference(conversation.createdAt).inHours,
      'memory_result': conversation.discarded ? 'discarded' : 'saved',
      'action_items_count': conversation.structured.actionItems.length,
      'transcript_language': _preferences.userPrimaryLanguage,
      'conversation_source': conversation.source?.toString().split('.').last ?? 'unknown',
      'duration_seconds': conversation.getDurationInSeconds(),
      'timestamp': conversation.createdAt.toIso8601String(),
    };
    properties.addAll(recordingDeviceProperties(recordingDevice));

    if (conversation.appResults.isNotEmpty) {
      var summarizedApp = conversation.appResults.firstOrNull;
      if (summarizedApp != null && summarizedApp.appId != null) {
        properties['summary_app_id'] = summarizedApp.appId!;
      }
    }

    track('Memory Created', properties: properties);
  }

  @visibleForTesting
  static Map<String, Object> recordingDeviceProperties(BtDevice? device) => {
        'recording_hardware_type': device?.type.name ?? 'phone',
        'recording_firmware_revision': device == null ? 'not_applicable' : _knownDeviceValue(device.firmwareRevision),
      };

  void conversationListItemClicked(ServerConversation conversation, int idx) =>
      track('Memory List Item Clicked', properties: getConversationEventProperties(conversation));

  void conversationShareButtonClick(ServerConversation conversation) =>
      track('Memory Share Button Clicked', properties: getConversationEventProperties(conversation));

  void conversationDeleted(ServerConversation conversation) =>
      track('Memory Deleted', properties: getConversationEventProperties(conversation));

  void chatMessageSent({
    required String message,
    required bool includesFiles,
    required int numberOfFiles,
    required String chatTargetId,
    required bool isPersonaChat,
    required bool isVoiceInput,
  }) =>
      track(
        'Chat Message Sent',
        properties: {
          'message_length': message.length,
          'message_word_count': message.split(' ').length,
          'includes_files': includesFiles,
          'number_of_files': numberOfFiles,
          'chat_target_id': chatTargetId,
          'is_persona_chat': isPersonaChat,
          'is_voice_input': isVoiceInput,
        },
      );

  void chatVoiceInputUsed({required String chatTargetId, required bool isPersonaChat}) {
    track('Chat Voice Input Used', properties: {'chat_target_id': chatTargetId, 'is_persona_chat': isPersonaChat});
  }

  void speechProfileCapturePageClicked() => const TypedEvents().emit(const SpeechProfileCapturePageClicked());

  void speechProfileSkipped() => const TypedEvents().emit(const SpeechProfileSkipped());

  void speechProfileUploadSucceeded() => const TypedEvents().emit(const SpeechProfileUploadSucceeded());

  void speechProfileUploadFailed({String? reason, int? statusCode}) => track(
        speechProfileEnrollEventName(SpeechProfileEnrollEvent.uploadFailed),
        properties: {if (reason != null) 'reason': reason, if (statusCode != null) 'status_code': statusCode},
      );

  void speechProfileEmbeddingStored() => const TypedEvents().emit(const SpeechProfileEmbeddingStored());

  void speechProfileContinued() => const TypedEvents().emit(const SpeechProfileContinued());

  void showDiscardedMemoriesToggled(bool showDiscarded) =>
      const TypedEvents().emit(ShowDiscardedMemoriesToggled(showDiscarded: showDiscarded));

  // Conversation Display Settings Events
  void conversationDisplaySettingsOpened() => const TypedEvents().emit(const ConversationDisplaySettingsOpened());

  void showShortConversationsToggled(bool showShort) =>
      const TypedEvents().emit(ShowShortConversationsToggled(showShort: showShort));

  void showDiscardedConversationsToggled(bool showDiscarded) =>
      const TypedEvents().emit(ShowDiscardedConversationsToggled(showDiscarded: showDiscarded));

  void shortConversationThresholdChanged(int thresholdSeconds) => const TypedEvents().emit(
        ShortConversationThresholdChanged(thresholdSeconds: thresholdSeconds, thresholdMinutes: thresholdSeconds ~/ 60),
      );

  void voiceResponseToggled(bool enabled) => const TypedEvents().emit(VoiceResponseToggled(enabled: enabled));

  void voiceResponseModeChanged(int mode) {
    const TypedEvents().emit(
      VoiceResponseModeChanged(
        mode: switch (mode) {
          0 => VoiceResponseModeChangedMode.off,
          1 => VoiceResponseModeChangedMode.headphonesOnly,
          2 => VoiceResponseModeChangedMode.always,
          _ => VoiceResponseModeChangedMode.unknown,
        },
        modeInt: mode,
      ),
    );
  }

  /// One terminal outcome for a spoken-reply attempt.
  ///
  /// [firstAudioLatencyMs] is the time from `beginResponse` to the first cloud
  /// or fallback audio start. Registry ints cannot be omitted, so a lifecycle
  /// that never started audio reports -1.
  void voiceReplyPlayback({
    required VoiceReplyPlaybackOutcome outcome,
    required VoiceReplyPlaybackSkipReason skipReason,
    required VoiceReplyPlaybackMode mode,
    required VoiceReplyPlaybackOutputRoute outputRoute,
    required int chunksRequested,
    required int chunksPlayed,
    required int chunksDropped,
    required VoiceReplyPlaybackFallbackReason fallbackReason,
    required int firstAudioLatencyMs,
    required VoiceReplyPlaybackInterruptSource interruptSource,
  }) =>
      const TypedEvents().emit(
        VoiceReplyPlayback(
          outcome: outcome,
          skipReason: skipReason,
          mode: mode,
          outputRoute: outputRoute,
          chunksRequested: chunksRequested,
          chunksPlayed: chunksPlayed,
          chunksDropped: chunksDropped,
          fallbackReason: fallbackReason,
          firstAudioLatencyMs: firstAudioLatencyMs,
          interruptSource: interruptSource,
        ),
      );

  // Conversation Merge Events
  void conversationMergeSelectionModeEntered() =>
      const TypedEvents().emit(const ConversationMergeSelectionModeEntered());

  void conversationMergeSelectionModeExited() => const TypedEvents().emit(const ConversationMergeSelectionModeExited());

  void conversationSelectedForMerge(String conversationId, int totalSelected) => track(
        'Conversation Selected For Merge',
        properties: {'conversation_id': conversationId, 'total_selected': totalSelected},
      );

  void conversationMergeInitiated(List<String> conversationIds) => track(
        'Conversation Merge Initiated',
        properties: {'conversation_count': conversationIds.length, 'conversation_ids': conversationIds},
      );

  void conversationMergeCompleted(String mergedConversationId, List<String> removedConversationIds) => track(
        'Conversation Merge Completed',
        properties: {
          'merged_conversation_id': mergedConversationId,
          'removed_count': removedConversationIds.length,
          'removed_conversation_ids': removedConversationIds,
        },
      );

  void conversationMergeFailed(List<String> conversationIds) => track(
        'Conversation Merge Failed',
        properties: {'conversation_count': conversationIds.length, 'conversation_ids': conversationIds},
      );

  // Important Conversation Share Events
  void importantConversationNotificationReceived(String conversationId) =>
      track('Important Conversation Notification Received', properties: {'conversation_id': conversationId});

  void shareToContactsSheetOpened(String conversationId) =>
      track('Share To Contacts Sheet Opened', properties: {'conversation_id': conversationId});

  void shareToContactsSelected(String conversationId, int contactCount) => track(
        'Share To Contacts Selected',
        properties: {'conversation_id': conversationId, 'contact_count': contactCount},
      );

  void shareToContactsSmsOpened(String conversationId, int contactCount) => track(
        'Share To Contacts SMS Opened',
        properties: {'conversation_id': conversationId, 'contact_count': contactCount},
      );

  void chatMessageConversationClicked(ServerConversation conversation) =>
      track('Chat Message Memory Clicked', properties: getConversationEventProperties(conversation));

  void addManualConversationClicked() => const TypedEvents().emit(const AddManualConversationClicked());

  void manualConversationCreated(ServerConversation conversation) =>
      track('Manual Memory Created', properties: getConversationEventProperties(conversation));

  void setUserProperties(String whatDoYouDo, String whereDoYouPlanToUseYourFriend, String ageRange) {
    _setUserPropertiesBatch({
      'What the user does': whatDoYouDo,
      'Using Omi At': whereDoYouPlanToUseYourFriend,
      'Age Range': ageRange,
    });
  }

  void reProcessConversation(ServerConversation conversation) =>
      track('Re-process Memory', properties: getConversationEventProperties(conversation));

  void developerModeEnabled() {
    const TypedEvents().emit(const DeveloperModeEnabled());
    setUserProperty('Dev Mode Enabled', true);
  }

  void developerModeDisabled() {
    const TypedEvents().emit(const DeveloperModeDisabled());
    setUserProperty('Dev Mode Enabled', false);
  }

  void userIDCopied() => const TypedEvents().emit(const UserIDCopied());

  void exportMemories() => const TypedEvents().emit(const ExportMemories());

  void importMemories() => const TypedEvents().emit(const ImportMemories());

  void importedMemories() => const TypedEvents().emit(const ImportedMemories());

  void supportContacted() => const TypedEvents().emit(const SupportContacted());

  void copiedConversationDetails(ServerConversation conversation, {String source = ''}) =>
      track('Copied Memory Detail $source'.trim(), properties: getConversationEventProperties(conversation));

  void checkedActionItem(ServerConversation conversation, int idx) =>
      track('Checked Action Item', properties: getConversationEventProperties(conversation));

  void uncheckedActionItem(ServerConversation conversation, int idx) =>
      track('Unchecked Action Item', properties: getConversationEventProperties(conversation));

  void deletedActionItem(ServerConversation conversation) =>
      track('Deleted Action Item', properties: getConversationEventProperties(conversation));

  /// [source] is a closed surface id (`chat_quota_exceeded`, `locked_memory`, …).
  /// [currentPlan] is a catalog tier id. Unknown wires collapse to `unknown`.
  void paywallOpened(String source, {String currentPlan = 'unknown'}) => const TypedEvents().emit(
        PaywallOpened(
          source:
              _closedEnum(PaywallOpenedSource.values, source, PaywallOpenedSource.unknown, (value) => value.wireName),
          currentPlan: _closedEnum(
            PaywallOpenedCurrentPlan.values,
            _planWire(currentPlan),
            PaywallOpenedCurrentPlan.unknown,
            (value) => value.wireName,
          ),
        ),
      );

  /// `Paywall Opened` for a Pro moment, with whether the reader has an Omi and whether it was
  /// recording. Sent by name: an over-the-air patch runs on builds whose generated event has neither
  /// these properties nor the Pro moments' sources.
  void proMomentPaywallOpened(
    String source, {
    required String currentPlan,
    required bool hasOmi,
    required bool omiRecording,
  }) =>
      track('Paywall Opened', properties: {
        'source': source,
        'current_plan': _planWire(currentPlan),
        'has_omi': hasOmi,
        'omi_recording': omiRecording,
      });

  /// The account reached a Pro moment while in [arm] of [experiment]: PostHog's own exposure event, kept
  /// at 100%, with the moment as `source` (the copies PostHog makes of `$feature_flag_called` have none).
  /// Queued until the identity settles. False with analytics off: then nothing is sent.
  bool proMomentReached(
    String experiment,
    String arm, {
    required String source,
    required bool hasOmi,
    required bool omiRecording,
  }) {
    if (!_trackingEnabled) return false;
    track(r'$experiment_exposure', properties: {
      r'$feature_flag': experiment,
      r'$feature_flag_response': arm,
      'source': source,
      'has_omi': hasOmi,
      'omi_recording': omiRecording,
    });
    return true;
  }

  /// [plan] is the tier id. [billingInterval] is `month` or `year`, not the
  /// sheet's yearly/monthly toggle. [source] is the surface that opened the sheet.
  void upgradePlanSelected({required String plan, required String billingInterval, required String source}) =>
      const TypedEvents().emit(
        UpgradePlanSelected(
          plan: _closedEnum(
            UpgradePlanSelectedPlan.values,
            _planWire(plan),
            UpgradePlanSelectedPlan.unknown,
            (value) => value.wireName,
          ),
          billingInterval: _closedEnum(
            UpgradePlanSelectedBillingInterval.values,
            _intervalWire(billingInterval),
            UpgradePlanSelectedBillingInterval.unknown,
            (value) => value.wireName,
          ),
          source: _closedEnum(
            UpgradePlanSelectedSource.values,
            source,
            UpgradePlanSelectedSource.unknown,
            (value) => value.wireName,
          ),
        ),
      );

  void checkoutOpened(
          {required String plan,
          required String billingInterval,
          required String source,
          required CheckoutOpenedProvider provider}) =>
      const TypedEvents().emit(
        CheckoutOpened(
          provider: provider,
          plan: _closedEnum(
            CheckoutOpenedPlan.values,
            _planWire(plan),
            CheckoutOpenedPlan.unknown,
            (value) => value.wireName,
          ),
          billingInterval: _closedEnum(
            CheckoutOpenedBillingInterval.values,
            _intervalWire(billingInterval),
            CheckoutOpenedBillingInterval.unknown,
            (value) => value.wireName,
          ),
          source: _closedEnum(
            CheckoutOpenedSource.values,
            source,
            CheckoutOpenedSource.unknown,
            (value) => value.wireName,
          ),
        ),
      );

  void allowanceBlockShown({
    required AllowanceBlockShownSource source,
    required String currentPlan,
    required AllowanceBlockShownReason reason,
  }) =>
      const TypedEvents().emit(AllowanceBlockShown(
        source: source,
        currentPlan: _closedEnum(
          AllowanceBlockShownCurrentPlan.values,
          _planWire(currentPlan),
          AllowanceBlockShownCurrentPlan.unknown,
          (value) => value.wireName,
        ),
        reason: reason,
      ));

  void upgradeSucceeded({required String previousPlan, required String newPlan, required String billingInterval}) {
    const TypedEvents().emit(
      SubscriptionPlanChanged(
        previousPlan: _closedEnum(
          SubscriptionPlanChangedPreviousPlan.values,
          _planWire(previousPlan),
          SubscriptionPlanChangedPreviousPlan.unknown,
          (value) => value.wireName,
        ),
        newPlan: _closedEnum(
          SubscriptionPlanChangedNewPlan.values,
          _planWire(newPlan),
          SubscriptionPlanChangedNewPlan.unknown,
          (value) => value.wireName,
        ),
        billingInterval: _closedEnum(
          SubscriptionPlanChangedBillingInterval.values,
          _intervalWire(billingInterval),
          SubscriptionPlanChangedBillingInterval.unknown,
          (value) => value.wireName,
        ),
        changeSource: SubscriptionPlanChangedChangeSource.mobileCheckout,
      ),
    );
    // Released `Upgrade Succeeded` cannot gain properties. Tier and interval
    // ride the attributed event emitted in the same checkout-success call.
    const TypedEvents().emit(
      UpgradeSucceededAttributed(
        plan: _closedEnum(
          UpgradeSucceededAttributedPlan.values,
          _planWire(newPlan),
          UpgradeSucceededAttributedPlan.unknown,
          (value) => value.wireName,
        ),
        billingInterval: _closedEnum(
          UpgradeSucceededAttributedBillingInterval.values,
          _intervalWire(billingInterval),
          UpgradeSucceededAttributedBillingInterval.unknown,
          (value) => value.wireName,
        ),
      ),
    );
    const TypedEvents().emit(const UpgradeSucceeded());
  }

  void upgradeCancelled() => const TypedEvents().emit(const UpgradeCancelled());

  /// Google Play Billing purchase step, emitted next to the existing purchase events (Play path only).
  void playBillingStage({required UpgradeBillingProviderStage stage, required String billingInterval}) =>
      const TypedEvents().emit(
        UpgradeBillingProvider(
          provider: UpgradeBillingProviderProvider.play,
          stage: stage,
          billingInterval: _closedEnum(
            UpgradeBillingProviderBillingInterval.values,
            _intervalWire(billingInterval),
            UpgradeBillingProviderBillingInterval.unknown,
            (value) => value.wireName,
          ),
        ),
      );

  /// Store-update prompt (`upgrade_alert.dart`), not the subscription paywall.
  void upgradeModalDismissed() => const TypedEvents().emit(const UpgradeModalDismissed());

  /// Store-update prompt (`upgrade_alert.dart`), not the subscription paywall.
  void upgradeModalClicked() => const TypedEvents().emit(const UpgradeModalClicked());

  void subscriptionCancelFlowStarted() => const TypedEvents().emit(const SubscriptionCancelFlowStarted());

  void subscriptionCancelReasonSelected({required String reason}) => const TypedEvents().emit(
        SubscriptionCancelReasonSelected(
          reason: _closedEnum(
            SubscriptionCancelReasonSelectedReason.values,
            _cancelReasonWire(reason),
            SubscriptionCancelReasonSelectedReason.unknown,
            (value) => value.wireName,
          ),
        ),
      );

  void subscriptionCancelConfirmed({required String reason, String? details, bool trialNotice = false}) =>
      const TypedEvents().emit(
        SubscriptionCancelConfirmed(
          reason: _closedEnum(
            SubscriptionCancelConfirmedReason.values,
            _cancelReasonWire(reason),
            SubscriptionCancelConfirmedReason.unknown,
            (value) => value.wireName,
          ),
          hasDetails: details?.isNotEmpty == true,
          trialNotice: trialNotice ? 1 : null,
        ),
      );

  void subscriptionCancelKeptPlan({required int step, String? reason, bool trialNotice = false}) =>
      const TypedEvents().emit(
        SubscriptionCancelKeptPlan(
          step: step,
          reason: _closedEnum(
            SubscriptionCancelKeptPlanReason.values,
            _cancelReasonWire(reason),
            SubscriptionCancelKeptPlanReason.unknown,
            (value) => value.wireName,
          ),
          trialNotice: trialNotice ? 1 : null,
        ),
      );

  void subscriptionCancelAbandoned({required int step, String? reason, bool trialNotice = false}) =>
      const TypedEvents().emit(
        SubscriptionCancelAbandoned(
          step: step,
          reason: _closedEnum(
            SubscriptionCancelAbandonedReason.values,
            _cancelReasonWire(reason),
            SubscriptionCancelAbandonedReason.unknown,
            (value) => value.wireName,
          ),
          trialNotice: trialNotice ? 1 : null,
        ),
      );

  void connectFriendClicked() => const TypedEvents().emit(const ConnectFriendClicked());

  void disconnectFriendClicked() => const TypedEvents().emit(const DisconnectFriendClicked());

  void batteryIndicatorClicked() => const TypedEvents().emit(const BatteryIndicatorClicked());

  void useWithoutDeviceOnboardingWelcome() => const TypedEvents().emit(const UseWithoutDeviceOnboardingWelcome());

  void useWithoutDeviceOnboardingFindDevices() =>
      const TypedEvents().emit(const UseWithoutDeviceOnboardingFindDevices());

  // void pageViewed(String pageName) => startTimingEvent('Page View $pageName');

  void addedPerson() => const TypedEvents().emit(const AddedPerson());

  void removedPerson() => const TypedEvents().emit(const RemovedPerson());

  void tagSheetOpened() => const TypedEvents().emit(const TagSheetOpened());

  void taggedSegment(String assignType) => track('Tagged Segment $assignType');

  void untaggedSegment() => const TypedEvents().emit(const UntaggedSegment());

  void editSegmentTextStarted() => const TypedEvents().emit(const EditSegmentTextStarted());

  void editSegmentTextSaved() => const TypedEvents().emit(const EditSegmentTextSaved());

  void editSegmentTextCancelled() => const TypedEvents().emit(const EditSegmentTextCancelled());

  void editSummaryStarted() => const TypedEvents().emit(const EditSummaryStarted());

  void editSummarySaved() => const TypedEvents().emit(const EditSummarySaved());

  void editSummaryCancelled() => const TypedEvents().emit(const EditSummaryCancelled());

  void deleteAccountClicked() => const TypedEvents().emit(const DeleteAccountClicked());

  void deleteAccountConfirmed() => const TypedEvents().emit(const DeleteAccountConfirmed());

  void deleteAccountCancelled() => const TypedEvents().emit(const DeleteAccountCancelled());

  void deleteAccountFlowStarted() => const TypedEvents().emit(const DeleteAccountFlowStarted());

  void deleteAccountReasonSelected({required String reason}) =>
      track('Delete Account Reason Selected', properties: {'reason': reason});

  void deleteAccountFeedbackSubmitted({required String reason, String? details}) => track(
        'Delete Account Feedback Submitted',
        properties: {'reason': reason, 'has_details': details?.isNotEmpty == true},
      );

  void deleteAccountAbandoned({required int step, String? reason}) =>
      track('Delete Account Abandoned', properties: {'step': step, 'reason': reason});

  void deleteAccountKeptAccount({required int step, String? reason}) =>
      track('Delete Account Kept Account', properties: {'step': step, 'reason': reason});

  void deleteUser() => PlatformService.executeIfSupported(PlatformService.isAnalyticsSupported, () {
        final adapter = _adapter;
        if (adapter == null) return;
        adapter.track(eventName: 'User Deleted');
        adapter.reset();
        currentScreen.value = null;
      });

  // Apps Filter
  void appsFilterOpened() => const TypedEvents().emit(const AppsFilterOpened());
  void appsFilterApplied() => const TypedEvents().emit(const AppsFilterApplied());
  void appsCategoryFilter(String category, bool isSelected) {
    track('Apps Category Filter', properties: {'category': category, 'selected': isSelected});
  }

  void appsTypeFilter(String type, bool isSelected) {
    track('Apps Type Filter', properties: {'type': type, 'selected': isSelected});
  }

  void appsSortFilter(String sortBy, bool isSelected) {
    track('Apps Sort Filter', properties: {'sort_by': sortBy, 'selected': isSelected});
  }

  void appsRatingFilter(String rating, bool isSelected) {
    track('Apps Rating Filter', properties: {'rating': rating, 'selected': isSelected});
  }

  void appsCapabilityFilter(String capability, bool isSelected) {
    track('Apps Capability Filter', properties: {'capability': capability, 'selected': isSelected});
  }

  void appsClearFilters() => const TypedEvents().emit(const AppsClearFilters());

  // Brain Map Events
  void brainMapOpened() => const TypedEvents().emit(const BrainMapOpened());

  void brainMapNodeClicked(String nodeId, String label, String type) {
    track(
      'Brain Map Node Clicked',
      properties: {
        'type': const {'person', 'place', 'organization', 'concept', 'event', 'memory'}.contains(type) ? type : 'other',
      },
    );
  }

  void brainMapShareClicked() => const TypedEvents().emit(const BrainMapShareClicked());

  // Summarized Apps Sheet Events
  void summarizedAppSheetViewed({required String conversationId, String? currentSummarizedAppId}) {
    track(
      'Summarized App Sheet Viewed',
      properties: {'conversation_id': conversationId, 'current_summarized_app_id': currentSummarizedAppId ?? 'auto'},
    );
  }

  void summarizedAppSelected({required String conversationId, required String selectedAppId, String? previousAppId}) {
    track(
      'Summarized App Selected',
      properties: {
        'conversation_id': conversationId,
        'selected_app_id': selectedAppId,
        'previous_app_id': previousAppId ?? 'auto',
      },
    );
  }

  void summarizedAppEnableAppsClicked({required String conversationId}) {
    track('Summarized App Enable Apps Clicked', properties: {'conversation_id': conversationId});
  }

  void summarizedAppCreateTemplateClicked({required String conversationId}) {
    track('Summarized App Create Template Clicked', properties: {'conversation_id': conversationId});
  }

  void quickTemplateCreated({required String conversationId, required String appName, required bool isPublic}) {
    track(
      'Quick Template Created',
      properties: {'conversation_id': conversationId, 'app_name': appName, 'is_public': isPublic},
    );
  }

  // Action Items Page Events
  void actionItemsPageOpened() => const TypedEvents().emit(const ActionItemsPageOpened());

  void actionItemsViewToggled(bool isGroupedView) {
    const TypedEvents().emit(ActionItemsViewToggled(groupedView: isGroupedView));
  }

  void actionItemToggledCompletionOnActionItemsPage({
    required String conversationId,
    required String actionItemDescription, // Only presence is emitted; never content.
    required bool isCompleted,
  }) {
    track(
      'Action Item Completion Toggled on Action Items Page',
      properties: {
        'conversation_id': conversationId,
        'has_description': actionItemDescription.isNotEmpty,
        'is_completed': isCompleted,
      },
    );
  }

  void actionItemTappedForEditOnActionItemsPage({
    required String conversationId,
    required String actionItemDescription,
  }) {
    track(
      'Action Item Tapped for Edit on Action Items Page',
      properties: {'conversation_id': conversationId, 'has_description': actionItemDescription.isNotEmpty},
    );
  }

  void actionItemsDateFilterApplied(String filterType) {
    track('Action Items Date Filter Applied', properties: {'filter_type': filterType});
  }

  void actionItemsDateFilterCleared() => const TypedEvents().emit(const ActionItemsDateFilterCleared());

  void actionItemTabChanged(String tabName) {
    track('Action Item Tab Changed', properties: {'tab_name': tabName});
  }

  void actionItemCompleted({required String fromTab}) {
    track('Action Item Completed', properties: {'from_tab': fromTab});
  }

  void trainingDataOptInSubmitted() {
    const TypedEvents().emit(const TrainingDataOptInSubmitted());
    setUserProperty('Training Data Opted In', true);
  }

  void trainingDataOptInApproved() {
    const TypedEvents().emit(const TrainingDataOptInApproved());
    setUserProperty('Training Data Status', 'approved');
  }

  // Homepage Events
  void recordingMuteToggled({required bool muted, required String recordingType, required String source}) {
    track('Recording Mute Toggled', properties: {'is_muted': muted, 'recording_type': recordingType, 'source': source});
  }

  void deletedConversationsFilterToggled(bool showDeleted) {
    const TypedEvents().emit(DeletedConversationsFilterToggled(showDeleted: showDeleted));
  }

  void calendarFilterApplied(DateTime startDate, DateTime endDate) {
    track(
      'Calendar Filter Applied',
      properties: {
        'start_date': startDate.toIso8601String(),
        'end_date': endDate.toIso8601String(),
        'range_days': endDate.difference(startDate).inDays,
        'days_ago': DateTime.now().difference(startDate).inDays,
      },
    );
  }

  void calendarFilterCleared() => const TypedEvents().emit(const CalendarFilterCleared());

  void searchBarFocused() => const TypedEvents().emit(const SearchBarFocused());

  void searchQueryEntered(String query, int resultsCount) {
    track(
      'Search Query Entered',
      properties: _searchProperties(query: query, resultsCount: resultsCount, surface: 'conversations'),
    );
  }

  void searchQueryCleared() => const TypedEvents().emit(const SearchQueryCleared());

  void conversationOpenedFromSearch({
    required ServerConversation conversation,
    required String searchQuery,
    required int conversationIndexInResults,
  }) {
    var properties = getConversationEventProperties(conversation);
    properties.addAll(_searchProperties(query: searchQuery, surface: 'conversations'));
    properties['conversation_index_in_results'] = conversationIndexInResults;
    track('Conversation Opened From Search', properties: properties);
  }

  void liveTranscriptCardClicked({
    required bool hasSegments,
    required bool hasPhotos,
    required int segmentCount,
    required int photoCount,
  }) =>
      const TypedEvents().emit(
        LiveTranscriptCardClicked(
          hasSegments: hasSegments,
          hasPhotos: hasPhotos,
          segmentCount: segmentCount,
          photoCount: photoCount,
        ),
      );

  void conversationListItemClickedWithTimeDifference({
    required ServerConversation conversation,
    required int conversationIndex,
    required int hoursSinceConversation,
  }) {
    var properties = getConversationEventProperties(conversation);
    properties['conversation_index'] = conversationIndex;
    properties['hours_since_conversation'] = hoursSinceConversation;
    track('Conversation List Item Clicked', properties: properties);
  }

  void conversationSwipedToDelete(ServerConversation conversation) {
    var properties = getConversationEventProperties(conversation);
    track('Conversation Swiped To Delete', properties: properties);
  }

  // Conversation Detail Page Events
  void conversationDetailTabChanged(String tabName) {
    track('Conversation Detail Tab Changed', properties: {'tab_name': tabName});
  }

  void speakerEdited({required String conversationId, required int oldSpeakerCount, required int newSpeakerCount}) {
    track(
      'Speaker Edited',
      properties: {
        'conversation_id': conversationId,
        'old_speaker_count': oldSpeakerCount,
        'new_speaker_count': newSpeakerCount,
        'speaker_count_changed': oldSpeakerCount != newSpeakerCount,
      },
    );
  }

  void conversationDetailSearchClicked({required String conversationId}) {
    track('Conversation Detail Search Clicked', properties: {'conversation_id': conversationId});
  }

  void conversationDetailSearchQueryEntered({
    required String conversationId,
    required String query,
    required int resultsCount,
    required String activeTab,
  }) {
    final properties = _searchProperties(query: query, resultsCount: resultsCount, surface: 'conversation_detail');
    properties.addAll({'conversation_id': conversationId, 'active_tab': activeTab});
    track('Conversation Detail Search Query Entered', properties: properties);
  }

  void conversationReprocessedWithApp({
    required String conversationId,
    required String appId,
    required String appName,
    required bool isOwnApp,
    required bool wasAutoSelected,
  }) {
    track(
      'Conversation Reprocessed',
      properties: {
        'conversation_id': conversationId,
        'app_id': appId,
        'app_name': appName,
        'is_own_app': isOwnApp,
        'was_auto_selected': wasAutoSelected,
      },
    );
  }

  void conversationShared({required ServerConversation conversation, required String shareMethod}) {
    var properties = getConversationEventProperties(conversation);
    properties['share_method'] = shareMethod;
    track('Conversation Shared', properties: properties);
  }

  void conversationThreeDotsMenuOpened({required String conversationId}) {
    track('Conversation Three Dots Menu Opened', properties: {'conversation_id': conversationId});
  }

  void conversationThreeDotsMenuActionSelected({required String conversationId, required String action}) {
    track(
      'Conversation Three Dots Menu Action Selected',
      properties: {'conversation_id': conversationId, 'action': action},
    );
  }

  // ---- ACTION ITEMS TRACKING ----

  void actionItemChecked({required String actionItemId, required bool completed, required DateTime timestamp}) {
    track(
      'Action Item Checked',
      properties: {'action_item_id': actionItemId, 'completed': completed, 'timestamp': timestamp.toIso8601String()},
    );
  }

  void exportTasksBannerClicked() => const TypedEvents().emit(const ExportTasksBannerClicked());

  void taskIntegrationEnabled({required String appName, required bool success}) {
    track('Task Integration Enabled', properties: {'app_name': appName, 'success': success});
  }

  void taskIntegrationAuthFailed({required String appName}) {
    track('Task Integration Auth Failed', properties: {'app_name': appName});
  }

  void taskIntegrationSettingsOpened({required String appName}) {
    track('Task Integration Settings Opened', properties: {'app_name': appName});
  }

  // ---- TRANSCRIPTION / CUSTOM STT TRACKING ----

  void transcriptionSourceSelected({
    required String source, // 'omi' or 'custom'
  }) {
    track('Transcription Source Selected', properties: {'source': source});
  }

  void transcriptionProviderSelected({
    required String provider, // e.g. 'openai', 'deepgram', 'gemini', 'local_whisper', 'custom', 'custom_live'
  }) {
    track('Transcription Provider Selected', properties: {'provider': provider});
  }

  // ---- AUDIO PLAYBACK TRACKING ----

  /// Closed vocabulary of [audioPlaybackFailed] reasons: the bar's failure kinds plus the
  /// `http_<status>` family. Anything else (free text, exception strings) reports `unknown`.
  static const audioPlaybackFailureReasons = {
    'pending_timeout',
    'no_matching_sources',
    'no_audio_files',
    'transport',
    'load_failed',
    'stream_error',
    'unmappable',
    'unavailable',
    'seek_failed',
    'local_audio_missing',
  };

  static String audioPlaybackFailureReason(String reason) {
    if (audioPlaybackFailureReasons.contains(reason)) return reason;
    if (RegExp(r'^http_\d{3}$').hasMatch(reason)) return reason;
    if (reason.startsWith('http_') && ApiProblemKind.values.any((kind) => reason == 'http_${kind.name}')) return reason;
    return 'unknown';
  }

  void audioPlaybackFailed({required String conversationId, required String reason}) {
    track(
      'Audio Playback Failed',
      properties: {'conversation_id': conversationId, 'reason': audioPlaybackFailureReason(reason)},
    );
  }

  /// A conversation's audio became playable. [loadMs] runs from the first play/seek intent to a
  /// loaded player; [pollCount] is how many `/urls` answers were still pending; registry ints cannot
  /// be omitted, so an unknown conversation age reports -1.
  void conversationAudioReady({
    required ConversationAudioReadySource source,
    required ConversationAudioReadyLocalCoverage localCoverage,
    required int loadMs,
    required int pollCount,
    required int conversationAgeHours,
  }) =>
      const TypedEvents().emit(
        ConversationAudioReady(
          source: source,
          localCoverage: localCoverage,
          loadMs: loadMs,
          pollCount: pollCount,
          conversationAgeHours: conversationAgeHours,
        ),
      );

  void audioPlaybackStarted({required String conversationId, int? durationSeconds}) {
    track(
      'Audio Playback Started',
      properties: {'conversation_id': conversationId, if (durationSeconds != null) 'duration_seconds': durationSeconds},
    );
  }

  void audioPlaybackPaused({required String conversationId, required int positionSeconds, int? durationSeconds}) {
    track(
      'Audio Playback Paused',
      properties: {
        'conversation_id': conversationId,
        'position_seconds': positionSeconds,
        if (durationSeconds != null) 'duration_seconds': durationSeconds,
        if (durationSeconds != null && durationSeconds > 0)
          'completion_percentage': ((positionSeconds / durationSeconds) * 100).round(),
      },
    );
  }

  void audioPlaybackSeeked({required String conversationId, required int toPositionSeconds}) {
    track(
      'Audio Playback Seeked',
      properties: {'conversation_id': conversationId, 'to_position_seconds': toPositionSeconds},
    );
  }

  void transcriptSegmentTapped({
    required String conversationId,
    required double segmentStartSeconds,
    required double seekPositionSeconds,
  }) {
    track(
      'Transcript Segment Tapped',
      properties: {
        'conversation_id': conversationId,
        'segment_start_seconds': segmentStartSeconds,
        'seek_position_seconds': seekPositionSeconds,
      },
    );
  }

  void audioShareStarted({required String conversationId, required int audioFileCount}) {
    track('Audio Share Started', properties: {'conversation_id': conversationId, 'audio_file_count': audioFileCount});
  }

  void audioShareCompleted({
    required String conversationId,
    required int audioFileCount,
    required bool wasCombined,
    required int durationSeconds,
  }) {
    track(
      'Audio Share Completed',
      properties: {
        'conversation_id': conversationId,
        'audio_file_count': audioFileCount,
        'was_combined': wasCombined,
        'duration_seconds': durationSeconds,
      },
    );
  }

  void audioShareFailed({required String conversationId, String? errorMessage}) {
    track('Audio Share Failed', properties: {'conversation_id': conversationId, 'failure_class': 'unknown'});
  }

  void audioShareCancelled({required String conversationId}) {
    track('Audio Share Cancelled', properties: {'conversation_id': conversationId});
  }

  void actionItemExported({required String actionItemId, required String appName, required DateTime timestamp}) {
    track(
      'Action Item Exported',
      properties: {'action_item_id': actionItemId, 'app_name': appName, 'timestamp': timestamp.toIso8601String()},
    );
  }

  void actionItemManuallyAdded({required String actionItemId, required DateTime timestamp}) {
    track(
      'Action Item Manually Added',
      properties: {'action_item_id': actionItemId, 'timestamp': timestamp.toIso8601String()},
    );
  }

  void actionItemEdited({required String actionItemId, required bool titleChanged, required bool dateChanged}) {
    track(
      'Action Item Edited',
      properties: {'action_item_id': actionItemId, 'title_changed': titleChanged, 'date_changed': dateChanged},
    );
  }

  void appleRemindersSyncCompleted({
    required int pendingExported,
    required int syncedChecked,
    required int completionsPulled,
    required int completionsPushed,
    required int titleDuePulled,
    required int titleDuePushed,
    required int remindersUnlinked,
  }) =>
      const TypedEvents().emit(
        AppleRemindersSyncCompleted(
          pendingExported: pendingExported,
          syncedChecked: syncedChecked,
          completionsPulled: completionsPulled,
          completionsPushed: completionsPushed,
          titleDuePulled: titleDuePulled,
          titleDuePushed: titleDuePushed,
          remindersUnlinked: remindersUnlinked,
        ),
      );

  void appleReminderDirectSync({required String actionItemId}) {
    track('Apple Reminder Direct Sync', properties: {'action_item_id': actionItemId});
  }

  void appleReminderDeleted({required String actionItemId}) {
    track('Apple Reminder Deleted', properties: {'action_item_id': actionItemId});
  }

  // ---- SETTINGS PAGE TRACKING ----

  void settingsPageOpened({required String pageName}) {
    track('Settings Page Opened', properties: {'page_name': pageName});
  }

  void usageTabChanged({required String tabName}) {
    track('Usage Tab Changed', properties: {'tab_name': tabName});
  }

  // ---- APPS PAGE TRACKING ----

  void appsSearched({required String searchTerm, required int resultCount}) {
    track(
      'Apps Searched',
      properties: _searchProperties(query: searchTerm, resultsCount: resultCount, surface: 'apps'),
    );
  }

  void appsFilterMyApps({required bool enabled}) {
    const TypedEvents().emit(AppsFilterMyApps(enabled: enabled));
  }

  void appsFilterInstalled({required bool enabled}) {
    const TypedEvents().emit(AppsFilterInstalled(enabled: enabled));
  }

  void appsFilterRating({required int rating}) {
    const TypedEvents().emit(AppsFilterRating(rating: rating));
  }

  void appsFilterCategory({required String category}) {
    track('Apps Filter Category', properties: {'category': category});
  }

  void appsSortChanged({required String sortOption}) {
    track('Apps Sort Changed', properties: {'sort_option': sortOption});
  }

  void appsFilterCapability({required String capability}) {
    track('Apps Filter Capability', properties: {'capability': capability});
  }

  void appsCategoryPageOpened({required String category, required int appCount}) {
    track('Apps Category Page Opened', properties: {'category': category, 'app_count': appCount});
  }

  // ---- APP DETAIL PAGE TRACKING ----

  void appDetailViewed({
    required String appId,
    required String appName,
    String? category,
    double? rating,
    int? installs,
    bool? isInstalled,
  }) {
    track(
      'App Detail Viewed',
      properties: {
        'app_id': appId,
        'app_name': appName,
        if (category != null) 'category': category,
        if (rating != null) 'rating': rating,
        if (installs != null) 'installs': installs,
        if (isInstalled != null) 'is_installed': isInstalled,
      },
    );
  }

  void appDetailSectionViewed({required String appId, required String sectionName}) {
    track('App Detail Section Viewed', properties: {'app_id': appId, 'section_name': sectionName});
  }

  void appDetailShared({required String appId, required String appName}) {
    track('App Detail Shared', properties: {'app_id': appId, 'app_name': appName});
  }

  void appDetailReviewsOpened({required String appId, required int reviewCount}) {
    track('App Detail Reviews Opened', properties: {'app_id': appId, 'review_count': reviewCount});
  }

  void appDetailReviewAdded({required String appId, required int rating, required bool hasComment}) {
    track('App Detail Review Added', properties: {'app_id': appId, 'rating': rating, 'has_comment': hasComment});
  }

  void appDetailSettingsOpened({required String appId}) {
    track('App Detail Settings Opened', properties: {'app_id': appId});
  }

  void appDetailSubscribeClicked({required String appId, required String appName, double? price}) {
    track(
      'App Detail Subscribe Clicked',
      properties: {'app_id': appId, 'app_name': appName, if (price != null) 'price': price},
    );
  }

  void appDetailSubscriptionCancelled({required String appId, required String appName}) {
    track('App Detail Subscription Cancelled', properties: {'app_id': appId, 'app_name': appName});
  }

  void appDetailPreviewImageViewed({required String appId, required int imageIndex}) {
    track('App Detail Preview Image Viewed', properties: {'app_id': appId, 'image_index': imageIndex});
  }

  void appDetailChatClicked({required String appId, required String appName}) {
    track('App Detail Chat Clicked', properties: {'app_id': appId, 'app_name': appName});
  }

  // ---- FOLDER TRACKING ----

  void folderCreated({
    required String folderId,
    required String folderName,
    required String icon,
    required String color,
  }) {
    track(
      'Folder Created',
      properties: {'folder_id': folderId, 'folder_name': folderName, 'icon': icon, 'color': color},
    );
  }

  void folderUpdated({required String folderId, required String folderName}) {
    track('Folder Updated', properties: {'folder_id': folderId, 'folder_name': folderName});
  }

  void folderDeleted({
    required String folderId,
    required String folderName,
    required int conversationCount,
    String? moveToFolderId,
  }) {
    track(
      'Folder Deleted',
      properties: {
        'folder_id': folderId,
        'folder_name': folderName,
        'conversation_count': conversationCount,
        if (moveToFolderId != null) 'move_to_folder_id': moveToFolderId,
        'moved_conversations': moveToFolderId != null,
      },
    );
  }

  void folderSelected({String? folderId, String? folderName}) {
    track(
      'Folder Selected',
      properties: {
        if (folderId != null) 'folder_id': folderId,
        if (folderName != null) 'folder_name': folderName,
        'is_all_tab': folderId == null,
      },
    );
  }

  void folderContextMenuOpened({required String folderId, required String folderName}) {
    track('Folder Context Menu Opened', properties: {'folder_id': folderId, 'folder_name': folderName});
  }

  void createFolderButtonClicked() => const TypedEvents().emit(const CreateFolderButtonClicked());

  void conversationDetailFolderChipClicked({required String conversationId, String? currentFolderId}) {
    track(
      'Conversation Detail Folder Chip Clicked',
      properties: {
        'conversation_id': conversationId,
        if (currentFolderId != null) 'current_folder_id': currentFolderId,
        'has_folder': currentFolderId != null,
      },
    );
  }

  void conversationMovedToFolder({
    required String conversationId,
    String? fromFolderId,
    String? toFolderId,
    required String source,
  }) {
    track(
      'Conversation Moved To Folder',
      properties: {
        'conversation_id': conversationId,
        if (fromFolderId != null) 'from_folder_id': fromFolderId,
        if (toFolderId != null) 'to_folder_id': toFolderId,
        'source': source,
        'was_in_folder': fromFolderId != null,
      },
    );
  }

  void conversationVisibilityChanged({
    required String conversationId,
    required String fromVisibility,
    required String toVisibility,
  }) {
    track(
      'Conversation Visibility Changed',
      properties: {'conversation_id': conversationId, 'from_visibility': fromVisibility, 'to_visibility': toVisibility},
    );
  }

  void starredFilterToggled({required bool enabled, String? selectedFolderId}) {
    track(
      'Starred Filter Toggled',
      properties: {
        'enabled': enabled,
        if (selectedFolderId != null) 'selected_folder_id': selectedFolderId,
        'has_folder_filter': selectedFolderId != null,
      },
    );
  }

  void conversationStarToggled({
    required ServerConversation conversation,
    required bool starred,
    required String source,
  }) {
    var properties = getConversationEventProperties(conversation);
    properties['starred'] = starred;
    properties['source'] = source;
    properties['duration_seconds'] = conversation.getDurationInSeconds();

    // Get the summarized app id if available
    if (conversation.appResults.isNotEmpty) {
      var summarizedApp = conversation.appResults.firstOrNull;
      if (summarizedApp != null && summarizedApp.appId != null) {
        properties['summary_app_id'] = summarizedApp.appId!;
      }
    }

    track('Conversation Star Toggled', properties: properties);
  }

  void omiDoubleTap({required String feature}) {
    track('Omi Double Tap', properties: {'feature': feature});
  }

  // ============================================================================
  // WRAPPED 2025 TRACKING
  // ============================================================================

  void wrappedPageOpened() => const TypedEvents().emit(const WrappedPageOpened());

  void wrappedBannerClicked() => const TypedEvents().emit(const WrappedBannerClicked());

  void wrappedGenerationStarted() {
    const TypedEvents().emit(const WrappedGenerationStarted());
    startTimingEvent('Wrapped Generation Completed');
  }

  void wrappedGenerationCompleted({
    required int totalConversations,
    required int totalMinutes,
    required int daysActive,
  }) =>
      const TypedEvents().emit(
        WrappedGenerationCompleted(
          totalConversations: totalConversations,
          totalMinutes: totalMinutes,
          daysActive: daysActive,
        ),
      );

  void wrappedGenerationFailed({String? error}) {
    track('Wrapped Generation Failed', properties: {'failure_class': 'unknown'});
  }

  void wrappedCardViewed({required String cardName, required int cardIndex}) {
    track('Wrapped Card Viewed', properties: {'card_name': cardName, 'card_index': cardIndex});
  }

  void wrappedShareButtonClicked({required String cardName, required int cardIndex}) {
    track('Wrapped Share Button Clicked', properties: {'card_name': cardName, 'card_index': cardIndex});
    startTimingEvent('Wrapped Shared Successfully');
  }

  void wrappedSharedSuccessfully({required String cardName, required int cardIndex, int? fileSizeBytes}) {
    track(
      'Wrapped Shared Successfully',
      properties: {
        'card_name': cardName,
        'card_index': cardIndex,
        if (fileSizeBytes != null) 'file_size_bytes': fileSizeBytes,
        if (fileSizeBytes != null) 'file_size_kb': (fileSizeBytes / 1024).round(),
        if (fileSizeBytes != null) 'file_size_mb': (fileSizeBytes / (1024 * 1024)).toStringAsFixed(2),
      },
    );
  }

  void wrappedShareFailed({required String cardName, required int cardIndex, String? error}) {
    track(
      'Wrapped Share Failed',
      properties: {'card_name': cardName, 'card_index': cardIndex, 'failure_class': 'unknown'},
    );
  }

  // ---- DAILY SUMMARY / RECAP TRACKING ----

  void dailySummarySettingsOpened() => const TypedEvents().emit(const DailySummarySettingsOpened());

  // ============================================================================
  // Permissions
  // ============================================================================

  void permissionsSettingsOpened() => const TypedEvents().emit(const PermissionsSettingsOpened());

  void permissionChanged({required String permission, required bool granted}) {
    track('Permission Changed', properties: {'permission': permission, 'granted': granted});
  }

  void permissionsInterstitialShown() => const TypedEvents().emit(const PermissionsInterstitialShown());
  void permissionsInterstitialCompleted() => const TypedEvents().emit(const PermissionsInterstitialCompleted());

  void permissionsInterstitialSkipped() => const TypedEvents().emit(const PermissionsInterstitialSkipped());

  void dailySummaryToggled({required bool enabled}) {
    const TypedEvents().emit(DailySummaryToggled(enabled: enabled));
    setUserProperty('Daily Summary Enabled', enabled);
  }

  void dailySummaryTimeChanged({required int hour}) {
    final hour12 = hour == 0 ? 12 : (hour > 12 ? hour - 12 : hour);
    final period = hour >= 12 ? 'PM' : 'AM';
    track(
      'Daily Summary Time Changed',
      properties: {'hour_24': hour, 'hour_12': hour12, 'period': period, 'display_time': '$hour12:00 $period'},
    );
    setUserProperty('Daily Summary Hour', hour);
  }

  void dailySummaryDetailViewed({required String summaryId, required String date, String? source}) {
    track(
      'Daily Summary Detail Viewed',
      properties: {'summary_id': summaryId, 'date': date, if (source != null) 'source': source},
    );
  }

  void dailySummaryTestGenerated({required String date}) {
    track('Daily Summary Test Generated', properties: {'date': date});
  }

  void dailySummaryTestGenerationFailed({required String date, String? error}) {
    track('Daily Summary Test Generation Failed', properties: {'date': date, 'failure_class': 'unknown'});
  }

  // ============================================================================
  // Your days (Home's calendar), the phone-only alert card and the Activity log
  // ============================================================================

  /// [view]: week | month.
  void yourDaysOpened({required String view}) => track('Your Days Opened', properties: {'view': view});

  void yourDaysDayCardTapped({required bool hasRecap}) =>
      track('Your Days Day Card Tapped', properties: {'has_recap': hasRecap});

  void yourDaysRangeSelected({required int days}) => track('Your Days Range Selected', properties: {'days': days});

  /// [action]: summarize | ask | ask_week | conversations.
  void yourDaysRangeAction({required String action, required int days}) =>
      track('Your Days Range Action', properties: {'action': action, 'days': days});

  /// [outcome]: written | failed.
  void recapWrittenOnDemand({required String outcome}) =>
      track('Recap Written On Demand', properties: {'outcome': outcome});

  /// [trigger]: storage | aging | failed.
  void phoneOnlyAlertShown({required String trigger}) =>
      track('Phone Only Alert Shown', properties: {'trigger': trigger});

  void phoneOnlyAlertTapped({required String trigger}) =>
      track('Phone Only Alert Tapped', properties: {'trigger': trigger});

  /// [via]: swipe (old audio only) | remind (Remind Me in 3 Days).
  void phoneOnlyAlertDismissed({required String trigger, required String via}) =>
      track('Phone Only Alert Dismissed', properties: {'trigger': trigger, 'via': via});

  /// A save of phone-only audio reached the share sheet. [source]: row | all. [skipped]: unreadable files left out.
  void phoneOnlyAudioSaved({required int count, required String source, int skipped = 0}) =>
      track('Phone Only Audio Saved', properties: {'count': count, 'source': source, 'skipped': skipped});

  /// [source]: settings | home_toast | day_page.
  void activityLogOpened({required String source}) => track('Activity Log Opened', properties: {'source': source});

  void recapTabOpened() => const TypedEvents().emit(const RecapTabOpened());

  void recapSummaryCardClicked({required String summaryId, required String date, required int cardIndex}) {
    track('Recap Summary Card Clicked', properties: {'summary_id': summaryId, 'date': date, 'card_index': cardIndex});
  }

  void dailySummaryNotificationReceived({required String summaryId, required String date}) {
    track('Daily Summary Notification Received', properties: {'summary_id': summaryId, 'date': date});
  }

  void dailySummaryNotificationOpened({required String summaryId, required String date}) {
    track('Daily Summary Notification Opened', properties: {'summary_id': summaryId, 'date': date});
  }

  void dailySummaryShared({required String summaryId, required String date}) {
    track('Daily Summary Shared', properties: {'summary_id': summaryId, 'date': date});
  }

  void dailySummaryConversationClicked({
    required String summaryId,
    required String conversationId,
    required String source,
  }) {
    track(
      'Daily Summary Conversation Clicked',
      properties: {'summary_id': summaryId, 'conversation_id': conversationId, 'source': source},
    );
  }

  void dailySummarySectionViewed({required String summaryId, required String sectionName}) {
    track('Daily Summary Section Viewed', properties: {'summary_id': summaryId, 'section_name': sectionName});
  }

  /// Recap deletion. ``source`` distinguishes the entry point so we can tell if
  /// users prefer the swipe gesture on the list vs the menu on the detail page.
  void dailySummaryDeleted({required String summaryId, required String date, required String source}) {
    track('Daily Summary Deleted', properties: {'summary_id': summaryId, 'date': date, 'source': source});
  }

  void dailySummaryDeleteFailed({required String summaryId, required String date, required String source}) {
    track('Daily Summary Delete Failed', properties: {'summary_id': summaryId, 'date': date, 'source': source});
  }

  // ---- ANNOUNCEMENT TRACKING ----

  void announcementShown({required String announcementId, required String type, String? trigger, int? priority}) {
    track(
      'Announcement Shown',
      properties: {
        'announcement_id': announcementId,
        'type': type,
        if (trigger != null) 'trigger': trigger,
        if (priority != null) 'priority': priority,
      },
    );
  }

  void announcementDismissed({required String announcementId, required String type, required bool ctaClicked}) {
    track(
      'Announcement Dismissed',
      properties: {'announcement_id': announcementId, 'type': type, 'cta_clicked': ctaClicked},
    );
  }

  void changelogShown({required int changelogCount, required String fromVersion, required String toVersion}) {
    track(
      'Changelog Shown',
      properties: {'changelog_count': changelogCount, 'from_version': fromVersion, 'to_version': toVersion},
    );
  }

  void changelogDismissed({required int changelogCount}) {
    const TypedEvents().emit(ChangelogDismissed(changelogCount: changelogCount));
  }

  void whatsNewOpened() => const TypedEvents().emit(const WhatsNewOpened());

  // ---- GOALS TRACKING ----

  void goalAddButtonTapped({required String source}) {
    track('Goal Add Button Tapped', properties: {'source': source});
  }

  void goalCreated({
    required String goalId,
    required int titleLength,
    required double targetValue,
    required String source,
  }) {
    track(
      'Goal Created',
      properties: {'goal_id': goalId, 'title_length': titleLength, 'target_value': targetValue, 'source': source},
    );
  }

  void goalUpdated({required String goalId, required String source}) {
    track('Goal Updated', properties: {'goal_id': goalId, 'source': source});
  }

  void goalDeleted({required String goalId, required String source, required String method}) {
    track('Goal Deleted', properties: {'goal_id': goalId, 'source': source, 'method': method});
  }

  void goalItemTappedForEdit({required String goalId, required String source}) {
    track('Goal Item Tapped For Edit', properties: {'goal_id': goalId, 'source': source});
  }

  void goalEmojiSelected({required String emoji}) {
    track('Goal Emoji Selected', properties: {'emoji': emoji});
  }

  void goalProgressChanged({
    required String goalId,
    required double oldValue,
    required double newValue,
    required double targetValue,
  }) {
    track(
      'Goal Progress Changed',
      properties: {
        'goal_id': goalId,
        'old_value': oldValue,
        'new_value': newValue,
        'target_value': targetValue,
        'progress_percentage': targetValue > 0 ? (newValue / targetValue * 100).round() : 0,
      },
    );
  }

  void taskDraggedToGoal({required String taskId, required String goalId}) {
    track('Task Dragged To Goal', properties: {'task_id': taskId, 'goal_id': goalId});
  }

  void dailyScoreCtaTapped({required String ctaType}) {
    track('Daily Score CTA Tapped', properties: {'cta_type': ctaType});
  }

  void dailyScoreHelpTapped() => const TypedEvents().emit(const DailyScoreHelpTapped());

  // ---- INTEGRATIONS PAGE TRACKING ----

  void integrationsPageOpened() => const TypedEvents().emit(const IntegrationsPageOpened());

  void integrationConnectAttempted({required String integrationName}) {
    track('Integration Connect Attempted', properties: {'integration_name': integrationName});
  }

  void integrationConnectSucceeded({required String integrationName}) {
    track('Integration Connect Succeeded', properties: {'integration_name': integrationName});
  }

  void integrationConnectFailed({required String integrationName}) {
    track('Integration Connect Failed', properties: {'integration_name': integrationName});
  }

  void integrationDisconnected({required String integrationName}) {
    track('Integration Disconnected', properties: {'integration_name': integrationName});
  }

  void paymentsPageOpened() => const TypedEvents().emit(const PaymentsPageOpened());

  void paymentMethodSelected({required String methodName}) {
    track('Payment Method Selected', properties: {'method_name': methodName});
  }

  void connectDevicePageOpened() => const TypedEvents().emit(const ConnectDevicePageOpened());
  void getOmiDeviceClicked({required GetOmiDeviceClickedSource source}) =>
      const TypedEvents().emit(GetOmiDeviceClicked(source: source));

  void connectionGuideOpened() => const TypedEvents().emit(const ConnectionGuideOpened());

  void connectionGuideDeviceTapped(String deviceId) =>
      track('Connection Guide Device Tapped', properties: {'device_id': deviceId});

  void connectionGuideDismissed(String deviceId) =>
      track('Connection Guide Dismissed', properties: {'device_id': deviceId});

  void connectionGuideReportIssue(String deviceId) =>
      track('Connection Guide Report Issue', properties: {'device_id': deviceId});

  void dataPrivacyPageOpened() => const TypedEvents().emit(const DataPrivacyPageOpened());

  void aiAppGeneratorPageOpened() => const TypedEvents().emit(const AiAppGeneratorPageOpened());

  void aiAppGeneratorPromptSubmitted({required int promptLength}) {
    const TypedEvents().emit(AiAppGeneratorPromptSubmitted(promptLength: promptLength));
  }

  void aiAppGeneratorAppGenerated({required bool success}) {
    const TypedEvents().emit(AiAppGeneratorAppGenerated(success: success));
  }

  void importHistoryPageOpened() => const TypedEvents().emit(const ImportHistoryPageOpened());

  void importStarted({required String source}) {
    track('Import Started', properties: {'source': source});
  }

  void notificationFrequencyChanged({required int oldFrequency, required int newFrequency}) {
    const TypedEvents().emit(NotificationFrequencyChanged(oldFrequency: oldFrequency, newFrequency: newFrequency));
  }

  static Object? _coerceProperty(dynamic value) {
    if (value == null) return null;
    if (value is bool || value is num || value is String) return value;
    if (value is List) {
      return value.map(_coerceProperty).where((e) => e != null).cast<Object>().toList();
    }
    if (value is Map) {
      final out = <String, Object>{};
      value.forEach((k, v) {
        final coerced = _coerceProperty(v);
        if (coerced != null) out[k.toString()] = coerced;
      });
      return out;
    }
    return value.toString();
  }

  static String get _mobilePlatformName {
    if (PlatformService.isIOS) return 'ios';
    if (PlatformService.isAndroid) return 'android';
    return 'unknown';
  }

  static Future<void> _loadGlobalEventProperties({required Duration timeout}) async {
    var version = 'unknown';
    var build = 'unknown';
    try {
      final packageInfo = await PackageInfo.fromPlatform().timeout(timeout);
      if (packageInfo.version.isNotEmpty) version = packageInfo.version;
      if (packageInfo.buildNumber.isNotEmpty) build = packageInfo.buildNumber;
      _clientAppNamespace = packageInfo.packageName;
    } catch (_) {}
    _globalEventProperties = {'app_platform': _mobilePlatformName, 'app_version': version, 'app_build': build};
  }

  static Map<String, dynamic> _searchProperties({required String query, required String surface, int? resultsCount}) {
    final trimmedQuery = query.trim();
    final properties = <String, dynamic>{
      'query_length': query.length,
      'query_word_count': trimmedQuery.isEmpty ? 0 : trimmedQuery.split(RegExp(r'\s+')).length,
      'search_surface': surface,
    };
    if (resultsCount != null) properties['results_count'] = resultsCount;
    return properties;
  }
}

T _closedEnum<T>(Iterable<T> values, String? raw, T fallback, String Function(T value) wire) {
  final normalized = raw?.trim() ?? '';
  for (final value in values) {
    if (wire(value) == normalized) return value;
  }
  return fallback;
}

String _planWire(String? raw) {
  switch (raw?.trim()) {
    case 'free':
      return 'basic';
    case 'pro':
      return 'unknown';
    default:
      return raw?.trim() ?? '';
  }
}

String _intervalWire(String? raw) {
  switch (raw?.trim().toLowerCase()) {
    case 'month':
    case 'monthly':
      return 'month';
    case 'year':
    case 'yearly':
    case 'annual':
      return 'year';
    default:
      return raw?.trim().toLowerCase() ?? '';
  }
}

String _cancelReasonWire(String? raw) {
  final trimmed = raw?.trim() ?? '';
  return trimmed.isEmpty ? 'none' : trimmed;
}

class _QueuedAnalyticsEvent {
  const _QueuedAnalyticsEvent({
    required this.eventName,
    required this.properties,
    required this.eventId,
    required this.occurredAt,
    required this.identityEpoch,
    this.attempts = 0,
    this.ownedKeys = const {},
  });
  final Set<String> ownedKeys;
  final String eventName;
  final Map<String, Object> properties;
  final String eventId;
  final DateTime occurredAt;
  final int identityEpoch;
  final int attempts;
  _QueuedAnalyticsEvent nextAttempt() => _QueuedAnalyticsEvent(
        eventName: eventName,
        properties: properties,
        ownedKeys: ownedKeys,
        eventId: eventId,
        occurredAt: occurredAt,
        identityEpoch: identityEpoch,
        attempts: attempts + 1,
      );
}
