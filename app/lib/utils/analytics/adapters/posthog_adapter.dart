import 'dart:async';
import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:posthog_flutter/posthog_flutter.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/session_replay.dart';
import 'package:omi/utils/platform/platform_service.dart';

/// One flag answered by Omi's own flag store (`GET /v1/flags`).
typedef OmiFlag = ({bool enabled, String? variant, String? payloadJson});

/// Account-local flag reads without SDK initialization, identity or exposure tracking.
class OmiFlagReader implements AnalyticsResolvedFlagAdapter, AnalyticsFeatureFlagAdapter, AnalyticsBooleanFlagAdapter {
  OmiFlagReader({this.omiFlags});

  int _identityGeneration = 0;

  /// Omi is the only flag authority. A failed refresh keeps this account's last
  /// answer; a missing key is unknown and each caller applies its own default.
  final Future<Map<String, OmiFlag>?> Function()? omiFlags;
  Map<String, OmiFlag> _omi = const {};

  void _didRefresh(Map<String, OmiFlag> flags) {}

  bool? cachedBoolean(String key) {
    final flag = _omi[key];
    return flag?.variant == null ? flag?.enabled : null;
  }

  @override
  bool isBooleanFeatureEnabledCached(String key) {
    final omi = _omi[key];
    if (omi != null) return omi.enabled && omi.variant == null;
    return false;
  }

  @override
  Future<bool> isBooleanFeatureEnabled(String key) async {
    final omi = _omi[key];
    if (omi != null) return omi.enabled && omi.variant == null;
    return false;
  }

  @override
  Future<bool?> resolvedFeatureEnabled(String key) async => _omi[key]?.enabled;

  @override
  Future<bool> isFeatureEnabled(String key) async => _omi[key]?.enabled ?? false;

  @override
  Future<String?> getFeatureFlagVariant(String key) async {
    final omi = _omi[key];
    return omi?.enabled == true ? omi?.variant : null;
  }

  /// Refreshes only Omi's store. Analytics capture and identity stay in PostHog.
  @override
  Future<bool> reloadFeatureFlags() => _reloadOmiFlags();

  /// A failed or superseded fetch keeps the previous Omi answer for this identity.
  Future<bool> _reloadOmiFlags() async {
    final fetch = omiFlags;
    if (fetch == null) return false;
    final generation = _identityGeneration;
    try {
      final flags = await fetch();
      if (flags == null || generation != _identityGeneration) return false;
      _omi = Map.unmodifiable(flags);
      _didRefresh(_omi);
      return true;
    } catch (_) {
      return false;
    }
  }

  @override
  Future<Object?> getFeatureFlagPayload(String key) async {
    final omi = _omi[key];
    if (omi != null) {
      final raw = omi.payloadJson;
      if (!omi.enabled || raw == null) return null;
      try {
        return jsonDecode(raw);
      } on FormatException {
        return raw;
      }
    }
    return null;
  }
}

