import 'dart:async';
import 'dart:io';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_timezone/flutter_timezone.dart';
import 'package:url_launcher/url_launcher.dart';

import 'package:omi/services/billing/play_restore_flow.dart';
import 'package:omi/backend/http/api/apps.dart' as apps_api;
import 'package:omi/backend/http/api/notifications.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/services/account_deletion_data.dart';
import 'package:omi/env/env.dart';
import 'package:omi/env/environment_profile.dart';
import 'package:omi/app_globals.dart';
import 'package:omi/providers/base_provider.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/siri_integration.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/utils/auth/clear_user_state.dart';
import 'package:omi/utils/auth/settle_deleted_account.dart';
import 'package:omi/utils/auth/sign_in_failure.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/platform/platform_service.dart';

/// Runs a provider-link helper, then migrates only the anonymous source proof
/// it returned after the destination account has been established.
Future<ProviderLinkResult?> completeProviderLinkAndMigrate({
  required Future<ProviderLinkResult?> Function() linkProvider,
  required Future<bool> Function(String sourceUid, String sourceToken, AuthSessionSnapshot destination) migrate,
}) async {
  final result = await linkProvider();
  final source = result?.anonymousSourceMigration;
  final destinationUid = result?.destinationUid;
  if (source != null && destinationUid != null && destinationUid != source.uid) {
    final destination = result!.destinationSession;
    if (destination == null || destination.ownerUid != destinationUid) {
      throw StateError('Migration destination session is missing');
    }
    await migrate(source.uid, source.token, destination);
  }
  return result;
}

class AuthenticationProvider extends BaseProvider {
  FirebaseAuth get _auth => firebaseAuth;

  @visibleForTesting
  FirebaseAuth get firebaseAuth => FirebaseAuth.instance;

  User? _user;
  User? get user => _user;

  // A counter also handles sign-out and sign-in to the same UID in one frame.
  int _accountGeneration = 0;
  bool _switching = false;
  int? get accountGeneration => _switching || _admission != null ? null : _accountGeneration;
  Future<void>? _retirement;

  /// Explicit sign-out and deletion retire capture before Firebase exits.
  /// A direct UID change or a session expiry can arrive without that step.
  Future<void> retireUserState(BuildContext context, {Future<bool>? captureRetirement}) =>
      _retirement ??= clearAllUserState(context,
          ownerUid: _user?.uid ?? SharedPreferencesUtil().uid, captureRetirement: captureRetirement);

  // The navigator can disappear and Firebase can sign back in while capture
  // seals its tail. Keep the next tree out of the retiring sync session.
  Future<void> _finishSwitch(Future<void> retirement) async {
    _switching = true;
    try {
      await retirement;
    } finally {
      _retirement = null;
      _switching = false;
      if (hasListeners) notifyListeners();
    }
  }

  Future<bool>? _admission;
  String? _admitting;

  /// What the previous account chose for transcription, and its keys, are erased before [uid] starts any
  /// work. When they cannot be, [uid] is signed out again and the answer is false.
  Future<bool> _admit(String uid) {
    if (_admission case final running?) return _admitting == uid ? running : running.then((_) => _admit(uid));
    final erasing = SharedPreferencesUtil().admitTranscriptionOwner(uid);
    _admitting = uid;
    if (erasing != null) return _admission = _finishAdmission(erasing);
    unawaited(OnDeviceTranscriptionController.instance.reloadSettings());
    return Future.value(true);
  }

  Future<bool> _finishAdmission(Future<bool> erasing) async {
    var admitted = false;
    try {
      admitted = await erasing;
      if (admitted) await OnDeviceTranscriptionController.instance.reloadSettings();
    } catch (e) {
      admitted = false;
      Logger.debug('DEBUG AuthProvider: admission failed: ${e.runtimeType}');
    }
    // Should the sign-out fail as well, the tree stays closed until the next launch erases again.
    if (!admitted) await signOutUnadmitted();
    _admission = null;
    if (hasListeners) notifyListeners();
    if (!admitted) {
      // The sign-in screen comes back with the next frame, and the message needs it.
      unawaited(WidgetsBinding.instance.endOfFrame.then((_) => AppSnackbar.showSnackbarError(
          globalNavigatorKey.currentContext?.l10n.authenticationFailed ?? 'Authentication failed. Please try again.')));
    }
    return admitted;
  }

