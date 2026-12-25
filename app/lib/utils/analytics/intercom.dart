import 'dart:async';

import 'package:intercom_flutter/intercom_flutter.dart';
import 'package:flutter/widgets.dart';
import 'package:omi/backend/http/api/support_chat.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/auth/auth_token_result.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/connectivity_service.dart';
import 'package:omi/utils/help_articles.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_service.dart';

typedef SupportChatTokenFetch = Future<ApiResult<SupportChatToken>> Function(String uid, {bool Function()? canSend});

class IntercomManager {
  static final IntercomManager _instance = IntercomManager._internal();
  static IntercomManager get instance => _instance;
  static final SharedPreferencesUtil _preferences = SharedPreferencesUtil();

  IntercomManager._internal()
      : _authOverride = null,
        _fetch = fetchSupportChatToken,
        _online = _phoneIsOnline,
        _now = DateTime.now;

  /// Without [fetchToken] this is an app talking to a server that signs no tokens.
  @visibleForTesting
  IntercomManager.forTesting(
    AuthService auth, {
    SupportChatTokenFetch? fetchToken,
    Future<bool> Function()? online,
    DateTime Function()? now,
  })  : _authOverride = auth,
        _fetch = fetchToken ?? _noToken,
        _online = online ?? _phoneIsOnline,
        _now = now ?? DateTime.now;

  static Future<ApiResult<SupportChatToken>> _noToken(String uid, {bool Function()? canSend}) async =>
      const ApiFailure(ApiProblem(ApiProblemKind.notFound, statusCode: 404));

  static Future<bool> _phoneIsOnline() async {
    final connectivity = ConnectivityService();
    if (!connectivity.isConnected) return false;
    return connectivity.recheck().timeout(const Duration(seconds: 3), onTimeout: () => false);
  }

  static const _tokenExpiryKey = 'supportChatTokenExpiresAt';

  final SupportChatTokenFetch _fetch;
  final Future<bool> Function() _online;
  final DateTime Function() _now;

  final AuthService? _authOverride;
  AuthService get _auth => _authOverride ?? AuthService.instance;
  StreamSubscription<int>? _sessionSubscription;
  Future<void> _identityTail = Future<void>.value();
  AuthSessionSnapshot? _nativeSession;
  int _sessionRevision = 0;
  int? _anonymousRevision;
  bool _initialized = false;

