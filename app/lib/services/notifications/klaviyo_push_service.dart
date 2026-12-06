// Owns production-only Klaviyo mobile push SDK initialization, profile
// identification, platform-native push token sync (iOS APNs hex / Android FCM),
// and sign-out profile reset. Upholds Omi's prod-flavor and session-generation
// fences so dev builds, qualification runs, and signed-out sessions never write
// tokens or leak identity across accounts.

import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:klaviyo_flutter_sdk/klaviyo_flutter_sdk.dart';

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
        _isPhysicalQualificationEnabled = (() => PhysicalQualification.enabled);

  @visibleForTesting
  KlaviyoPushService.forTesting({
    required KlaviyoSdkAdapter adapter,
    bool Function()? isMobilePlatform,
    String? Function()? apiKeyProvider,
    bool Function()? isPhysicalQualificationEnabled,
  })  : _adapter = adapter,
        _isMobilePlatform = isMobilePlatform ?? (() => true),
        _apiKeyProvider = apiKeyProvider ?? (() => 'UF3yF8'),
        _isPhysicalQualificationEnabled = isPhysicalQualificationEnabled ?? (() => false);

  final KlaviyoSdkAdapter _adapter;
  final bool Function() _isMobilePlatform;
  final String? Function() _apiKeyProvider;
  final bool Function() _isPhysicalQualificationEnabled;

  bool _initialized = false;
  Future<void>? _initializing;
  String? _lastProfileKey;
  String? _lastUid;
  String? _lastPushToken;

  static bool _defaultIsMobilePlatform() => !kIsWeb && (Platform.isIOS || Platform.isAndroid);

  bool get isEnabled {
    if (_isPhysicalQualificationEnabled()) return false;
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
  /// token (raw APNs hex token on iOS; FCM token on Android).
  Future<void> syncIdentityAndPushToken({
    required String uid,
    String? email,
    String? name,
    required String pushToken,
  }) async {
    final trimmedUid = uid.trim();
    final trimmedToken = pushToken.trim();
    if (!isEnabled || trimmedUid.isEmpty || trimmedToken.isEmpty) return;

    await initialize();
    if (!_initialized) return;

    final trimmedEmail = email?.trim();
    final normalizedEmail = (trimmedEmail != null && trimmedEmail.isNotEmpty) ? trimmedEmail : null;
    final (firstName, lastName) = _splitName(name);

    try {
      if (_lastUid != null && _lastUid != trimmedUid) {
        await _adapter.resetProfile();
        _lastProfileKey = null;
        _lastPushToken = null;
      }

      final profileKey = '$trimmedUid|${normalizedEmail ?? ''}|${firstName ?? ''}|${lastName ?? ''}';
      if (_lastProfileKey != profileKey) {
        await _adapter.setProfile(
          externalId: trimmedUid,
          email: normalizedEmail,
          firstName: firstName,
          lastName: lastName,
        );
        _lastUid = trimmedUid;
        _lastProfileKey = profileKey;
      }

      if (_lastPushToken != trimmedToken) {
        await _adapter.setPushToken(trimmedToken);
        _lastPushToken = trimmedToken;
      }
    } catch (error) {
      Logger.debug('Klaviyo push sync deferred: ${error.runtimeType}');
    }
  }

  /// Clears local tracking and resets the native Klaviyo profile on sign-out or
  /// account change.
  Future<void> resetProfile() async {
    _lastUid = null;
    _lastProfileKey = null;
    _lastPushToken = null;
    if (!_initialized) return;
    try {
      await _adapter.resetProfile();
    } catch (error) {
      Logger.debug('Klaviyo profile reset deferred: ${error.runtimeType}');
    }
  }

  static (String?, String?) _splitName(String? rawName) {
    final trimmed = rawName?.trim();
    if (trimmed == null || trimmed.isEmpty) return (null, null);
    final parts = trimmed.split(RegExp(r'\s+'));
    if (parts.length == 1) return (parts.first, null);
    return (parts.first, parts.sublist(1).join(' '));
  }
}