  @visibleForTesting
  Future<void> signOutUnadmitted() => AuthService.instance.signOut();

  set user(User? next) {
    final previous = _user;
    if (previous?.uid != next?.uid) {
      if (previous != null) {
        var retirement = _retirement;
        if (retirement == null) {
          final root = globalNavigatorKey.currentContext;
          if (root != null && root.mounted) retirement = retireUserState(root);
          SharedPreferencesUtil().clearAccountDisplayData(previous.uid);
        }
        if (!_switching && retirement != null) unawaited(_finishSwitch(retirement));
        resetAccountNavigator();
      }
      _accountGeneration++;
      if (next != null) {
        unawaited(_admit(next.uid));
      } else {
        SharedPreferencesUtil().closeTranscriptionChoice();
      }
    }
    _user = next;
  }

  String? authToken;
  bool _loading = false;
  bool _requiresReauthentication = false;
  AuthSessionExpirationReason? _sessionExpirationReason;
  int _sessionExpirationGeneration = 0;
  StreamSubscription<User?>? _authStateSubscription;
  StreamSubscription<User?>? _idTokenSubscription;
  StreamSubscription<User?>? _siriIdTokenSubscription;
  StreamSubscription<AuthSessionExpiredEvent>? _sessionExpiredSubscription;

  /// The web Apple attempt that followed a native refusal, while it can still be abandoned.
  ProviderLinkAuthorization? _appleWebFallback;
  @override
  bool get loading => _loading;
  bool get requiresReauthentication => _requiresReauthentication;

  /// Why the current session expired, while [requiresReauthentication] is true.
  AuthSessionExpirationReason? get sessionExpirationReason => _sessionExpirationReason;
  int get sessionExpirationGeneration => _sessionExpirationGeneration;

  AuthenticationProvider({bool initializeListeners = true}) {
    if (initializeListeners) _initializeAuthListeners();
  }

  static const _pendingDeletionUidsKey = 'pendingDeletionOwnerUids';
  String _startupUid = '';
  String? _deletionStatusUid;
  Future<ApiResult<AccountDeletionStatus>>? _deletionStatus;

  Future<ApiResult<AccountDeletionStatus>> checkAccountDeletion({bool refresh = false}) {
    final uid = _auth.currentUser?.uid;
    if (refresh || uid != _deletionStatusUid || _deletionStatus == null) {
      _deletionStatusUid = uid;
      _deletionStatus = _readDeletionStatusForOwner(uid);
    }
    return _deletionStatus!;
  }

  Future<ApiResult<AccountDeletionStatus>> _readDeletionStatusForOwner(String? uid) async {
    if (uid == null || uid.isEmpty) return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
    final prefs = SharedPreferencesUtil();
    final auth = AuthService.instance;
    final result = await readForSettledSession(
      read: () => requestDeletionStatus(
        allowCachedOfflineAccount: canUseCachedAccountOffline(
          uid: uid,
          startupUid: _startupUid,
          pendingUid: prefs.getStringList(_pendingDeletionUidsKey).contains(uid) ? uid : '',
          onboardingCompleted: prefs.onboardingCompleted,
        ),
      ),
      session: () => auth.captureSessionSnapshot(expectedUid: uid),
      isCurrent: auth.isSessionSnapshotCurrent,
    );
    if (_auth.currentUser?.uid != uid) return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
    if (result case ApiSuccess<AccountDeletionStatus>(:final data)) {
      final pending = prefs.getStringList(_pendingDeletionUidsKey).toSet();
      final changed = data.pendingDeletion ? pending.add(uid) : pending.remove(uid);
      if (changed) await prefs.saveStringList(_pendingDeletionUidsKey, pending.toList());
      await settleDeletedAccount(uid, data.standing);
    }
    return result;
  }

  /// One question to the server. Tests stand in for it here.
  @visibleForTesting
  Future<ApiResult<AccountDeletionStatus>> requestDeletionStatus({required bool allowCachedOfflineAccount}) =>
      readAccountDeletionForSignIn(allowCachedOfflineAccount: allowCachedOfflineAccount);

