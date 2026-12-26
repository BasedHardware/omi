import 'dart:async';

import 'package:intercom_flutter/intercom_flutter.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/auth/auth_token_result.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/utils/help_articles.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_service.dart';

class IntercomManager {
  static final IntercomManager _instance = IntercomManager._internal();
  static IntercomManager get instance => _instance;
  static final SharedPreferencesUtil _preferences = SharedPreferencesUtil();

  IntercomManager._internal() : _authOverride = null;

  @visibleForTesting
  IntercomManager.forTesting(AuthService auth) : _authOverride = auth;

  final AuthService? _authOverride;
  AuthService get _auth => _authOverride ?? AuthService.instance;
  StreamSubscription<int>? _sessionSubscription;
  Future<void> _identityTail = Future<void>.value();
  AuthSessionSnapshot? _nativeSession;
  int _sessionRevision = 0;
  int? _anonymousRevision;
  bool _initialized = false;
  Completer<void> _startAllowed = Completer<void>();
  Future<void> _started = Future<void>.value();
  AppLifecycleListener? _resumeListener;

  Future<void> _serializeIdentity(Future<void> Function() operation) {
    final pending = _identityTail.then((_) => operation());
    // Keep later logout/login work running even if one native operation fails.
    _identityTail = pending.then<void>((_) {}, onError: (Object _, StackTrace __) {});
    return pending;
  }

  void _observeSession() {
    _sessionSubscription ??= _auth.sessionGenerationEvents.listen((_) {
      final identified = _nativeSession != null;
      _sessionRevision++;
      _nativeSession = null;
      _anonymousRevision = null;
      // A native login cannot be cancelled. Logout waits behind it, before any newer login.
      unawaited(_serializeIdentity(() async {
        if (!_isIntercomEnabled) return;
        if (identified) {
          await intercom.logout();
        } else {
          await _logoutUnlessAnonymous();
        }
      }).catchError((Object _) {}));
    });
  }

  /// Intercom orphans an anonymous user's conversations on logout, and merges them into the
  /// account when an identified login follows. So an anonymous native user is never logged out.
  Future<void> _logoutUnlessAnonymous() async {
    if (!await _nativeHasUser(anonymous: false)) return;
    await intercom.logout();
  }

  /// SDK contract: an unidentified login reports neither user_id nor email.
  Future<bool> _nativeHasUser({required bool anonymous}) async {
    if (!await intercom.isUserLoggedIn()) return false;
    final attributes = await intercom.fetchLoggedInUserAttributes();
    bool blank(Object? value) => value == null || '$value'.isEmpty;
    return (blank(attributes['user_id']) && blank(attributes['email'])) == anonymous;
  }

  @visibleForTesting
  Future<void> disposeForTesting() async {
    allowStart();
    await _identityTail;
    await _sessionSubscription?.cancel();
    _sessionSubscription = null;
    _identityTail = Future<void>.value();
    _nativeSession = null;
    _anonymousRevision = null;
    _initialized = false;
    _startAllowed = Completer<void>();
    _started = Future<void>.value();
  }

  Intercom get intercom => Intercom.instance;

  /// Whether the messenger can be shown: this platform has credentials and the SDK has not failed
  /// to start. Opening the messenger starts a waiting SDK. UI that offers a chat entry point hides
  /// itself when false.
  bool get isIntercomEnabled => _initialized;

  /// initialize() needs the App ID and the running platform's SDK key; without both every call fails.
  bool get _isIntercomEnabled {
    bool set(String? value) => value != null && value.isNotEmpty;
    final platformKey = PlatformService.isAndroid ? Env.intercomAndroidApiKey : Env.intercomIOSApiKey;
    return PlatformService.isIntercomSupported && set(Env.intercomAppId) && set(platformKey);
  }

  factory IntercomManager() {
    return _instance;
  }

  /// Queues the SDK start ahead of every identity call. Launch must not wait for the result.
  ///
  /// The native start is one synchronous call on the main thread, and an app iOS relaunched in the
  /// background runs slowly. So off screen it waits for [allowStart], which the launch calls once it
  /// has tried the pendant. An app on screen starts it at once.
  Future<void> initIntercom() {
    if (!_isIntercomEnabled || _initialized) return _started;
    _observeSession();
    _initialized = true;
    if (WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed) {
      allowStart();
    } else {
      _resumeListener ??= AppLifecycleListener(onResume: allowStart);
    }
    return _started = _serializeIdentity(() async {
      await _startAllowed.future;
      await intercom.initialize(
        Env.intercomAppId!,
        iosApiKey: Env.intercomIOSApiKey,
        androidApiKey: Env.intercomAndroidApiKey,
      );
    }).catchError((Object error) {
      _initialized = false;
      Logger.warning('Intercom did not start: ${error.runtimeType}');
    });
  }

  /// Lets the SDK start: the launch has tried the pendant, the app is on screen, or support was opened.
  void allowStart() {
    _resumeListener?.dispose();
    _resumeListener = null;
    if (!_startAllowed.isCompleted) _startAllowed.complete();
  }

  Future<void> _displayArticle(String id) async {
    allowStart();
    await _started;
    await intercom.displayArticle(id);
  }