  Completer<void> _sessionChanged = Completer<void>();
  bool _tokenRefused = false;
  String? _pushToken;
  AppLifecycleListener? _lifecycle;
  Timer? _renewal;
  DateTime? _renewAt;
  int _renewalFailures = 0;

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
      _tokenRefused = false;
      _pushToken = null;
      _stopRenewal();
      _sessionChanged.complete();
      _sessionChanged = Completer<void>();
      // A native login cannot be cancelled. Logout waits behind it, before any newer login.
      unawaited(_serializeIdentity(() async {
        if (!_isIntercomEnabled) return;
        if (identified) {
          await _logout();
        } else {
          await _logoutUnlessAnonymous();
        }
      }).catchError((Object _) {}));
    });
  }

  /// Intercom orphans an anonymous user's conversations on logout, and merges them into the
  /// account when an identified login follows. So an anonymous native user is never logged out.
  Future<void> _logoutUnlessAnonymous() async {
    if (await _nativeHasUser(anonymous: false) || (_signed && !await _nativeHasUser(anonymous: true))) {
      await _logout();
    }
  }

  /// The SDK stores the token and sends it with every request, and Intercom rejects a request with
  /// an expired token even where it accepts one with none. logout() alone is not enough: the SDK
  /// keeps the last identity with its token, and restores both when the same person logs in again
  /// without a new one. Only a different token makes it forget, and it ignores an empty string.
  Future<void> _logout() async {
    await intercom.logout();
    if (!_signed) return;
    try {
      await intercom.setUserJwt('none');
      await intercom.logout();
      await _preferences.remove(_tokenExpiryKey);
    } catch (error) {
      Logger.debug('Support chat token not cleared: ${error.runtimeType}');
    }
    _stopRenewal();
  }

  /// When the token the SDK holds runs out, 0 when it holds none. Stored, because the SDK's copy
  /// outlives the process.
  int get _tokenExpiry => _preferences.getInt(_tokenExpiryKey);
  bool get _signed => _tokenExpiry != 0;
  bool get _tokenExpired => _now().millisecondsSinceEpoch >= _tokenExpiry;

  /// Null when there is no token, whatever the reason: chat then works as it does without one.
  /// A session change ends the wait at once, and a late answer goes nowhere.
  Future<SupportChatToken?> _fetchToken(String uid, bool Function() current, Duration wait) async {
    if (!ConnectivityService().isConnected) return null;
    try {
      final result = await Future.any([
        _fetch(uid, canSend: current),
        _sessionChanged.future.then((_) => null),
      ]).timeout(wait);
      if (result is ApiSuccess<SupportChatToken>) return result.data;
      if (result is ApiFailure<SupportChatToken> && result.problem.kind == ApiProblemKind.decode) _recordDegraded();
    } on TimeoutException {
      Logger.debug('Support chat token timed out');
    } catch (error) {
      Logger.debug('Support chat token failed: ${error.runtimeType}');
    }
    return null;
  }

  void _recordDegraded() {
    try {
      recordFallback(
        const ApiFallbackEvent(reason: ApiFallbackReason.error, outcome: ApiFallbackOutcome.degraded),
      );
    } catch (_) {
      // Telemetry must not decide whether chat opens.
    }
  }

  Future<void> _handOver(SupportChatToken token) async {
    // Marked first, as already expired: if this stops halfway the SDK may hold it.
    await _preferences.saveInt(_tokenExpiryKey, 1);
    try {
      await intercom.setUserJwt(token.value);
    } catch (error) {
      Logger.debug('Support chat token not accepted by the SDK: ${error.runtimeType}');
      return;
    }
    await _preferences.saveInt(_tokenExpiryKey, _now().add(token.lifetime * 0.98).millisecondsSinceEpoch);
    _renewalFailures = 0;
    _scheduleRenewal(token.lifetime * 0.9);
  }

  void _scheduleRenewal(Duration delay) {
    _lifecycle ??= AppLifecycleListener(onResume: () {
      // Timers stand still while the phone sleeps.
      final due = _renewAt;
      if (due != null && !_now().isBefore(due)) unawaited(_renew());
    });
    _renewal?.cancel();
    _renewAt = _now().add(delay);
    _renewal = Timer(delay, () => unawaited(_renew()));
  }

  void _stopRenewal() {
    _renewal?.cancel();
    _renewal = null;
    _renewAt = null;
    _renewalFailures = 0;
  }

  /// Replaces the token under a live login. Never logs out: the person may be typing in the chat.
  Future<void> _renew() async {
    final session = _nativeSession;
    if (session == null) return;
    final state = WidgetsBinding.instance.lifecycleState;
    if (state != null && state != AppLifecycleState.resumed && state != AppLifecycleState.inactive) return;
    bool current() => identical(_nativeSession, session) && _auth.isSessionSnapshotCurrent(session);
    _renewAt = null;
    final token = await _fetchToken(session.ownerUid, current, const Duration(seconds: 15));
    if (!current()) return;
    if (token == null) {
      _scheduleRenewal(Duration(minutes: _renewalFailures < 6 ? 1 << _renewalFailures++ : 60));
      return;
    }
    await _serializeIdentity(() async {
      if (current() && _signed) await _handOver(token);
    });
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
    await _identityTail;
    await _sessionSubscription?.cancel();
    _sessionSubscription = null;
    _identityTail = Future<void>.value();
    _nativeSession = null;
    _anonymousRevision = null;
    _initialized = false;
    _stopRenewal();
    _lifecycle?.dispose();
    _lifecycle = null;
  }

  Intercom get intercom => Intercom.instance;

  /// Whether the messenger can be shown: the SDK was initialized with this platform's
  /// credentials. UI that offers a chat entry point hides itself when false.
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

  Future<void> initIntercom() async {
    if (!_isIntercomEnabled) return;
    _observeSession();
    await _serializeIdentity(() => intercom.initialize(
          Env.intercomAppId!,
          iosApiKey: Env.intercomIOSApiKey,
          androidApiKey: Env.intercomAndroidApiKey,
        ));
    _initialized = true;
  }

  Future displayChargingArticle(String device) async {
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => intercom.displayArticle(HelpArticle.charging(device).intercomId),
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
      if (!await _identify(snapshot, uid, current)) return;
      await _updateUser(email, name, uid);
      if (!current()) {
        _nativeSession = null;
        await _logout();
      }
    });
  }

  /// Leaves the SDK logged in as [uid], signed when a token can be had and as before when not.
  Future<bool> _identify(AuthSessionSnapshot snapshot, String uid, bool Function() current) async {
    final live = _nativeSession != null && _auth.isSessionSnapshotCurrent(_nativeSession!);
    if (live && (_tokenRefused || (_signed && !_tokenExpired))) return true;
    final token = _tokenRefused
        ? null
        : await _fetchToken(uid, current, live ? const Duration(milliseconds: 1500) : const Duration(seconds: 4));
    if (!current()) return false;
    if (live && token != null && _signed) {
      await _handOver(token);
      return true;
    }
    if (live && token == null && !_signed) return true;
    // Offline, the SDK can still open the identity it kept, but not log in anew. So keep its token,
    // even an expired one, and renew it later.
    if (token == null && _signed && (!_tokenExpired || !await _online())) {
      if (live) return true;
      if (await _nativeHasUser(anonymous: false)) await intercom.logout();
      _scheduleRenewal(const Duration(minutes: 1));
    } else {
      _nativeSession = null;
      await _logoutUnlessAnonymous();
    }
    if (!current()) return false;
    if (token != null) await _handOver(token);
    var identified = await _nativeLogin(uid);
    if (!identified && _signed && current()) {
      // Refused with the token, so try as if there were none.
      _tokenRefused = token != null;
      _recordDegraded();
      await _logout();
      if (!current()) return false;
      identified = await _nativeLogin(uid);
    }
    if (!identified) {
      await _logoutUnlessAnonymous();
      return false;
    }
    if (!current()) {
      await _logout();
      return false;
    }
    _nativeSession = snapshot;
    _anonymousRevision = null;
    // Forgetting the kept identity also drops the phone's push registration.
    if (_pushToken case final String pushToken) {
      await intercom.sendTokenToIntercom(pushToken).catchError((Object _) {});
    }
    return true;
  }

  /// The SDK catches PlatformException: only its callback confirms native identity.
  Future<bool> _nativeLogin(String uid) async {
    var identified = false;
    await intercom.loginIdentifiedUser(
      userId: uid,
      statusCallback: IntercomStatusCallback(onSuccess: () => identified = true),
    );
    return identified;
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
      await _logout();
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
      () => intercom.displayArticle('10401566-build-publish-and-earn-with-omi-apps'),
    );
  }

  Future displayFirmwareUpdateArticle() async {
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => intercom.displayArticle('9995941-updating-your-devkit2-firmware'),
    );
  }

  Future logEvent(String eventName, {Map<String, dynamic>? metaData}) async {
    return PlatformService.executeIfSupportedAsync(_isIntercomEnabled, () => intercom.logEvent(eventName, metaData));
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

  /// Waits for the login that startup leaves running, so the registration lands on this person.
  Future<void> sendTokenToIntercom(String token) async {
    if (!_isIntercomEnabled) return;
    _observeSession();
    _pushToken = token;
    final revision = _sessionRevision;
    await _serializeIdentity(() async {
      if (_sessionRevision == revision) await intercom.sendTokenToIntercom(token);
    });
  }
}
