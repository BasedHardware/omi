import 'dart:async';
import 'dart:convert';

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

/// Whose login the messenger holds, stored because the SDK's copy outlives the process.
/// [expiresAt] is when its token runs out, 0 for a login without one. A login is [settled] once
/// every step of it is done. [upgrade] marks an unfinished one that began from an anonymous person;
/// its [expiresAt] is set once a token may have been handed over.
typedef _MessengerLogin = ({String uid, int expiresAt, bool settled, bool upgrade});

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

  /// [SharedPreferencesUtil.clear] keeps it: the SDK's login outlives the wipe.
  static const _loginKey = 'supportChatLogin';
  static const _noKeyPause = Duration(hours: 1);
  static const _noAnswerPause = Duration(minutes: 5);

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
  DateTime? _serverHasNoKeyUntil;
  DateTime? _askNotBefore;
  String? _pushToken;
  bool _pushPending = false;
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
      _askNotBefore = null;
      _pushToken = null;
      _stopRenewal();
      _sessionChanged.complete();
      _sessionChanged = Completer<void>();
      // A native login cannot be cancelled. Logout waits behind it, before any newer login.
      unawaited(_serializeIdentity(() async {
        if (!_isIntercomEnabled) return;
        final login = _login;
        // Launch reports the restored account as a change. Its login decides what to keep.
        if (!identified && login != null && login.settled && login.uid == _auth.cachedAccountSession?.ownerUid) return;
        await _clearUnlessAnonymous();
      }).catchError((Object _) {}));
    });
  }

  /// Clears a login that an earlier sign-out left in the SDK. Runs at every start.
  Future<void> finishSignOut() async {
    if (!_isIntercomEnabled) return;
    try {
      await _serializeIdentity(() async {
        final login = _login;
        if (login != null && login.uid != _preferences.uid) await _clearUnlessAnonymous();
      });
    } catch (error) {
      Logger.debug('Support chat sign-out not finished: ${error.runtimeType}');
    }
  }

  /// Whether the SDK holds only an anonymous person, whose chat [uid] can go on using. An unfinished
  /// upgrade counts, unless it may have handed over a token for another account.
  bool _onlyAnonymous(_MessengerLogin? login, String? nativeUser, String uid) =>
      nativeUser == '' && (login == null || login.upgrade && (login.expiresAt == 0 || login.uid == uid));

  Future<void> _clearUnlessAnonymous() async {
    final login = _login;
    if (login == null || login.upgrade) {
      final nativeUser = await _nativeUser();
      if (_onlyAnonymous(login, nativeUser, _preferences.uid)) {
        if (login != null && login.expiresAt == 0) await _preferences.remove(_loginKey);
        return;
      }
      if (login == null && nativeUser == null) return;
    }
    await _clear();
  }

  _MessengerLogin? get _login {
    final stored = _preferences.getString(_loginKey);
    if (stored.isEmpty) return null;
    try {
      if (jsonDecode(stored)
          case {'uid': final String uid, 'expires_at': final int at, 'settled': final bool settled}) {
        return (uid: uid, expiresAt: at, settled: settled, upgrade: !settled && stored.contains('"upgrade":true'));
      }
    } on FormatException {
      // Unreadable counts as unfinished, below.
    }
    return (uid: '', expiresAt: 0, settled: false, upgrade: false);
  }

  Future<void> _store(String uid, {int expiresAt = 0, required bool settled, bool upgrade = false}) =>
      _preferences.saveString(
        _loginKey,
        jsonEncode({'uid': uid, 'expires_at': expiresAt, 'settled': settled, 'upgrade': upgrade}),
      );

  bool _expired(_MessengerLogin login) => _now().millisecondsSinceEpoch >= login.expiresAt;

  int _expiryOf(SupportChatToken token) => _now().add(token.lifetime * 0.98).millisecondsSinceEpoch;

  /// The finished login this process made for [uid], or null.
  _MessengerLogin? _liveLogin(String uid) {
    final session = _nativeSession;
    final login = _login;
    if (session == null || !_auth.isSessionSnapshotCurrent(session) || session.ownerUid != uid) return null;
    return login != null && login.settled && login.uid == uid ? login : null;
  }

  /// Logs the messenger out and makes it forget any token. The stored login goes last, and stays
  /// when a step fails, so an unfinished clear is done again at the next start or login.
  ///
  /// The SDK sends its token with every request and keeps the last identity, token included, for
  /// the same person's next login. It forgets both only when given a different, non-empty token.
  Future<void> _clear() async {
    _nativeSession = null;
    _stopRenewal();
    final login = _login;
    final mayHoldToken = login != null && (login.expiresAt != 0 || !login.settled);
    var cleared = true;
    await intercom.logout();
    if (mayHoldToken) {
      try {
        await intercom.setUserJwt('none');
      } catch (error) {
        // The account is logged out all the same, so chat can go on.
        cleared = false;
        Logger.debug('Support chat token not cleared: ${error.runtimeType}');
      }
      await intercom.logout();
    }
    if (login != null && cleared) await _preferences.remove(_loginKey);
  }

  /// Null when there is no token, whatever the reason: chat then works as it does without one.
  /// A session change ends the wait at once, and a late answer goes nowhere.
  Future<SupportChatToken?> _fetchToken(String uid, bool Function() current, Duration wait) async {
    final paused = _serverHasNoKeyUntil;
    if (paused != null && _now().isBefore(paused)) return null;
    if (!ConnectivityService().isConnected) return null;
    try {
      final result = await Future.any([
        _fetch(uid, canSend: current),
        _sessionChanged.future.then((_) => null),
      ]).timeout(wait);
      if (result is ApiSuccess<SupportChatToken>) return result.data;
      if (result is ApiFailure<SupportChatToken>) {
        if (result.problem.kind == ApiProblemKind.notFound) _serverHasNoKeyUntil = _now().add(_noKeyPause);
        if (result.problem.kind == ApiProblemKind.decode) _recordDegraded();
      }
    } on TimeoutException {
      Logger.debug('Support chat token timed out');
    } catch (error) {
      Logger.debug('Support chat token failed: ${error.runtimeType}');
    }
    if (current()) _askNotBefore = _now().add(_noAnswerPause);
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

  /// Gives a live login its next token. False when the login did not take it or is no longer current.
  Future<bool> _replaceToken(String uid, SupportChatToken token, bool Function() current) async {
    try {
      await intercom.setUserJwt(token.value);
      if (current()) await _store(uid, expiresAt: _expiryOf(token), settled: true);
    } catch (error) {
      Logger.debug('Support chat token not replaced: ${error.runtimeType}');
      return false;
    }
    if (!current()) {
      await _clear();
      return false;
    }
    _renewalFailures = 0;
    _scheduleRenewal(token.lifetime * 0.9);
    return true;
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

  /// Replaces the token under a live login, and keeps trying, less and less often, until it can.
  /// Never logs out while the account is the same: the person may be typing in the chat.
  Future<void> _renew() async {
    final session = _nativeSession;
    if (session == null) return;
    final state = WidgetsBinding.instance.lifecycleState;
    if (state != null && state != AppLifecycleState.resumed && state != AppLifecycleState.inactive) return;
    final uid = session.ownerUid;
    bool current() =>
        identical(_nativeSession, session) && _auth.isSessionSnapshotCurrent(session) && _preferences.uid == uid;
    _renewAt = null;
    var renewed = false;
    try {
      final token = await _fetchToken(uid, current, const Duration(seconds: 15));
      if (token != null && current()) {
        await _serializeIdentity(() async {
          if (current()) renewed = await _replaceToken(uid, token, current);
        });
      }
    } catch (error) {
      Logger.debug('Support chat token renewal failed: ${error.runtimeType}');
    }
    if (renewed || !current()) return;
    _scheduleRenewal(Duration(minutes: _renewalFailures < 6 ? 1 << _renewalFailures++ : 60));
  }

  /// Who the SDK is logged in as: null for nobody, '' for an anonymous person.
  /// SDK contract: an unidentified login reports neither user_id nor email.
  Future<String?> _nativeUser() async {
    if (!await intercom.isUserLoggedIn()) return null;
    final attributes = await intercom.fetchLoggedInUserAttributes();
    for (final key in ['user_id', 'email']) {
      final value = attributes[key];
      if (value != null && '$value'.isNotEmpty) return '$value';
    }
    return '';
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
      await _registerPush(uid, current);
      if (current() && _liveLogin(uid) == null) return;
      if (current()) await _updateUser(email, name, uid);
      if (!current()) await _clear();
    });
  }

  /// Leaves the SDK logged in as [uid], signed when a token can be had and as before when not.
  /// Every wait is followed by a check that [uid] is still signed in. Once the login has begun, a
  /// failed check clears the messenger.
  Future<bool> _identify(AuthSessionSnapshot snapshot, String uid, bool Function() current) async {
    final live = _liveLogin(uid);
    final now = _now();
    if (live != null) {
      if (_tokenRefused || (live.expiresAt != 0 && !_expired(live))) return true;
      final resting = _askNotBefore;
      if (live.expiresAt == 0 && resting != null && now.isBefore(resting)) return true;
    }
    final token = _tokenRefused
        ? null
        : await _fetchToken(
            uid, current, live != null ? const Duration(milliseconds: 1500) : const Duration(seconds: 4));
    if (!current()) return false;
    if (live != null) {
      if (token == null && live.expiresAt == 0) return true;
      if (token != null && live.expiresAt != 0) {
        if (await _replaceToken(uid, token, current)) return true;
        if (!current()) return false;
      }
    }

    // Offline, the SDK can still open the identity it kept, but not log in anew. So keep its token,
    // even an expired one, and renew it later.
    final stored = _login;
    var kept = token == null && stored != null && stored.settled && stored.uid == uid && stored.expiresAt != 0;
    if (kept && _expired(stored)) kept = !await _online();
    if (!current()) return false;
    if (kept && live != null) return true;
    final nativeUser = await _nativeUser();
    if (!current()) return false;
    kept = kept && nativeUser == uid;
    final upgrade = _onlyAnonymous(stored, nativeUser, uid);
    if (!kept && !upgrade && (stored != null || (nativeUser ?? '').isNotEmpty)) {
      await _clear();
      if (!current()) return false;
    }

    Future<bool> stillCurrent() async {
      if (current()) return true;
      await _clearUnlessAnonymous();
      return false;
    }

    var expiresAt = kept || upgrade ? stored?.expiresAt ?? 0 : 0;
    await _store(uid, expiresAt: upgrade ? expiresAt : 0, settled: false, upgrade: upgrade);
    if (!await stillCurrent()) return false;
    if (kept) {
      await intercom.logout();
      if (!await stillCurrent()) return false;
    }
    var ready = true;
    if (token != null) {
      expiresAt = _expiryOf(token);
      if (upgrade) {
        await _store(uid, expiresAt: expiresAt, settled: false, upgrade: true);
        if (!await stillCurrent()) return false;
      }
      try {
        await intercom.setUserJwt(token.value);
      } catch (error) {
        Logger.debug('Support chat token not accepted by the SDK: ${error.runtimeType}');
        ready = false;
      }
      if (!await stillCurrent()) return false;
    }
    var identified = ready && await _nativeLogin(uid);
    if (!await stillCurrent()) return false;
    if (!identified && expiresAt != 0) {
      // Refused with the token, so try as if there were none.
      _tokenRefused = token != null;
      _recordDegraded();
      expiresAt = 0;
      await _clear();
      if (!current()) return false;
      await _store(uid, settled: false);
      if (!await stillCurrent()) return false;
      identified = await _nativeLogin(uid);
      if (!await stillCurrent()) return false;
    }
    if (!identified) {
      await _clear();
      return false;
    }
    await _store(uid, expiresAt: expiresAt, settled: true);
    if (!await stillCurrent()) return false;
    _nativeSession = snapshot;
    _anonymousRevision = null;
    if (expiresAt != 0) _scheduleRenewal(token == null ? const Duration(minutes: 1) : token.lifetime * 0.9);
    // Clearing the SDK also drops the phone's push registration.
    _pushPending = true;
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
      final nativeUser = await _nativeUser();
      if (!current()) return;
      // The SDK keeps an anonymous user across launches; reuse it rather than orphan it.
      if (_onlyAnonymous(_login, nativeUser, '')) {
        if (_login != null) await _preferences.remove(_loginKey);
        if (!current()) return;
        _anonymousRevision = revision;
        return;
      }
      await _clear();
      if (!current()) return;
      var identified = false;
      await intercom.loginUnidentifiedUser(
        statusCallback: IntercomStatusCallback(onSuccess: () => identified = true),
      );
      if (!identified) {
        await intercom.logout();
        return;
      }
      // The SDK now holds this anonymous person, not the account a failed clear left on record.
      if (_login != null) await _preferences.remove(_loginKey);
      // A session change while logging in keeps this user: a following identified login merges it.
      if (!current()) return;
      _anonymousRevision = revision;
    });
  }

  /// Every messenger entry waits for reconciled identity; none may expose a stale SDK user.
  /// It opens only for the account that asked.
  Future<void> displayMessenger() async {
    if (!_isIntercomEnabled) return;
    final uid = _preferences.uid;
    if (uid.isEmpty) {
      await loginUnidentifiedUser();
    } else {
      await syncCurrentUser();
    }
    await _serializeIdentity(() async {
      final identified = _liveLogin(uid) != null;
      final anonymous = uid.isEmpty && _anonymousRevision == _sessionRevision;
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
      if (snapshot == null || !_auth.isSessionSnapshotCurrent(snapshot)) return;
      if (_liveLogin(snapshot.ownerUid) == null) return;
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

  /// Registers this phone for the messenger's notifications, for the signed-in account only.
  /// Until it succeeds it is tried again at every sync of the same session.
  Future<void> sendTokenToIntercom(String token) async {
    if (!_isIntercomEnabled) return;
    _observeSession();
    final uid = _preferences.uid;
    final snapshot = _auth.captureSessionSnapshot(expectedUid: uid);
    if (snapshot == null) return;
    _pushToken = token;
    _pushPending = true;
    bool current() => _auth.isSessionSnapshotCurrent(snapshot) && _preferences.uid == uid;
    await _serializeIdentity(() async {
      if (!current()) return;
      await _registerPush(uid, current);
      if (!current()) await _clear();
    });
  }

  Future<void> _registerPush(String uid, bool Function() current) async {
    final token = _pushToken;
    if (token == null || !_pushPending || _liveLogin(uid) == null) return;
    try {
      final nativeUser = await _nativeUser();
      if (!current()) return;
      if (nativeUser == uid) {
        await intercom.sendTokenToIntercom(token);
        if (token == _pushToken) _pushPending = false;
      } else if ((nativeUser ?? '').isNotEmpty) {
        await _clear();
      }
    } catch (error) {
      Logger.debug('Support chat push registration deferred: ${error.runtimeType}');
    }
  }
}