  /// The email and given name to cache for [uid]. Firebase often has no display name (Sign in with Apple
  /// shares it only once) or email, so a missing value keeps what the same account already saved; a
  /// different account never inherits the previous one's values.
  @visibleForTesting
  static ({String email, String givenName}) resolveCachedProfile({
    required String previousUid,
    required String uid,
    required String savedEmail,
    required String savedGivenName,
    String? firebaseEmail,
    String? firebaseDisplayName,
  }) {
    final sameAccount = previousUid.isNotEmpty && previousUid == uid;
    final displayName = firebaseDisplayName?.trim() ?? '';
    return (
      email: (firebaseEmail?.isNotEmpty ?? false) ? firebaseEmail! : (sameAccount ? savedEmail : ''),
      givenName: displayName.isNotEmpty ? displayName.split(' ')[0] : (sameAccount ? savedGivenName : ''),
    );
  }

  void _initializeAuthListeners() {
    _startupUid = SharedPreferencesUtil().uid;
    // The first stream event for a restored session must not restart Home.
    _user = _auth.currentUser;
    if (_user case final restored?) {
      unawaited(_admit(restored.uid));
    } else {
      SharedPreferencesUtil().closeTranscriptionChoice();
    }
    // DEBUG: Log initial state
    Logger.debug(
      'DEBUG AuthProvider: Initial currentUser=${_auth.currentUser?.uid}, isAnonymous=${_auth.currentUser?.isAnonymous}',
    );

    Future.microtask(() {
      _authStateSubscription = _auth.authStateChanges().distinct((p, n) => p?.uid == n?.uid).listen((User? user) async {
        PlatformManager.instance.analytics.bindIdentity(user?.uid);
        AuthService.instance.handleAuthUserChanged(user?.uid);
        PlayRestoreFlow.instance.accountChanged(user != null && !user.isAnonymous);
        Logger.debug(
          'DEBUG AuthProvider: authStateChanges fired - user=${user?.uid}, isAnonymous=${user?.isAnonymous}',
        );
        this.user = user;
        if (user != null && _admission != null && (!await _admit(user.uid) || _user?.uid != user.uid)) return;
        if (user == null) {
          _deletionStatus = null;
          _deletionStatusUid = null;
        }
        // Only update SharedPreferences if Firebase has a user
        // Don't clear cached credentials - allows fallback for dev builds
        if (user != null) {
          final prefs = SharedPreferencesUtil();
          final profile = resolveCachedProfile(
            previousUid: prefs.uid,
            uid: user.uid,
            savedEmail: prefs.email,
            savedGivenName: prefs.givenName,
            firebaseEmail: user.email,
            firebaseDisplayName: user.displayName,
          );
          prefs.uid = user.uid;
          prefs.email = profile.email;
          prefs.givenName = profile.givenName;
        }
        final cutoverOwner = (user != null && !user.isAnonymous) ? user.uid : null;
        unawaited(AccountCutoverRuntime.instance.bindAuthenticatedOwner(cutoverOwner));
        notifyListeners();
        await SiriIntegration.instance.accountChanged(user);
      });
      // Token refreshes are Siri-only. Keep the app's original UID-distinct
      // listener so a token refresh does not replay its auth/UI side effects.
      _siriIdTokenSubscription = _auth.idTokenChanges().listen((User? user) async {
        if (user != null) await SiriIntegration.instance.refreshSession(user);
      });
      _idTokenSubscription = _auth.idTokenChanges().distinct((p, n) => p?.uid == n?.uid).listen((User? user) async {
        PlatformManager.instance.analytics.bindIdentity(user?.uid);
        AuthService.instance.handleAuthUserChanged(user?.uid);
        PlayRestoreFlow.instance.accountChanged(user != null && !user.isAnonymous);
        if (user == null) {
          Logger.debug('User is currently signed out or the token has been revoked!');
          SharedPreferencesUtil().authToken = '';
          SharedPreferencesUtil().tokenExpirationTime = 0;
          authToken = null;
        } else {
          Logger.debug('User is signed in at ${DateTime.now()} with user ${user.uid}');
          try {
            if (_requiresReauthentication ||
                SharedPreferencesUtil().authToken.isEmpty ||
                DateTime.now().millisecondsSinceEpoch > SharedPreferencesUtil().tokenExpirationTime) {
              authToken = await AuthService.instance.getIdToken();
            }
            if (authToken != null && authToken!.isNotEmpty) {
              _requiresReauthentication = false;
            }
          } catch (e) {
            authToken = null;
            Logger.debug('Failed to get token: $e');
          }
        }
        notifyListeners();
      });
      _sessionExpiredSubscription = AuthService.instance.sessionExpiredEvents.listen((event) async {
        _requiresReauthentication = true;
        _sessionExpirationReason = event.reason;
        _sessionExpirationGeneration++;
        user = null;
        authToken = null;
        notifyListeners();
        await SiriIntegration.instance.accountChanged(null);
      });
    });
  }

