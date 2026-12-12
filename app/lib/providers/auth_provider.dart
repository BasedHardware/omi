import 'dart:async';
import 'dart:io';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_timezone/flutter_timezone.dart';
import 'package:url_launcher/url_launcher.dart';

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
import 'package:omi/utils/auth/clear_user_state.dart';
import 'package:omi/utils/auth/sign_in_failure.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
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
  /// Firebase's auth client. Tests stand in for it here.
  @visibleForTesting
  FirebaseAuth get firebaseAuth => FirebaseAuth.instance;
  FirebaseAuth get _auth => firebaseAuth;

  User? user;
  String? authToken;
  bool _loading = false;
  bool _requiresReauthentication = false;
  AuthSessionExpirationReason? _sessionExpirationReason;
  int _sessionExpirationGeneration = 0;
  StreamSubscription<User?>? _authStateSubscription;
  StreamSubscription<User?>? _idTokenSubscription;
  StreamSubscription<User?>? _siriIdTokenSubscription;
  StreamSubscription<AuthSessionExpiredEvent>? _sessionExpiredSubscription;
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
    final result = await readAccountDeletionForSignIn(
      allowCachedOfflineAccount: canUseCachedAccountOffline(
        uid: uid,
        startupUid: _startupUid,
        pendingUid: prefs.getStringList(_pendingDeletionUidsKey).contains(uid) ? uid : '',
        onboardingCompleted: prefs.onboardingCompleted,
      ),
    );
    if (_auth.currentUser?.uid != uid) return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
    if (result case ApiSuccess<AccountDeletionStatus>(:final data)) {
      final pending = prefs.getStringList(_pendingDeletionUidsKey).toSet();
      final changed = data.pendingDeletion ? pending.add(uid) : pending.remove(uid);
      if (changed) await prefs.saveStringList(_pendingDeletionUidsKey, pending.toList());
    }
    return result;
  }

  void _initializeAuthListeners() {
    _startupUid = SharedPreferencesUtil().uid;
    // DEBUG: Log initial state
    Logger.debug(
      'DEBUG AuthProvider: Initial currentUser=${_auth.currentUser?.uid}, isAnonymous=${_auth.currentUser?.isAnonymous}',
    );

    Future.microtask(() {
      _authStateSubscription = _auth.authStateChanges().distinct((p, n) => p?.uid == n?.uid).listen((User? user) async {
        PlatformManager.instance.analytics.bindIdentity(user?.uid);
        AuthService.instance.handleAuthUserChanged(user?.uid);
        Logger.debug(
          'DEBUG AuthProvider: authStateChanges fired - user=${user?.uid}, isAnonymous=${user?.isAnonymous}',
        );
        this.user = user;
        if (user == null) {
          _deletionStatus = null;
          _deletionStatusUid = null;
        }
        // Only update SharedPreferences if Firebase has a user
        // Don't clear cached credentials - allows fallback for dev builds
        if (user != null) {
          SharedPreferencesUtil().uid = user.uid;
          SharedPreferencesUtil().email = user.email ?? '';
          SharedPreferencesUtil().givenName = user.displayName?.split(' ')[0] ?? '';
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
        final rootContext = globalNavigatorKey.currentContext;
        if (rootContext != null && rootContext.mounted) {
          await clearAllUserState(rootContext);
        }
        notifyListeners();
        await SiriIntegration.instance.accountChanged(null);
      });
    });
  }

  bool isSignedIn() {
    return !_requiresReauthentication && _auth.currentUser != null && !_auth.currentUser!.isAnonymous;
  }

  bool get _hasFirebaseUser => _auth.currentUser != null && !_auth.currentUser!.isAnonymous;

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

  /// Asks the local harness for a credential. Tests stand in for the harness here.
  @visibleForTesting
  Future<UserCredential?> requestLocalDevCredential() => AuthService.instance.signInWithLocalDevToken();

  Future<void> onLocalDevSignIn(Function() onSignIn) async {
    if (loading) return;
    setLoadingState(true);
    try {
      final credential = await requestLocalDevCredential();
      if (credential != null && _hasFirebaseUser) {
        await _signIn(onSignIn, credential: credential, authProvider: 'local_dev');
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

  // One Apple or Google sign-in at a time. `loading` cannot say this: these handlers never set it.
  bool _oauthSignInInFlight = false;

  // The buttons come back when a handler returns, while the app's own step may still be running,
  // so a second attempt can start then. Overlapping work is one sign-in: a group opens when an
  // attempt starts with nothing pending, closes when every attempt and every step has settled,
  // and sends at most one Sign In Completed. This only counts. It never holds a button.
  int _oauthWorkPending = 0;
  bool _oauthGroupCompleted = false;

  Future<void> _oneOAuthSignIn(Future<void> Function() attempt) async {
    if (_oauthSignInInFlight) return;
    _oauthSignInInFlight = true;
    if (_oauthWorkPending == 0) _oauthGroupCompleted = false;
    _oauthWorkPending++;
    try {
      await attempt();
    } finally {
      _oauthWorkPending--;
      _oauthSignInInFlight = false;
    }
  }

  Future<void> onGoogleSignIn(Function() onSignIn) => _oneOAuthSignIn(() => _googleSignIn(onSignIn));

  Future<void> _googleSignIn(Function() onSignIn) async {
    if (!loading) {
      setLoadingState(true);
      PlatformManager.instance.analytics.signInStarted('google');
      try {
        final credential = await requestGoogleCredential();
        if (credential != null && _hasFirebaseUser) {
          await _signIn(
            onSignIn,
            credential: credential,
            authProvider: 'google',
            completion: SignInCompletedProvider.google,
          );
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

  /// Asks Apple (or the web flow) for a credential. Tests stand in for the platform here.
  @visibleForTesting
  Future<UserCredential?> requestAppleCredential() {
    if (PlatformService.isMobile && !Env.useWebAuth && !Platform.isAndroid) {
      return AuthService.instance.signInWithAppleMobile();
    }
    return AuthService.instance.authenticateWithProvider('apple');
  }

  Future<void> onAppleSignIn(Function() onSignIn) => _oneOAuthSignIn(() => _appleSignIn(onSignIn));

  Future<void> _appleSignIn(Function() onSignIn) async {
    if (!loading) {
      setLoadingState(true);
      PlatformManager.instance.analytics.signInStarted('apple');
      try {
        final credential = await requestAppleCredential();
        if (credential != null && _hasFirebaseUser) {
          await _signIn(
            onSignIn,
            credential: credential,
            authProvider: 'apple',
            completion: SignInCompletedProvider.apple,
          );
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
          AppSnackbar.showSnackbarError(
            globalNavigatorKey.currentContext?.l10n.authAppleSignInFailedUseGoogle ??
                "Sign in with Apple didn't work. Try again or continue with Google.",
          );
        }
      }
      setLoadingState(false);
    }
  }

  /// Asks for the signed-in user's ID token. Tests stand in for the token service here.
  @visibleForTesting
  Future<String?> requestIdToken() => AuthService.instance.getIdToken();

  /// Registers this device for the signed-in account's pushes. Tests stand in for the push service here.
  @visibleForTesting
  void saveNotificationToken() => NotificationService.instance.saveNotificationToken();

  Future<String?> _getIdToken() async {
    try {
      final token = await requestIdToken();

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

  /// [completion] is set for Apple and Google only. Local development sign-in passes none and
  /// runs none of the Sign In Completed code.
  Future<void> _signIn(
    Function() onSignIn, {
    required UserCredential credential,
    required String authProvider,
    SignInCompletedProvider? completion,
  }) async {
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
      final accepted = deletion is ApiSuccess<AccountDeletionStatus> && !deletion.data.pendingDeletion;
      if (accepted) {
        saveNotificationToken();
        try {
          final timeZone = (await FlutterTimezone.getLocalTimezone()).identifier;
          unawaited(syncUserTimeZoneServer(timeZone: timeZone));
        } catch (e) {
          Logger.debug('Failed to sync device timezone: $e');
        }
      }
      notifyListeners();
      final step = onSignIn();
      if (completion != null && accepted) _completeAfterStep(step, completion, credential.user?.uid);
    } else {
      AppSnackbar.showSnackbarError(
        globalNavigatorKey.currentContext?.l10n.authUnexpectedError ?? 'Unexpected error signing in, please try again',
      );
    }
  }

  /// Sign In Completed is for an accepted account whose sign-in the app's own step took all the
  /// way: the step answers true, now or when its Future completes. Any other answer sends nothing.
  /// The step is not awaited by the handler, so an error inside it lands where it always did.
  void _completeAfterStep(Object? step, SignInCompletedProvider provider, String? signedInUid) {
    if (signedInUid == null) return;
    if (step is! Future) {
      if (step == true) _reportSignInCompleted(provider, signedInUid);
      return;
    }
    _oauthWorkPending++;
    unawaited(
      step.then((Object? done) {
        if (done == true) _reportSignInCompleted(provider, signedInUid);
      }).whenComplete(() => _oauthWorkPending--),
    );
  }

  /// Sends the one completion of this group of attempts, under the account this attempt signed in
  /// and only while that account still owns the session.
  ///
  /// Analytics moves to the account when a Firebase auth listener binds it. This never binds it
  /// itself: a bind drops every event still queued, the same as on any account change. If the
  /// listener has not come yet, the completion goes out right after it does.
  void _reportSignInCompleted(SignInCompletedProvider provider, String signedInUid) {
    bool send() {
      if (_oauthGroupCompleted || _auth.currentUser?.uid != signedInUid) return true;
      if (AnalyticsManager.currentIdentity != signedInUid) return false;
      _oauthGroupCompleted = true;
      const TypedEvents().emit(SignInCompleted(provider: provider));
      return true;
    }

    if (send()) return;
    late final VoidCallback onIdentity;
    onIdentity = () {
      AnalyticsManager.identityChanges.removeListener(onIdentity);
      // The bind clears the queue right after it notifies, so send once it is done.
      scheduleMicrotask(send);
    };
    AnalyticsManager.identityChanges.addListener(onIdentity);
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
