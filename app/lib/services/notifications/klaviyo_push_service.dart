// Owns production-only Klaviyo mobile push SDK initialization, profile
// identification, platform-native push token sync (iOS APNs hex / Android FCM),
// and sign-out profile reset. Upholds Omi's prod-flavor and session-generation
// fences so dev builds, qualification runs, and signed-out sessions never write
// tokens or leak identity across accounts.

import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:klaviyo_flutter_sdk/klaviyo_flutter_sdk.dart';

import 'package:omi/env/outbound_policy.dart';
import 'package:omi/env/env.dart';
import 'package:omi/env/physical_qualification.dart';
import 'package:omi/utils/logger.dart';

/// Platform seam for [KlaviyoPushService] so unit tests remain hermetic.
abstract class KlaviyoSdkAdapter {
  Future<void> setLoggingEnabled(bool enabled);
  Future<void> initialize(String apiKey);
  Future<void> setProfile({
    required String externalId,
    String? email,
    String? firstName,
    String? lastName,
  });
  Future<void> setPushToken(String token);
  Future<void> resetProfile();
}

class _LiveKlaviyoSdkAdapter implements KlaviyoSdkAdapter {
  KlaviyoSDK get _sdk => KlaviyoSDK();

  @override
  Future<void> setLoggingEnabled(bool enabled) => _sdk.setLoggingEnabled(enabled);

  @override
  Future<void> initialize(String apiKey) => _sdk.initialize(apiKey: apiKey);

  @override
  Future<void> setProfile({
    required String externalId,
    String? email,
    String? firstName,
    String? lastName,
  }) {
    return _sdk.setProfile(
      KlaviyoProfile(
        externalId: externalId,
        email: email,
        firstName: firstName,
        lastName: lastName,
      ),
    );
  }

  @override
  Future<void> setPushToken(String token) => _sdk.setPushToken(token);

  @override
  Future<void> resetProfile() => _sdk.resetProfile();
}

/// Normalized identity and token for one sync, kept so a failed attempt can retry.
class _SyncRequest {
  const _SyncRequest({
    required this.uid,
    this.email,
    this.firstName,
    this.lastName,
    required this.pushToken,
  });

  final String uid;
  final String? email;
  final String? firstName;
  final String? lastName;
  final String pushToken;
}

/// Manages Klaviyo push notification registration for Omi mobile (iOS APNs & Android FCM).
///
/// Active only on iOS/Android production builds when [Env.klaviyoPublicApiKey] is
/// configured and [PhysicalQualification] is disabled. Identity and push-token writes
/// are gated behind Omi's session fence in `_FCMNotificationService`, and sign-out /
/// account switches reset the Klaviyo profile so tokens never leak across users.
class KlaviyoPushService {
  static final KlaviyoPushService _instance = KlaviyoPushService._internal();
  static KlaviyoPushService get instance => _instance;

  KlaviyoPushService._internal()
      : _adapter = _LiveKlaviyoSdkAdapter(),
        _isMobilePlatform = _defaultIsMobilePlatform,
        _apiKeyProvider = (() => Env.klaviyoPublicApiKey),
        _isPhysicalQualificationEnabled = (() => PhysicalQualification.enabled),
        _isThirdPartyAllowed = (() => OutboundPolicy.thirdPartyServicesAllowed),
        _retryDelays = _defaultRetryDelays;

  @visibleForTesting
  KlaviyoPushService.forTesting({
    required KlaviyoSdkAdapter adapter,
    bool Function()? isMobilePlatform,
    String? Function()? apiKeyProvider,
    bool Function()? isPhysicalQualificationEnabled,
    bool Function()? isThirdPartyAllowed,
    List<Duration> retryDelays = const [],
  })  : _adapter = adapter,
        _isMobilePlatform = isMobilePlatform ?? (() => true),
        _apiKeyProvider = apiKeyProvider ?? (() => 'UF3yF8'),
        _isPhysicalQualificationEnabled = isPhysicalQualificationEnabled ?? (() => false),
        _isThirdPartyAllowed = isThirdPartyAllowed ?? (() => true),
        _retryDelays = retryDelays;

  final KlaviyoSdkAdapter _adapter;
  final bool Function() _isMobilePlatform;
  final String? Function() _apiKeyProvider;
  final bool Function() _isPhysicalQualificationEnabled;
  // Klaviyo is one of Omi's vendors: it runs only on Omi's data plane (see OutboundPolicy).
  final bool Function() _isThirdPartyAllowed;

  bool _initialized = false;
  Future<void>? _initializing;
  String? _lastProfileKey;
  String? _lastUid;
  String? _lastPushToken;

  // Bumped on every session reset. Work captured under an older generation is
  // stale: it must not write, and must not schedule retries.
  int _generation = 0;
  // Tail of the serialized SDK write queue, so a reset never interleaves with a
  // profile or token write for the previous account.
  Future<void> _writes = Future.value();
  int _retryIndex = 0;
  Timer? _retryTimer;
  final List<Duration> _retryDelays;
  static const List<Duration> _defaultRetryDelays = [
    Duration(seconds: 5),
    Duration(seconds: 30),
    Duration(minutes: 2),
    Duration(minutes: 10),
  ];

  static bool _defaultIsMobilePlatform() => !kIsWeb && (Platform.isIOS || Platform.isAndroid);