  bool isSignedIn() {
    return !_requiresReauthentication && _auth.currentUser != null && !_auth.currentUser!.isAnonymous;
  }

  @visibleForTesting
  bool get hasFirebaseUser => _auth.currentUser != null && !_auth.currentUser!.isAnonymous;

  @override
  void dispose() {
    _authStateSubscription?.cancel();
    _idTokenSubscription?.cancel();
    _siriIdTokenSubscription?.cancel();
    _sessionExpiredSubscription?.cancel();
    super.dispose();
  }

  void setLoading(bool value) {
    _loading = value;
    notifyListeners();
  }

  /// True only for a local_dev build. Drives whether the dev sign-in affordance
  /// is offered at all; the authoritative gate is server-side.
  bool get isLocalDevProfile => Env.profile == AppEnvironmentProfile.localDev;

  Future<void> onLocalDevSignIn(Function() onSignIn) async {
    if (loading) return;
    setLoadingState(true);
    try {
      final credential = await AuthService.instance.signInWithLocalDevToken();
      if (credential != null && hasFirebaseUser) {
        await completeSignIn(onSignIn, credential: credential, authProvider: 'local_dev');
      } else {
        AppSnackbar.showSnackbarError('Local development sign-in did not produce a session.');
      }
    } catch (e) {
      // Surfaced verbatim: this path exists for developers, and the message
      // already says exactly what is wrong (harness down, wrong profile, no
      // emulator). Replacing it with a generic string would hide the diagnosis.
      Logger.debug('Local development sign in error: $e');
      AppSnackbar.showSnackbarError('$e');
    }
    setLoadingState(false);
  }

  /// Google's own account sheet (true) or the web flow. The native sheet answers null when the
  /// reader closed it.
  @visibleForTesting
  bool get googleUsesNativeSheet => PlatformService.isMobile && !Env.useWebAuth;

  /// Asks Google (or the web flow) for a credential. Tests stand in for the platform here.
  @visibleForTesting
  Future<UserCredential?> requestGoogleCredential() => googleUsesNativeSheet
      ? AuthService.instance.signInWithGoogleMobile()
      : AuthService.instance.authenticateWithProvider('google');

  Future<void> onGoogleSignIn(Function() onSignIn) async {
    if (!loading) {
      _abandonAppleWebFallback();
      setLoadingState(true);
      PlatformManager.instance.analytics.signInStarted('google');
      try {
        final credential = await requestGoogleCredential();
        if (credential != null && hasFirebaseUser) {
          await completeSignIn(onSignIn, credential: credential, authProvider: 'google');
        } else if (credential == null && googleUsesNativeSheet) {
          // The reader closed Google's sheet: nothing to say, the same as cancelling Apple (D2).
          PlatformManager.instance.analytics.signInFailed('google', cancelled: true);
        } else {
          PlatformManager.instance.analytics.signInFailed('google', cancelled: true);
          AppSnackbar.showSnackbarError(
            globalNavigatorKey.currentContext?.l10n.authFailedToSignInWithGoogle ??
                'Failed to sign in with Google, please try again.',
          );
        }
      } catch (e) {
        Logger.debug('OAuth Google sign in error: $e');
        PlatformManager.instance.analytics.signInFailed('google', error: e);
        if (isSignInCancellation(e)) {
          setLoadingState(false);
          return;
        }
        AppSnackbar.showSnackbarError(
          globalNavigatorKey.currentContext?.l10n.authenticationFailed ?? 'Authentication failed. Please try again.',
        );
      }
      setLoadingState(false);
    }
  }