  Future displayChargingArticle(String device) async {
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => _displayArticle(HelpArticle.charging(device).intercomId),
    );
  }

  Future<void> loginIdentifiedUser(String uid) => syncCurrentUser(expectedUid: uid);

  /// Identity is serialized across native login/logout, and fenced by the actual auth
  /// session generation (including A -> B -> A). A stale native login is cleared before
  /// a newer login starts; merely dropping its attribute update would leave the SDK as A.
  Future<void> syncCurrentUser({String? expectedUid}) async {
    if (!_isIntercomEnabled) return;
    _observeSession();
    final uid = expectedUid ?? _preferences.uid;
    final snapshot = _auth.captureSessionSnapshot(expectedUid: uid);
    if (snapshot == null) return;
    final user = _auth.userForSession(snapshot);
    if (user == null) return;
    final email = user.email;
    final name = user.displayName;
    bool current() => _auth.isSessionSnapshotCurrent(snapshot) && _preferences.uid == uid;
    await _serializeIdentity(() async {
      if (!current()) return;
      if (_nativeSession == null || !_auth.isSessionSnapshotCurrent(_nativeSession!)) {
        await _logoutUnlessAnonymous();
        if (!current()) return;
        var identified = false;
        // The SDK catches PlatformException: only its callback confirms native identity.
        await intercom.loginIdentifiedUser(
          userId: uid,
          statusCallback: IntercomStatusCallback(onSuccess: () => identified = true),
        );
        if (!identified) {
          await _logoutUnlessAnonymous();
          return;
        }
        if (!current()) {
          await intercom.logout();
          return;
        }
        _nativeSession = snapshot;
        _anonymousRevision = null;
      }
      await _updateUser(email, name, uid);
      if (!current()) {
        _nativeSession = null;
        await intercom.logout();
      }
    });
  }

  Future<void> loginUnidentifiedUser() async {
    if (!_isIntercomEnabled) return;
    _observeSession();
    final revision = _sessionRevision;
    bool current() => _sessionRevision == revision && _preferences.uid.isEmpty;
    await _serializeIdentity(() async {
      if (!current() || _anonymousRevision == revision) return;
      _nativeSession = null;
      _anonymousRevision = null;
      // The SDK keeps an anonymous user across launches; reuse it rather than orphan it.
      if (await _nativeHasUser(anonymous: true)) {
        _anonymousRevision = revision;
        return;
      }
      await intercom.logout();
      if (!current()) return;
      var identified = false;
      await intercom.loginUnidentifiedUser(
        statusCallback: IntercomStatusCallback(onSuccess: () => identified = true),
      );
      if (!identified) {
        await intercom.logout();
        return;
      }
      // A session change while logging in keeps this user: a following identified login merges it.
      if (!current()) return;
      _anonymousRevision = revision;
    });
  }

  /// Every messenger entry waits for reconciled identity; none may expose a stale SDK user.
  Future<void> displayMessenger() async {
    if (!_isIntercomEnabled) return;
    allowStart();
    if (_preferences.uid.isEmpty) {
      await loginUnidentifiedUser();
    } else {
      await syncCurrentUser();
    }
    await _serializeIdentity(() async {
      final identified = _nativeSession != null &&
          _nativeSession!.ownerUid == _preferences.uid &&
          _auth.isSessionSnapshotCurrent(_nativeSession!);
      final anonymous = _preferences.uid.isEmpty && _anonymousRevision == _sessionRevision;
      if (!identified && !anonymous) throw StateError('Support identity is not ready');
      await intercom.displayMessenger();
    });
  }

  Future displayEarnMoneyArticle() async {
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => _displayArticle('10401566-build-publish-and-earn-with-omi-apps'),
    );
  }

  Future displayFirmwareUpdateArticle() async {
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => _displayArticle('9995941-updating-your-devkit2-firmware'),
    );
  }

  Future logEvent(String eventName, {Map<String, dynamic>? metaData}) async {
    return PlatformService.executeIfSupportedAsync(_isIntercomEnabled, () async {
      await _started;
      await intercom.logEvent(eventName, metaData);
    });
  }

  Future<void> updateCustomAttributes(Map<String, dynamic> attributes) async {
    if (!_isIntercomEnabled) return;
    final snapshot = _auth.captureSessionSnapshot(expectedUid: _preferences.uid);
    await _serializeIdentity(() async {
      if (snapshot == null || !_auth.isSessionSnapshotCurrent(snapshot) || _nativeSession == null) return;
      if (!_auth.isSessionSnapshotCurrent(_nativeSession!)) return;
      await intercom.updateUser(customAttributes: attributes);
    });
  }

  /// Empty values go as null: the SDK sends "" as a real value, which would erase a known email or name.
  Future _updateUser(String? email, String? name, String? uid) async {
    String? orNull(String? value) => value == null || value.isEmpty ? null : value;
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => intercom.updateUser(email: orNull(email), name: orNull(name), userId: orNull(uid)),
    );
  }

  Future<void> setUserAttributes() async {
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => updateCustomAttributes({
        'Notifications Enabled': _preferences.notificationsEnabled,
        'Location Enabled': _preferences.locationEnabled,
        'Apps Enabled Count': _preferences.enabledAppsCount,
        'Apps Integrations Enabled Count': _preferences.enabledAppsIntegrationsCount,
        'Speaker Profile': _preferences.hasSpeakerProfile,
        'Calendar Enabled': _preferences.calendarEnabled,
        'Primary Language': _preferences.userPrimaryLanguage,
        'Authorized Storing Recordings': _preferences.permissionStoreRecordingsEnabled,
      }),
    );
  }

  Future<void> sendTokenToIntercom(String token) async {
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () async {
        await _started;
        await intercom.sendTokenToIntercom(token);
      },
    );
  }
}