class PostHogAnalyticsAdapter extends OmiFlagReader
    implements AnalyticsAdapter, AnalyticsDeliveryAdapter, AnalyticsIdentityAdapter {
  PostHogAnalyticsAdapter({
    required this.apiKey,
    this.host = 'https://us.i.posthog.com',
    // SDK default is `true`; we track lifecycle ourselves at meaningful boundaries.
    this.captureLifecycleEvents = false,
    this.debug = false,
    super.omiFlags,
    this.exposedFlags = const {},
    DateTime Function()? clock,
    MethodChannel? installReferrerChannel,
  })  : _clock = clock ?? DateTime.now,
        _installReferrer = installReferrerChannel ??
            (PlatformService.isAndroid ? const MethodChannel('com.omi/install_referrer') : null);

  MethodChannel? _installReferrer;
  Map<String, String>? _installFields;

  final DateTime Function() _clock;

  /// The distinct id this process last sent a `$identify` for. A bare identify for the same id adds
  /// a billed event and changes nothing, so it is skipped (SCA-3665). Cleared on reset and disable.
  String? _lastIdentifiedUserId;

  /// SCA-3665: per-process cap on debug-named events reaching PostHog, so a retry loop in a new
  /// build cannot ship thousands of rows per device. Runs after the manager mirrored the event to
  /// the client collector, which still sees every event. Product events and identify are never capped.
  static const debugEventHourlyCap = 20;
  static const debugEventDailyCap = 100;
  // Same tokens as DEBUG_TOKENS in scripts/check_posthog_config.py.
  static const _debugTokens = {
    'failed', 'error', 'health', 'wedge', 'stuck', 'diagnostic', 'retry', //
    'throttled', '401', 'observation', 'coverage', 'fallback',
  };
  static final _tokenSplit = RegExp(r'[^a-z0-9]+');
  final Map<String, List<int>> _debugCounts = {}; // name -> [utc hour, count, utc day, count]

  static bool isDebugEventName(String eventName) =>
      eventName.toLowerCase().split(_tokenSplit).any(_debugTokens.contains);

  // Upload retries can swamp the debugging sample. Preserve separate evidence for
  // each failure class and closed server code, inside the existing absolute caps.
  final Map<(Object?, Object?), int> _uploadFailures = {};
  int? _uploadDay;

  bool _debugCapReached(String eventName, Map<String, Object>? properties) {
    if (!isDebugEventName(eventName)) return false;
    final hour = _clock().toUtc().millisecondsSinceEpoch ~/ Duration.millisecondsPerHour;
    final day = hour ~/ 24;
    final counts = _debugCounts.putIfAbsent(eventName, () => [hour, 0, day, 0]);
    if (counts[0] != hour) counts.setAll(0, [hour, 0]);
    if (counts[2] != day) counts.setAll(2, [day, 0]);
    if (counts[1] >= debugEventHourlyCap || counts[3] >= debugEventDailyCap) return true;
    if (eventName == 'Recording Upload Failed') {
      if (_uploadDay != day) {
        _uploadDay = day;
        _uploadFailures.clear();
      }
      final key = (properties?['failure_class'], properties?['server_code']);
      final seen = _uploadFailures[key] ?? 0;
      if (seen >= 5) return true;
      _uploadFailures[key] = seen + 1;
    }
    counts[1]++;
    counts[3]++;
    return false;
  }

  /// Flag keys whose answer rides on every event as `$feature/<key>`, the property PostHog attaches
  /// for its own flags. Omi's store answers these flags, so PostHog never learns who has one on;
  /// with it a product metric can be compared between the accounts a rollout admits and the rest.
  /// A super property adds no event, so it costs nothing at ingestion. Only listed keys are stamped.
  final Set<String> exposedFlags;

  // Compare inside the SDK queue so overlapping refreshes see the last
  // write. Absent means unknown (including values persisted across launches),
  // while null means we already removed this key.
  final _exposures = <String, Object?>{};

  void _stampExposure(Map<String, OmiFlag> flags, {bool clearIdentity = false}) {
    if (!_initialized) return;
    for (final key in exposedFlags) {
      final flag = flags[key];
      final property = '\$feature/$key';
      final value = flag == null ? null : (flag.enabled ? (flag.variant ?? true) : false);
      _background(() async {
        if (!clearIdentity && _exposures.containsKey(property) && _exposures[property] == value) return;
        if (value == null) {
          await Posthog().unregister(property);
        } else {
          await Posthog().register(property, value);
        }
        _exposures[property] = value;
      });
    }
  }

  /// Bumped on every identity change; a reload commits its answer only if the generation it started
  /// in is still current, so a slow response for account A cannot land after B took over.
  String? _flagIdentity;

  void _identityChanged(String? identity, {bool reset = false}) {
    if (!reset && identity == _flagIdentity) return;
    _debugCounts.clear();
    _uploadFailures.clear();
    _installFields = null;
    _flagIdentity = identity;
    _identityGeneration++;
    _omi = const {};
    // The next account's answers are not known yet: its events must not carry this account's.
    _stampExposure(const {}, clearIdentity: true);
  }

  // Pinned by posthog_adapter_flags_test against pubspec.lock on dependency upgrades.
  static const flutterSdkVersion = '5.28.0';

  final String apiKey;
  final String host;
  final bool captureLifecycleEvents;
  final bool debug;

  bool _initialized = false;
  Timer? _targetExpiry;
  Future<void> _operations = Future<void>.value();

  Future<void> _serialize(Future<void> Function() operation) {
    final next = _operations.then((_) => operation());
    _operations = next.catchError((Object _) {});
    return next;
  }

  void _background(Future<void> Function() operation) {
    unawaited(_serialize(operation).catchError((Object _) {}));
  }

  @override
  bool get isInitialized => _initialized;

  @override
  Future<void> init() async {
    if (_initialized) return;
    final config = PostHogConfig(apiKey);
    config.host = host;
    final preferences = await SharedPreferences.getInstance();
    config.optOut = !(preferences.getBool('product_analytics_enabled') ?? true);
    if (config.optOut) _installReferrer = null;
    // The native background queue runs capture before take, even for a fast sign-in.
    unawaited(_installReferrer?.invokeMethod<void>('capture').catchError((Object _) {}));
    config.captureApplicationLifecycleEvents = captureLifecycleEvents;
    config.debug = debug;
    config.sendFeatureFlagEvents = false;
    config.preloadFeatureFlags = false;
    // Omi has no PosthogObserver / survey surface; keep native survey UI off too.
    config.surveys = false;
    SessionReplay.configure(config);
    // Own native transport before the Flutter bridge initializes. Native setup is
    // idempotent; the bridge still initializes Dart replay and event callbacks.
    // preloadFeatureFlags alone does not suppress identify/reset SDK requests.
    if (PlatformService.isMobile) {
      await const MethodChannel('com.omi/posthog_setup').invokeMethod<void>('setup', {
        'projectToken': apiKey,
        'sdkVersion': flutterSdkVersion,
        'host': host,
        'captureApplicationLifecycleEvents': captureLifecycleEvents,
        'optOut': config.optOut,
        'debug': debug,
      });
    }
    await Posthog().setup(config);
    // The SDK persists super properties across launches. Earlier builds
    // could save rendered on-screen text in these keys, so start every launch
    // without them; the next code-defined page name sets `screen` again.
    for (final key in _interactionContextKeys) {
      await _serialize(() => Posthog().unregister(key)).catchError((Object _) {});
    }
    // Experiment arms from the last launch: a launch that keeps the SDK identity (see
    // settleIdentity) must start without them, as one that reset it did. Builds predating
    // this ledger could leave unrecorded `$feature/*` super properties in the SDK, so
    // force one reset on the first launch after upgrade before activating the skip.
    if (preferences.containsKey(_featureSuperKeysPref)) {
      for (final key in preferences.getStringList(_featureSuperKeysPref) ?? const <String>[]) {
        await _serialize(() => Posthog().unregister(key)).catchError((Object _) {});
      }
      await preferences.setStringList(_featureSuperKeysPref, const <String>[]);
      _needsLegacySuperPropReset = false;
    } else {
      _needsLegacySuperPropReset = true;
    }
    _initialized = true;
  }

  /// Super properties set only by [setInteractionContext].
  static const _interactionContextKeys = [r'$screen_name', 'screen', 'target'];

  /// `$feature/<key>` super properties registered this launch, cleared at the next [init].
  static const _featureSuperKeysPref = 'posthog_feature_super_keys';

  /// True on the first launch after upgrading from a build without [_featureSuperKeysPref],
  /// ensuring one reset clears any unrecorded legacy `$feature/*` super properties.
  bool _needsLegacySuperPropReset = false;

  // Run only in the SDK queue. Auth and app startup never await Play.
  Future<void> _identify(String userId, [Map<String, Object>? properties]) async {
    final channel = _installReferrer;
    _installReferrer = null;
    Map<String, String>? once;
    if (channel != null) {
      final generation = _identityGeneration;
      try {
        final fields = await channel.invokeMapMethod<String, String>('take').timeout(const Duration(seconds: 2));
        if (fields != null && fields.isNotEmpty) once = fields;
      } catch (_) {
        // Play may be unavailable or the running binary may predate the channel.
      }
      if (generation != _identityGeneration || userId != _flagIdentity) return;
      _installFields = once;
    }
    await Posthog().identify(userId: userId, userProperties: properties, userPropertiesSetOnce: once);
  }

  // Normalize before the manager's per-account cache and for direct SDK adapter callers.
  static Map<String, Object> personProperties(Map<String, Object> properties) {
    final email = properties[r'$email'];
    if (email is! String || email.trim().isEmpty || properties.containsKey('email')) return properties;
    return {...properties, 'email': email};
  }

  @override
  void identify({required String userId, Map<String, Object>? userProperties}) {
    _identityChanged(userId);
    if (!_initialized) return;
    if (userProperties == null || userProperties.isEmpty) {
      if (userId == _lastIdentifiedUserId) return;
      _lastIdentifiedUserId = userId;
      _background(() => _identify(userId));
    } else {
      _lastIdentifiedUserId = userId;
      _background(() => _identify(userId, personProperties(userProperties)));
    }
  }

  @override
  void alias({required String newUserId}) {
    if (!_initialized) return;
    _background(() => Posthog().alias(alias: newUserId));
  }

  @override
  void track({required String eventName, Map<String, Object>? properties}) {
    if (!_initialized || _debugCapReached(eventName, properties)) return;
    final masked = _captureProperties(properties);
    _background(() => Posthog().capture(eventName: eventName, properties: _stampAttribution(eventName, masked)));
  }

  @override
  Future<void> deliver({required String eventName, required Map<String, Object> properties}) {
    if (!_initialized) return Future.error(StateError('Analytics SDK not ready'));
    // A capped debug event is sampled away, not a delivery failure.
    if (_debugCapReached(eventName, properties)) return Future<void>.value();
    final masked = _captureProperties(properties);
    return _serialize(() => Posthog().capture(eventName: eventName, properties: _stampAttribution(eventName, masked)));
  }

  /// SDK-boundary attribution stamping. Churn/retention analysis needs a
  /// `platform` field and a `trigger` classification (user/background/system)
  /// on every event reaching PostHog. These carry no user content, so they are
  /// attached here — after the manager's privacy masking — rather than inside
  /// the governed typed-emission boundary (C7 pins that payload exactly).
  Map<String, Object> _stampAttribution(String eventName, Map<String, Object> properties) {
    final stamped = {...properties, if (eventName == 'Account Created') ...?_installFields};
    stamped['platform'] ??= _platformName;
    final explicit = stamped['trigger'];
    if (explicit is String && explicit.isNotEmpty) return stamped;
    stamped['trigger'] = _nonUserTriggerByEvent[eventName] ?? 'user';
    return stamped;
  }

  static const Map<String, String> _nonUserTriggerByEvent = {
    'Mobile Background Resource Session': 'background',
    'Mobile Background Observation Interrupted': 'background',
    'Mobile Telemetry Health': 'background',
    'Mobile Render Observation': 'background',
    'App Startup Timing': 'system',
    'On Device Capability Observed': 'system',
    'desktop_health_event': 'system',
    'fallback_triggered': 'system',
    'authenticated_request_401': 'system',
    'auth_token_refresh_failed': 'system',
    'Notification Sent': 'system',
    'Notification Dismissed': 'system',
    'Notification Settings Checked': 'system',
    'Update Available': 'system',
    'Update Check Started': 'system',
    'Update Check Completed': 'system',
    'Update Check Failed': 'system',
    'Update Install Started': 'system',
    'Update Installed': 'system',
  };

  static String get _platformName {
    if (PlatformService.isIOS) return 'ios';
    if (PlatformService.isAndroid) return 'android';
    return 'unknown';
  }

  Map<String, Object> _captureProperties(Map<String, Object>? properties) => {...?properties};

  @override
  void _didRefresh(Map<String, OmiFlag> flags) => _stampExposure(flags);

  @override
  Future<String> settleIdentity(String? identity, {required bool reset}) async {
    _identityChanged(identity, reset: reset);
    String? distinctId;
    await _serialize(() async {
      // SCA-5516: the manager asks for a reset on the first bind of every launch. When the SDK
      // already holds this account, reset() mints a new anonymous id and the identify after it a
      // billed `$identify` on every cold start, to arrive back at the same identity. Keep it
      // once the `$feature/*` super-property ledger has been initialized by a post-upgrade reset.
      final sameAccount =
          reset && !_needsLegacySuperPropReset && identity != null && await Posthog().getDistinctId() == identity;
      if (sameAccount) {
        _lastIdentifiedUserId = identity;
      } else if (reset) {
        await Posthog().reset();
        _lastIdentifiedUserId = null;
        if (_needsLegacySuperPropReset) {
          _needsLegacySuperPropReset = false;
          await _activateFeatureSuperKeysLedger();
        }
      }
      if (identity != null && identity != _lastIdentifiedUserId) {
        await _identify(identity);
        _lastIdentifiedUserId = identity;
      }
      distinctId = await Posthog().getDistinctId();
    });
    if (distinctId == null || distinctId!.isEmpty) throw StateError('Analytics identity unavailable');
    return distinctId!;
  }

  @override
  void registerSuperProperties(Map<String, Object> properties) {
    if (!_initialized) return;
    final features = properties.keys.where((k) => k.startsWith(r'$feature/')).toList();
    if (features.isNotEmpty) {
      // Write-ahead ledger: persist `$feature/*` keys before calling SDK register()
      // so a crash between registration and persistence can never leave an untracked key.
      _background(() async {
        final persisted = await _rememberFeatureSuperKeys(features);
        for (final entry in properties.entries) {
          if (!persisted && entry.key.startsWith(r'$feature/')) continue;
          // An explicit experiment arm can overwrite an exposed Omi flag.
          await Posthog().register(entry.key, entry.value);
          if (_exposures.containsKey(entry.key)) _exposures[entry.key] = entry.value;
        }
      });
      return;
    }
    for (final entry in properties.entries) {
      _background(() => Posthog().register(entry.key, entry.value));
    }
  }

  Future<void> _activateFeatureSuperKeysLedger() async {
    try {
      final preferences = await SharedPreferences.getInstance();
      if (!preferences.containsKey(_featureSuperKeysPref)) {
        await preferences.setStringList(_featureSuperKeysPref, const <String>[]);
      }
    } catch (_) {}
  }

  Future<bool> _rememberFeatureSuperKeys(Iterable<String> keys) async {
    try {
      final preferences = await SharedPreferences.getInstance();
      final saved = {...?preferences.getStringList(_featureSuperKeysPref), ...keys};
      return await preferences.setStringList(_featureSuperKeysPref, saved.toList());
    } catch (_) {
      return false;
    }
  }

  @override
  void setInteractionContext({String? screenName, required String target}) {
    if (!_initialized) return;

    // Native iOS rage-click capture runs before Flutter receives the current
    // pointer. Registering every pointer's context means a qualifying third
    // tap inherits the matching context recorded by the first two taps.
    if (screenName != null && screenName.isNotEmpty) {
      _background(() => Posthog().register(r'$screen_name', screenName));
      _background(() => Posthog().register('screen', screenName));
    }
    _background(() => Posthog().register('target', target));
    _targetExpiry?.cancel();
    _targetExpiry = Timer(const Duration(seconds: 2), () {
      if (_initialized) _background(() => Posthog().unregister('target'));
    });
  }

  @override
  void enable() {
    if (!_initialized) return;
    _background(() => Posthog().enable());
  }

  @override
  void disable() {
    _debugCounts.clear();
    _uploadFailures.clear();
    _identityGeneration++;
    _installFields = null;
    unawaited(_installReferrer?.invokeMethod<Object?>('take').catchError((Object _) => null));
    _installReferrer = null;
    _lastIdentifiedUserId = null;
    if (!_initialized) return;
    _background(() => Posthog().disable());
  }

  @override
  void reset() {
    _identityChanged(null, reset: true);
    _lastIdentifiedUserId = null;
    if (!_initialized) return;
    _targetExpiry?.cancel();
    _targetExpiry = null;
    _background(() => Posthog().reset());
  }
}