  @visibleForTesting
  bool get appleUsesNativeSheet => PlatformService.isMobile && !Env.useWebAuth && !Platform.isAndroid;

  /// Asks Apple (or the web flow) for a credential. Tests stand in for the platform here.
  @visibleForTesting
  Future<UserCredential?> requestAppleCredential() {
    if (appleUsesNativeSheet) {
      return AuthService.instance.signInWithAppleMobile();
    }
    return AuthService.instance.authenticateWithProvider('apple');
  }

  /// Apple's web page for the same Apple team, so the same Apple ID is the same Firebase account.
  @visibleForTesting
  Future<UserCredential?> requestAppleWebCredential(ProviderLinkAuthorization authorization) =>
      AuthService.instance.authenticateWithProvider('apple', authorization: authorization);

  void _abandonAppleWebFallback() {
    final pending = _appleWebFallback;
    _appleWebFallback = null;
    pending?.cancel();
  }

  /// One web attempt after iOS refuses the native sheet with error 1000. True when it signed in,
  /// false when it failed, null when a newer tap replaced it.
  Future<bool?> _signInWithAppleWeb(Function() onSignIn) async {
    final attempt = ProviderLinkAuthorization();
    _appleWebFallback = attempt;
    attempt.addListener(() {
      if (identical(_appleWebFallback, attempt)) setLoadingState(true);
    });
    // Closing the web page reports nothing back, so the buttons stay usable while it is open.
    setLoadingState(false);
    final analytics = PlatformManager.instance.analytics;
    analytics.appleWebFallback(SignInFailureDetailErrorCode.appleWebFallbackStarted);
    var signedIn = false;
    try {
      final credential = await requestAppleWebCredential(attempt);
      if (!identical(_appleWebFallback, attempt)) return null;
      if (credential != null && hasFirebaseUser) {
        signedIn = true;
        analytics.appleWebFallback(SignInFailureDetailErrorCode.appleWebFallbackSucceeded);
        await completeSignIn(onSignIn, credential: credential, authProvider: 'apple');
      }
    } catch (e, stackTrace) {
      signedIn = false; // the caller shows the Apple error
      Logger.handle(e, stackTrace, message: 'Apple web sign in failed');
    }
    if (identical(_appleWebFallback, attempt)) _appleWebFallback = null;
    if (!signedIn) analytics.appleWebFallback(SignInFailureDetailErrorCode.appleWebFallbackFailed);
    return signedIn;
  }

  Future<void> onAppleSignIn(Function() onSignIn) async {
    if (!loading) {
      _abandonAppleWebFallback();
      setLoadingState(true);
      PlatformManager.instance.analytics.signInStarted('apple');
      try {
        final credential = await requestAppleCredential();
        if (credential != null && hasFirebaseUser) {
          await completeSignIn(onSignIn, credential: credential, authProvider: 'apple');
        } else {
          PlatformManager.instance.analytics.signInFailed('apple', cancelled: true);
          AppSnackbar.showSnackbarError(
            globalNavigatorKey.currentContext?.l10n.authFailedToSignInWithApple ??
                'Failed to sign in with Apple, please try again.',
          );
        }
      } catch (e, stackTrace) {
        PlatformManager.instance.analytics.signInFailed('apple', error: e);
        if (isSignInCancellation(e)) {
          Logger.debug('Apple sign in cancelled');
        } else {
          Logger.handle(e, stackTrace, message: 'Apple sign in failed');
          var signedIn = false;
          if (appleUsesNativeSheet && isAppleRefusal(e)) {
            final web = await _signInWithAppleWeb(onSignIn);
            if (web == null) return;
            signedIn = web;
          }
          if (!signedIn) {
            AppSnackbar.showSnackbarError(
              globalNavigatorKey.currentContext?.l10n.authAppleSignInFailedUseGoogle ??
                  "Sign in with Apple didn't work. Try again or continue with Google.",
            );
          }
        }
      }
      setLoadingState(false);
    }
  }

  Future<String?> _getIdToken() async {
    try {
      final token = await AuthService.instance.getIdToken();

      Logger.debug('Firebase token retrieved successfully');
      return token;
    } catch (e, stackTrace) {
      AppSnackbar.showSnackbarError(
        globalNavigatorKey.currentContext?.l10n.authFailedToRetrieveToken ??
            'Failed to retrieve firebase token, please try again.',
      );
      PlatformManager.instance.crashReporter.reportCrash(e, stackTrace);

      return null;
    }
  }