  bool get isEnabled {
    if (_isPhysicalQualificationEnabled()) return false;
    if (!_isThirdPartyAllowed()) return false;
    if (!_isMobilePlatform()) return false;
    final apiKey = _apiKeyProvider()?.trim();
    return apiKey != null && apiKey.isNotEmpty;
  }

  @visibleForTesting
  bool get isInitialized => _initialized;

  Future<void> initialize() {
    if (!isEnabled || _initialized) return Future.value();
    final pending = _initializing;
    if (pending != null) return pending;

    final apiKey = _apiKeyProvider()!.trim();
    final work = () async {
      try {
        await _adapter.setLoggingEnabled(kDebugMode);
        await _adapter.initialize(apiKey);
        _initialized = true;
      } catch (error) {
        Logger.debug('Klaviyo SDK initialization deferred: ${error.runtimeType}');
      }
    }();
    _initializing = work;
    return work.whenComplete(() {
      if (identical(_initializing, work)) _initializing = null;
    });
  }

  /// Associates the authenticated Omi user profile with their platform-native push
  /// token (raw APNs hex token on iOS; FCM token on Android). A failed write is
  /// retried here on a bounded backoff, independent of Omi's FCM token dedup, and
  /// any session reset cancels the pending work.
  Future<void> syncIdentityAndPushToken({
    required String uid,
    String? email,
    String? name,
    required String pushToken,
  }) async {
    final trimmedUid = uid.trim();
    final trimmedToken = pushToken.trim();
    if (!isEnabled || trimmedUid.isEmpty || trimmedToken.isEmpty) return;

    final trimmedEmail = email?.trim();
    final normalizedEmail = (trimmedEmail != null && trimmedEmail.isNotEmpty) ? trimmedEmail : null;
    final (firstName, lastName) = _splitName(name);

    _retryTimer?.cancel();
    _retryTimer = null;
    _retryIndex = 0;
    await _sync(_SyncRequest(
      uid: trimmedUid,
      email: normalizedEmail,
      firstName: firstName,
      lastName: lastName,
      pushToken: trimmedToken,
    ));
  }

  Future<void> _sync(_SyncRequest request) async {
    // Captured synchronously before the first await, so a reset during
    // initialization revokes this sync instead of letting it resume for the
    // previous account.
    final generation = _generation;
    await initialize();
    if (generation != _generation) return;
    if (_initialized && await _writeIdentityAndToken(request, generation)) {
      _retryIndex = 0;
      return;
    }
    if (generation != _generation) return;
    _scheduleRetry(request, generation);
  }

  void _scheduleRetry(_SyncRequest request, int generation) {
    if (_retryIndex >= _retryDelays.length) return;
    final delay = _retryDelays[_retryIndex++];
    _retryTimer?.cancel();
    _retryTimer = Timer(delay, () {
      _retryTimer = null;
      if (generation == _generation) unawaited(_sync(request));
    });
  }

  Future<bool> _writeIdentityAndToken(_SyncRequest request, int generation) {
    return _serialized(() async {
      // Revoked before this write ran: nothing is left to retry.
      if (generation != _generation) return true;
      try {
        if (_lastUid != null && _lastUid != request.uid) {
          await _adapter.resetProfile();
          _lastProfileKey = null;
          _lastPushToken = null;
        }

        final profileKey = '${request.uid}|${request.email ?? ''}|${request.firstName ?? ''}|${request.lastName ?? ''}';
        if (_lastProfileKey != profileKey) {
          await _adapter.setProfile(
            externalId: request.uid,
            email: request.email,
            firstName: request.firstName,
            lastName: request.lastName,
          );
          _lastUid = request.uid;
          _lastProfileKey = profileKey;
        }

        if (_lastPushToken != request.pushToken) {
          await _adapter.setPushToken(request.pushToken);
          _lastPushToken = request.pushToken;
        }
        return true;
      } catch (error) {
        Logger.debug('Klaviyo push sync deferred: ${error.runtimeType}');
        return false;
      }
    });
  }

  /// Clears local tracking and resets the native Klaviyo profile on sign-out or
  /// account change. The generation bump revokes in-flight syncs for the old
  /// session before the reset is queued behind any write already running.
  Future<void> resetProfile() {
    _generation++;
    _retryTimer?.cancel();
    _retryTimer = null;
    _retryIndex = 0;
    return _serialized(() async {
      _lastUid = null;
      _lastProfileKey = null;
      _lastPushToken = null;
      // Initialization may still be pending; wait so the SDK profile is cleared
      // rather than skipped.
      final pending = _initializing;
      if (pending != null) await pending;
      if (!_initialized) return;
      try {
        await _adapter.resetProfile();
      } catch (error) {
        Logger.debug('Klaviyo profile reset deferred: ${error.runtimeType}');
      }
    });
  }

  Future<T> _serialized<T>(Future<T> Function() operation) {
    final next = _writes.then((_) => operation());
    _writes = next.then<void>((_) {}, onError: (_) {});
    return next;
  }

  static (String?, String?) _splitName(String? rawName) {
    final trimmed = rawName?.trim();
    if (trimmed == null || trimmed.isEmpty) return (null, null);
    final parts = trimmed.split(RegExp(r'\s+'));
    if (parts.length == 1) return (parts.first, null);
    return (parts.first, parts.sublist(1).join(' '));
  }
}