  @visibleForTesting
  Future<void> completeSignIn(Function() onSignIn,
      {required UserCredential credential, required String authProvider}) async {
    final token = await _getIdToken();

    if (token == null) {
      PlatformManager.instance.analytics.signInFailed(authProvider, error: StateError('token'));
    }
    if (token != null) {
      User currentUser;
      try {
        currentUser = _auth.currentUser!;
      } catch (e, stackTrace) {
        AppSnackbar.showSnackbarError(
          globalNavigatorKey.currentContext?.l10n.authUnexpectedErrorFirebase ??
              'Unexpected error signing in, Firebase error, please try again.',
        );

        PlatformManager.instance.crashReporter.reportCrash(e, stackTrace);
        return;
      }
      final newUid = currentUser.uid;
      SharedPreferencesUtil().uid = newUid;
      user = currentUser;
      if (!await _admit(newUid)) return;
      authToken = token;
      _requiresReauthentication = false;
      PlatformManager.instance.analytics.identify(
        authMethod: authProvider,
        userCreatedAt: currentUser.metadata.creationTime,
      );
      if (credential.additionalUserInfo?.isNewUser == true) {
        PlatformManager.instance.analytics.accountCreated(authProvider: authProvider);
      }
      final deletion = await checkAccountDeletion(refresh: true);
      if (_auth.currentUser?.uid != newUid) return;
      if (deletion case ApiSuccess<AccountDeletionStatus>(data: final status) when !status.pendingDeletion) {
        NotificationService.instance.saveNotificationToken();
        try {
          final timeZone = (await FlutterTimezone.getLocalTimezone()).identifier;
          unawaited(syncUserTimeZoneServer(timeZone: timeZone));
        } catch (e) {
          Logger.debug('Failed to sync device timezone: $e');
        }
      }
      notifyListeners();
      onSignIn();
    } else {
      AppSnackbar.showSnackbarError(
        globalNavigatorKey.currentContext?.l10n.authUnexpectedError ?? 'Unexpected error signing in, please try again',
      );
    }
  }

  static const termsOfServiceUrl = 'https://www.omi.me/pages/terms-of-service';
  static const privacyPolicyUrl = 'https://www.omi.me/pages/privacy';

  void openTermsOfService() {
    _launchUrl(termsOfServiceUrl);
  }

  void openPrivacyPolicy() {
    _launchUrl(privacyPolicyUrl);
  }

  void _launchUrl(String url) async {
    final uri = Uri.tryParse(url);
    if (uri == null) {
      Logger.debug('Invalid URL');
      return;
    }

    await launchUrl(uri, mode: LaunchMode.inAppBrowserView);
  }

  Future<ProviderLinkResult?> linkWithGoogle({
    String? expectedOwnerUid,
    ProviderLinkAuthorization? authorization,
  }) =>
      _linkProvider(
          () => AuthService.instance.linkWithGoogle(expectedOwnerUid: expectedOwnerUid, authorization: authorization));

  Future<ProviderLinkResult?> linkWithApple({
    String? expectedOwnerUid,
    ProviderLinkAuthorization? authorization,
  }) =>
      _linkProvider(
          () => AuthService.instance.linkWithApple(expectedOwnerUid: expectedOwnerUid, authorization: authorization));

  Future<ProviderLinkResult?> _linkProvider(Future<ProviderLinkResult?> Function() link) async {
    if (loading) return null;
    setLoading(true);
    try {
      final result = await completeProviderLinkAndMigrate(linkProvider: link, migrate: migrateAppOwnerId);
      final destination = result?.destinationSession;
      if (destination != null && AuthService.instance.isSessionSnapshotCurrent(destination)) {
        // The UID is unchanged on ordinary links, so the UID-distinct streams
        // won't publish the updated sign-in methods for the account view.
        user = _auth.currentUser;
      }
      return result;
    } finally {
      setLoading(false);
    }
  }

  Future<bool> migrateAppOwnerId(String oldId, String sourceToken, AuthSessionSnapshot destination) async {
    return await apps_api.migrateAppOwnerId(oldId, sourceToken, destination: destination);
  }
}
