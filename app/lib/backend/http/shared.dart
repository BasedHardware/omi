// The shared HTTP layer for backend API calls (OAuth exchange is separate): auth header with a
// five-minute expiry buffer and forced refresh, the standard request headers,
// and the raw call path with retry and clock-skew handling.
//
// Token refresh and 401 retry are centralized here because per-caller token
// handling produced divergent auth behavior, and while a custom API base URL
// override is active the credential headers are stripped -- an override is a
// hard boundary for Authorization and account-generation headers.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:path/path.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/api_edge_throttle_telemetry.dart';
import 'package:omi/backend/http/clock_skew_detector.dart';
import 'package:omi/backend/http/http_pool_manager.dart';
import 'package:omi/backend/http/streaming_error.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/utils/app_channel.dart';
import 'package:omi/utils/id_token_claims.dart';
import 'package:omi/utils/jwt_expiry.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/storefront_region.dart';

class ApiClient {
  static const Duration requestTimeoutRead = Duration(seconds: 30);
  static const Duration requestTimeoutWrite = Duration(seconds: 300);

  static const Duration streamSetupTimeout = Duration(seconds: 60);
  static const Duration streamInactivityTimeout = Duration(seconds: 60);
  static const Duration streamTotalTimeout = Duration(seconds: 180);

  static void dispose() {
    HttpPoolManager.instance.dispose();
  }
}

class AuthTokenUnavailableException implements Exception {
  final AuthTokenResult result;
  AuthTokenUnavailableException(this.result);

  @override
  String toString() => 'AuthTokenUnavailableException(${result.runtimeType})';
}

// A connection that dies mid-request reaches callers as a bare
// http.ClientException: dart:io rewraps the socket error as
// HttpException(<OS error text>), so the SocketException type and errno are
// gone. iOS reports a network switch under an open upload as EADDRNOTAVAIL
// ("Can't assign requested address", errno 49): the socket's local address
// left with the old network.
const _droppedConnectionMessages = [
  "can't assign requested address", // EADDRNOTAVAIL (iOS)
  'cannot assign requested address', // EADDRNOTAVAIL (Android)
  'operation timed out', // ETIMEDOUT (iOS)
  'connection timed out', // ETIMEDOUT (Android)
  'no route to host', // EHOSTUNREACH
  'broken pipe', // EPIPE
  'read failed', // dart:io socket read error
  'write failed', // dart:io socket write error
  'bad_record_mac', // TLS record damaged in transit
];

// Normal-mode connectivity failures on mobile (no network, DNS failure,
// connection reset, TLS handshake during reconnect, request timeout, OS abort
// when the app backgrounds mid-upload, a network switch under an open
// connection). Reporting these to Crashlytics drowns out real signal — caller
// logs them locally and either returns null or rethrows for the upstream sync
// state machine.
bool isTransientNetworkError(Object e) {
  if (e is SocketException) return true;
  if (e is HandshakeException) return true;
  if (e is TimeoutException) return true;
  if (e is http.ClientException) {
    final message = e.message.toLowerCase();
    if (_droppedConnectionMessages.any(message.contains)) return true;
  }
  final text = e is http.ClientException ? e.message : e.toString();
  final lower = text.toLowerCase();
  return text.contains('SocketException') ||
      text.contains('HandshakeException') ||
      text.contains('TimeoutException') ||
      text.contains('Connection closed') ||
      text.contains('Connection reset') ||
      text.contains('Failed host lookup') ||
      text.contains('Network is unreachable') ||
      text.contains('Bad file descriptor') ||
      // Android leave/background mid-multipart (#4587): match the full abort
      // phrase only — a bare "ClientSoftware" token is not a connectivity signal.
      lower.contains('software caused connection abort');
}

Future<String> getAuthHeader({
  bool expireTerminalSession = true,
  AuthSessionSnapshot? sessionSnapshot,
  AuthService? authService,
  bool Function()? canSend,
}) async {
  final service = authService ?? AuthService.instance;
  void ensureCurrentOwner() {
    if (canSend?.call() == false) throw AuthTokenUnavailableException(const AuthTokenMissingUser());
  }

  // The token is stored apart from the uid. Another account's, or one that cannot be read, counts as none.
  String ownCachedToken() {
    final token = SharedPreferencesUtil().authToken;
    return idTokenMatchesOwner(token, service.signingUid ?? '') ? token : '';
  }

  ensureCurrentOwner();
  if (sessionSnapshot != null) {
    if (!service.isSessionSnapshotCurrent(sessionSnapshot)) {
      throw AuthTokenUnavailableException(const AuthTokenMissingUser());
    }
    // Capture before awaiting refresh so a later session cannot substitute its
    // token. The post-await snapshot check below binds either result to this
    // same session.
    final storedToken = ownCachedToken();
    final refreshResult = await service.refreshIdToken();
    ensureCurrentOwner();
    if (!service.isSessionSnapshotCurrent(sessionSnapshot)) {
      throw AuthTokenUnavailableException(const AuthTokenMissingUser());
    }
    switch (refreshResult) {
      case AuthTokenSuccess(:final token):
        return 'Bearer $token';
      case AuthTokenMissingToken():
        if (expireTerminalSession) {
          await service.expireSession(const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.missingToken));
        }
        throw AuthTokenUnavailableException(refreshResult);
      case AuthTokenTerminalFailure(:final code):
        if (expireTerminalSession) {
          await service.expireSession(
            AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.terminalTokenFailure, code: code),
          );
        }
        throw AuthTokenUnavailableException(refreshResult);
      case AuthTokenTransientFailure():
        final expiry = jwtExpiry(storedToken);
        if (storedToken.isNotEmpty &&
            expiry != null &&
            expiry.isAfter(DateTime.now().add(const Duration(minutes: 5)))) {
          return 'Bearer $storedToken';
        }
        throw AuthTokenUnavailableException(refreshResult);
      case _:
        throw AuthTokenUnavailableException(refreshResult);
    }
  }

  if (!service.isSignedIn()) {
    throw AuthTokenUnavailableException(const AuthTokenMissingUser());
  }
  final account = service.signingUid;

  final storedToken = ownCachedToken();
  // The token's own exp outranks the cached copy: #11694 saw clients present a
  // three-day-dead token because the cached expiry had advanced without it.
  final expiry =
      jwtExpiry(storedToken) ?? DateTime.fromMillisecondsSinceEpoch(SharedPreferencesUtil().tokenExpirationTime);
  bool hasAuthToken = storedToken.isNotEmpty;

  bool isExpirationDateValid = !(expiry.isBefore(DateTime.now()) ||
      expiry.isAtSameMomentAs(DateTime.fromMillisecondsSinceEpoch(0)) ||
      (expiry.isBefore(DateTime.now().add(const Duration(minutes: 5))) && expiry.isAfter(DateTime.now())));

  if (!hasAuthToken || !isExpirationDateValid) {
    final refreshResult = await service.refreshIdToken();
    ensureCurrentOwner();
    // The request belongs to the account that started it, whoever is signed in after the refresh.
    if (service.signingUid != account) throw AuthTokenUnavailableException(const AuthTokenMissingUser());
    switch (refreshResult) {
      case AuthTokenSuccess(:final token):
        SharedPreferencesUtil().authToken = token;
        return 'Bearer $token';
      case AuthTokenTransientFailure():
        if (expiry.isBefore(DateTime.now())) {
          // Preserve a still-valid token during transient refresh trouble, but
          // never reuse one whose expiration has already passed.
          SharedPreferencesUtil().dropExpiredAuthToken();
        }
        break;
      case AuthTokenMissingUser():
        throw AuthTokenUnavailableException(refreshResult);
      case AuthTokenMissingToken():
        if (expireTerminalSession) {
          await service.expireSession(
            const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.missingToken),
          );
        }
        throw AuthTokenUnavailableException(refreshResult);
      case AuthTokenTerminalFailure(:final code):
        if (expireTerminalSession) {
          await service.expireSession(
            AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.terminalTokenFailure, code: code),
          );
        }
        throw AuthTokenUnavailableException(refreshResult);
    }
    hasAuthToken = ownCachedToken().isNotEmpty;
    if (!hasAuthToken) throw AuthTokenUnavailableException(refreshResult);
  }

  if (!hasAuthToken) throw AuthTokenUnavailableException(const AuthTokenMissingToken());
  return 'Bearer ${ownCachedToken()}';
}

/// Builds common headers for API and WebSocket requests
/// Centralizes header logic for easy maintenance and consistency
/// Automatically adds Authorization header if required
Future<Map<String, String>> buildHeaders({
  required bool requireAuthCheck,
  Map<String, String> fromHeaders = const {},
  bool expireTerminalSession = true,
  String? url,
  String? method,
  bool forWebSocket = false,
  AuthSessionSnapshot? sessionSnapshot,
  AuthService? authService,
  bool Function()? canSend,
}) async {
  final effectiveAuthCheck = shouldHonorRequestedOmiAuth(
    requested: requireAuthCheck,
    customBackendActive: Env.hasApiBaseUrlOverride,
    url: url,
  );
  final headers = <String, String>{
    'X-Request-Start-Time': (DateTime.now().millisecondsSinceEpoch / 1000).toString(),
    'X-App-Platform': PlatformManager.instance.platform,
    'X-Device-Id-Hash': PlatformManager.instance.deviceIdHash,
    'X-App-Version': PlatformManager.instance.appVersion,
    'X-Omi-Plan-Identity': '1',
    'X-App-Build': PlatformManager.instance.appBuild,
    appChannelHeader: currentAppChannel().wire,
    if (storefrontRegion() case final region?) storefrontRegionHeader: region,
    ...fromHeaders,
  };

  // `fromHeaders` is used by older callers and may itself contain credentials.
  // Treat the override as a hard boundary for every header source, including
  // multipart/custom callers. Official Omi destinations remain explicitly
  // trusted while an override is active.
  if (Env.hasApiBaseUrlOverride && (url == null || !shouldAttachOmiCredentials(url))) {
    headers.removeWhere(
        (name, _) => name.toLowerCase() == 'authorization' || name.toLowerCase() == 'x-account-generation');
  }

  if (shouldAttachAccountGenerationHeader(
    url: url,
    method: method,
    requireAuthCheck: effectiveAuthCheck,
    forWebSocket: forWebSocket,
  )) {
    final accountGeneration = AccountCutoverRuntime.instance.control.accountGeneration;
    // Generation-zero remains compatible without the header; positive generations
    // must present matching metadata on mutating Omi API requests / product WS.
    if (accountGeneration > 0) {
      headers['X-Account-Generation'] = accountGeneration.toString();
    }
  }

  if (effectiveAuthCheck) {
    // Authenticated requests must never degrade into anonymous traffic. A
    // typed exception stops the request before it reaches the network.
    headers['Authorization'] = await getAuthHeader(
      expireTerminalSession: expireTerminalSession,
      sessionSnapshot: sessionSnapshot,
      authService: authService,
      canSend: canSend,
    );
  }

  return headers;
}

@visibleForTesting
String normalizeOmiApiUrlForHostMatch(String url) {
  // HTTP helpers and product sockets share one API host; compare scheme-neutrally
  // so `wss://` listen URLs still count as Omi API traffic.
  return url
      .replaceFirst(RegExp(r'^https://', caseSensitive: false), '')
      .replaceFirst(RegExp(r'^http://', caseSensitive: false), '')
      .replaceFirst(RegExp(r'^wss://', caseSensitive: false), '')
      .replaceFirst(RegExp(r'^ws://', caseSensitive: false), '');
}

bool _isRequiredAuthCheck(String url) {
  if (shouldAttachOmiCredentials(url)) return true;
  // A runtime override is a separate trust boundary. Never send the user's
  // Omi credential to it, even when it happens to share a path with the
  // configured API base URL.
  if (Env.hasApiBaseUrlOverride) return false;
  final base = Env.apiBaseUrl;
  if (base != null && base.isNotEmpty) {
    final normalizedUrl = normalizeOmiApiUrlForHostMatch(url);
    final normalizedBase = normalizeOmiApiUrlForHostMatch(base);
    if (normalizedBase.isNotEmpty && normalizedUrl.contains(normalizedBase)) {
      return true;
    }
  }
  return false;
}

/// Omi credentials are scoped to Omi-owned product API authorities. Hostname
/// parsing avoids substring matches such as `api.omi.me.attacker.example`.
/// A debug hermetic journey may additionally trust its registered loopback
/// fixture; that registry stays empty for user-configured overrides.
@visibleForTesting
bool shouldAttachOmiCredentials(String url) {
  final uri = Uri.tryParse(url);
  if (uri == null || uri.host.isEmpty) return false;
  if (Env.debugTrustedFixtureAuthority(uri)) return true;
  if (!{'https', 'wss'}.contains(uri.scheme.toLowerCase())) return false;
  return {'api.omi.me', 'api.omiapi.com'}.contains(uri.host.toLowerCase());
}

/// Central guard for callers that historically requested auth unconditionally.
/// A custom backend remains credential-free, while explicit calls to an
/// official Omi authority (such as the agent VM) retain authentication.
bool shouldHonorRequestedOmiAuth({required bool requested, required bool customBackendActive, String? url}) {
  if (!requested) return false;
  if (!customBackendActive) return true;
  return url != null && shouldAttachOmiCredentials(url);
}

const _mutatingHttpMethods = {'POST', 'PUT', 'PATCH', 'DELETE'};

/// `X-Account-Generation` is only for authenticated Omi API mutation traffic and
/// product WebSocket admission — never arbitrary third-party hosts (e.g. zip CDN).
@visibleForTesting
bool shouldAttachAccountGenerationHeader({
  String? url,
  String? method,
  required bool requireAuthCheck,
  bool forWebSocket = false,
}) {
  if (!requireAuthCheck) return false;
  if (url != null && url.isNotEmpty && !_isRequiredAuthCheck(url)) return false;
  if (forWebSocket) return true;
  if (method == null || method.isEmpty) return false;
  return _mutatingHttpMethods.contains(method.toUpperCase());
}

Future<http.StreamedResponse> makeRawApiCall({
  required String url,
  required String method,
  Map<String, String> headers = const {},
  String body = '',
  bool signOutOn401 = true,
  Future<void>? abortTrigger,
  Duration timeout = const Duration(minutes: 5),
  AuthSessionSnapshot? sessionSnapshot,
  AuthService? authService,
  Future<http.StreamedResponse> Function(http.Request request)? sendStreaming,
}) async {
  final service = authService ?? AuthService.instance;
  final send = sendStreaming ?? (request) => HttpPoolManager.instance.sendStreaming(request, timeout: timeout);
  if (sessionSnapshot != null && !service.isSessionSnapshotCurrent(sessionSnapshot)) {
    return _authUnavailableStreamedResponse();
  }
  final requireAuthCheck = _isRequiredAuthCheck(url) || sessionSnapshot != null;
  final canSend = _whileSignedIn(requireAuthCheck: requireAuthCheck, auth: service);
  try {
    var builtHeaders = await buildHeaders(
      requireAuthCheck: requireAuthCheck,
      fromHeaders: headers,
      expireTerminalSession: signOutOn401,
      url: url,
      method: method,
      sessionSnapshot: sessionSnapshot,
      authService: service,
      canSend: canSend,
    );
    if (sessionSnapshot != null && !service.isSessionSnapshotCurrent(sessionSnapshot)) {
      return _authUnavailableStreamedResponse();
    }
    var request = _buildStreamingRequest(url, builtHeaders, body, method, abortTrigger);
    var response = await send(request);
    if (sessionSnapshot != null && !service.isSessionSnapshotCurrent(sessionSnapshot)) {
      await _discardStaleResponse(response);
      return _authUnavailableStreamedResponse();
    }
    if (requireAuthCheck && response.statusCode == 401) {
      response = await refreshAndReplayAfter401(
        firstResponse: response,
        sentAuthorization: builtHeaders['Authorization'],
        statusCode: (value) => value.statusCode,
        disposeUnauthorizedResponse: _drainStreamedResponse,
        disposeStaleResponse: _discardStaleResponse,
        expireTerminalSession: signOutOn401,
        authService: service,
        sessionSnapshot: sessionSnapshot,
        canSend: canSend,
        replay: () async {
          if (sessionSnapshot != null && !service.isSessionSnapshotCurrent(sessionSnapshot)) {
            throw AuthTokenUnavailableException(const AuthTokenMissingUser());
          }
          builtHeaders = await buildHeaders(
            requireAuthCheck: true,
            fromHeaders: headers,
            expireTerminalSession: signOutOn401,
            url: url,
            method: method,
            sessionSnapshot: sessionSnapshot,
            authService: service,
            canSend: canSend,
          );
          if (sessionSnapshot != null && !service.isSessionSnapshotCurrent(sessionSnapshot)) {
            throw AuthTokenUnavailableException(const AuthTokenMissingUser());
          }
          request = _buildStreamingRequest(url, builtHeaders, body, method, abortTrigger);
          return send(request);
        },
      );
      if (response.statusCode == 401) return _authUnavailableStreamedResponse();
    }
    if (requireAuthCheck && response.statusCode == HttpStatus.forbidden) {
      // The fence is in the body; read it once and hand the caller an
      // equivalent response.
      final materialized = await _materializeErrorResponse(response);
      if (sessionSnapshot != null && !service.isSessionSnapshotCurrent(sessionSnapshot)) {
        return _authUnavailableStreamedResponse();
      }
      await _expireSessionIfAccountDeleted(materialized.statusCode, materialized.body,
          sentAuthorization: builtHeaders['Authorization'], authService: service);
      return http.StreamedResponse(
        Stream<List<int>>.value(materialized.bodyBytes),
        materialized.statusCode,
        contentLength: materialized.bodyBytes.length,
        request: response.request,
        headers: materialized.headers,
        reasonPhrase: materialized.reasonPhrase,
      );
    }
    return response;
  } on AuthTokenUnavailableException catch (e) {
    if (sessionSnapshot == null || service.isSessionSnapshotCurrent(sessionSnapshot)) {
      await _handleAuthUnavailable(e, expireTerminalSession: signOutOn401);
    }
    Logger.debug('Authenticated raw request blocked before send: ${e.result.runtimeType}');
    return _authUnavailableStreamedResponse();
  }
}

http.Request _buildStreamingRequest(
  String url,
  Map<String, String> headers,
  String body,
  String method,
  Future<void>? abortTrigger,
) {
  final request = http.AbortableRequest(method, Uri.parse(url), abortTrigger: abortTrigger);
  request.headers.addAll(headers);
  if (method != 'GET' && body.isNotEmpty) {
    request.headers['Content-Type'] = 'application/json';
    request.body = body;
  }
  return request;
}

Future<void> _discardStaleResponse(http.StreamedResponse response) async {
  try {
    final subscription = response.stream.listen(null, onError: (Object _, StackTrace __) {});
    // Discarded bodies need no connection-reuse drain. Cancel immediately,
    // and bound provider cleanup so a stalled stream cannot hold the caller.
    await subscription.cancel().timeout(const Duration(seconds: 1));
  } catch (e) {
    Logger.debug('Failed to cancel stale response: ${e.runtimeType}');
  }
}

Future<void> _drainStreamedResponse(http.StreamedResponse response) async {
  try {
    await response.stream.drain<void>();
  } catch (e) {
    Logger.debug('Failed to drain unauthorized response: ${e.runtimeType}');
  }
}

@visibleForTesting
Future<void> drainStreamedResponseForTesting(http.StreamedResponse response) => _drainStreamedResponse(response);

http.StreamedResponse _authUnavailableStreamedResponse() =>
    http.StreamedResponse(const Stream<List<int>>.empty(), 401, reasonPhrase: 'Authentication unavailable');

void _checkClockSkewResponse(http.Response response) {
  ClockSkewDetector.instance.checkResponse(response);
}

Future<http.Response> _materializeErrorResponse(http.StreamedResponse response) async {
  try {
    return await http.Response.fromStream(response);
  } catch (e) {
    // Preserve the quota/error sentinel even when the provider resets a
    // truncated response before the body can be read.
    Logger.debug('Failed to materialize streaming error response: ${e.runtimeType}');
    return http.Response('{}', response.statusCode, reasonPhrase: response.reasonPhrase, headers: response.headers);
  }
}

/// The backend's deleted-account fence (`enforce_account_deletion_http_access`):
/// every request of an account whose deletion wipe is pending or failed is
/// answered 403 with this `detail.code`; WebSockets close with
/// [accountDeletionWebSocketCloseCode]. Nothing the app can do with that
/// account succeeds, so the session is terminal and the user goes back to
/// sign-in instead of being walked into dead-end prompts (the forced
/// language sheet whose save then fails).
const String accountDeletionInProgressCode = 'account_deletion_in_progress';

/// Both codes of that fence. The first is a deletion that can still be undone.
const Set<String> accountDeletionCodes = {'account_pending_deletion', accountDeletionInProgressCode};
const int accountDeletionWebSocketCloseCode = 4005;

/// The wipe status carried by a deleted-account 403 body, or null when
/// [body] is any other response.
String? accountDeletionStatusOf(String body) {
  if (body.isEmpty) return null;
  try {
    final decoded = jsonDecode(body);
    if (decoded is! Map) return null;
    final detail = decoded['detail'];
    if (detail is! Map || detail['code'] != accountDeletionInProgressCode) return null;
    return detail['status']?.toString() ?? '';
  } on FormatException {
    return null;
  }
}

/// Expires the session (once; [AuthService.expireSession] is idempotent) when
/// a 403 is the deleted-account fence. Any other 403 is left to the caller, and so is one that
/// answers a request ([sentAuthorization]) of an account no longer signed in.
Future<void> _expireSessionIfAccountDeleted(int statusCode, String body,
    {required String? sentAuthorization, AuthService? authService, void Function()? beforeExpire}) async {
  if (statusCode != HttpStatus.forbidden) return;
  final status = accountDeletionStatusOf(body);
  if (status == null) return;
  beforeExpire?.call();
  final service = authService ?? AuthService.instance;
  if (_signedForAnother(service, sentAuthorization)) return;
  Logger.debug('Account deletion in progress (wipe status: $status): expiring the session');
  await service.expireSession(
    AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.accountDeleted, code: status),
  );
}

Future<void> _handleAuthUnavailable(
  AuthTokenUnavailableException exception, {
  required bool expireTerminalSession,
  AuthService? authService,
}) async {
  if (!expireTerminalSession) return;
  final event = switch (exception.result) {
    AuthTokenMissingUser() => null,
    AuthTokenMissingToken() => const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.missingToken),
    AuthTokenTerminalFailure(:final code) => AuthSessionExpiredEvent(
        reason: AuthSessionExpirationReason.terminalTokenFailure,
        code: code,
      ),
    _ => null,
  };
  if (event != null) await (authService ?? AuthService.instance).expireSession(event);
}

/// Whether [token], or a header that carries it, was issued to an account other than the one signed in now.
bool _signedForAnother(AuthService service, String? token) {
  final account = idTokenAccount((token ?? '').replaceFirst('Bearer ', ''));
  if (account == null) return false;
  final signedIn = service.signingUid;
  return signedIn != null && signedIn != account;
}

/// The [canSend] of a request that carries the sign-in: it ends when the account signed in now leaves
/// ([AuthService.sameSession]), or earlier when the caller's own [canSend] says so. Take it before the first wait.
bool Function()? _whileSignedIn({required bool requireAuthCheck, AuthService? auth, bool Function()? canSend}) {
  if (!requireAuthCheck) return canSend;
  final sameSession = (auth ?? AuthService.instance).sameSession();
  return () => sameSession() && canSend?.call() != false;
}

void _requireSender(bool Function()? canSend) {
  if (canSend?.call() == false) throw AuthTokenUnavailableException(const AuthTokenMissingUser());
}

/// [sentAuthorization] is the header of the first try. The repeat is signed by whoever is signed in
/// by then, so it goes out only while that is still the same account.
@visibleForTesting
Future<T> refreshAndReplayAfter401<T>({
  required T firstResponse,
  required String? sentAuthorization,
  required int Function(T response) statusCode,
  required Future<T> Function() replay,
  required bool expireTerminalSession,
  Future<void> Function(T response)? disposeUnauthorizedResponse,
  Future<void> Function(T response)? disposeStaleResponse,
  AuthService? authService,
  void Function(AuthTokenResult refresh)? onAuthRefresh,
  AuthSessionSnapshot? sessionSnapshot,
  bool Function()? canSend,
}) async {
  final service = authService ?? AuthService.instance;
  bool snapshotChanged() => sessionSnapshot != null && !service.isSessionSnapshotCurrent(sessionSnapshot);
  bool sessionChanged() =>
      snapshotChanged() || canSend?.call() == false || _signedForAnother(service, sentAuthorization);
  Future<void> expireIfCurrent(AuthSessionExpiredEvent event) async {
    if (expireTerminalSession && !sessionChanged()) await service.expireSession(event);
  }

  await disposeUnauthorizedResponse?.call(firstResponse);
  if (sessionChanged()) {
    service.recordAuthenticatedRequest401(recovered: false, outcome: 'session_changed');
    return firstResponse;
  }
  final refresh = await service.refreshIdToken();
  if (sessionChanged()) {
    service.recordAuthenticatedRequest401(recovered: false, outcome: 'session_changed');
    return firstResponse;
  }
  onAuthRefresh?.call(refresh);
  switch (refresh) {
    case AuthTokenSuccess():
      if (sessionChanged()) {
        service.recordAuthenticatedRequest401(recovered: false, outcome: 'session_changed');
        return firstResponse;
      }
      late T replayed;
      try {
        replayed = await replay();
      } catch (_) {
        service.recordAuthenticatedRequest401(recovered: false, outcome: 'replay_failed');
        rethrow;
      }
      if (snapshotChanged()) {
        service.recordAuthenticatedRequest401(recovered: false, outcome: 'session_changed');
        await (disposeStaleResponse ?? disposeUnauthorizedResponse)?.call(replayed);
        return firstResponse;
      }
      final recovered = statusCode(replayed) != 401;
      if (!recovered) await disposeUnauthorizedResponse?.call(replayed);
      service.recordAuthenticatedRequest401(
        recovered: recovered,
        outcome: recovered ? 'refresh_succeeded' : 'backend_rejected_refreshed_token',
      );
      if (!recovered) {
        await expireIfCurrent(
          const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.backendRejectedRefreshedToken),
        );
      }
      return replayed;
    case AuthTokenTransientFailure():
      service.recordAuthenticatedRequest401(recovered: false, outcome: 'refresh_transient_failure');
      return firstResponse;
    case AuthTokenMissingUser():
      service.recordAuthenticatedRequest401(recovered: false, outcome: 'missing_user');
      await expireIfCurrent(const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.missingUser));
      return firstResponse;
    case AuthTokenMissingToken():
      service.recordAuthenticatedRequest401(recovered: false, outcome: 'missing_token');
      await expireIfCurrent(const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.missingToken));
      return firstResponse;
    case AuthTokenTerminalFailure(:final code):
      service.recordAuthenticatedRequest401(recovered: false, outcome: 'terminal_token_failure');
      await expireIfCurrent(
        AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.terminalTokenFailure, code: code),
      );
      return firstResponse;
  }
}

/// Uncaught send used by both [makeApiCall] and [executeApi]. Throws on
/// transport/auth failure so the typed path can keep the cause; the legacy
/// wrapper below is the only place those become null.
///
/// Production API, not test-only: [executeApi] (the typed ApiResult entry)
/// calls it directly, and the typed path must preserve the thrown cause.
Future<http.Response> sendUncaughtApiCall({
  required String url,
  required Map<String, String> headers,
  required String body,
  required String method,
  Duration? timeout,
  int? retries,
  bool retryServerErrors = true,
  bool signOutOn401 = true,
  bool shareGet = true,
  ApiExecutionSeams? execution,
  bool Function()? canSend,
  void Function(AuthTokenResult refresh)? onAuthRefresh,
}) async {
  // An injected transport brings its own sign-in, and its caller the check.
  final requireAuthCheck = execution == null && _isRequiredAuthCheck(url);
  final sameSession = _whileSignedIn(requireAuthCheck: requireAuthCheck);
  final callerCanSend = canSend;
  canSend = () => sameSession?.call() != false && callerCanSend?.call() != false;
  void ensureCurrentOwner() => _requireSender(canSend);

  ensureCurrentOwner();
  if (execution != null) {
    var builtHeaders = await execution.headers(ApiRequest(url: url, method: method, headers: headers, body: body));
    ensureCurrentOwner();
    var response = await execution.transport(ApiRequest(url: url, method: method, headers: builtHeaders, body: body));
    if (response.statusCode == 401) {
      ensureCurrentOwner();
      response = await refreshAndReplayAfter401(
        firstResponse: response,
        sentAuthorization: builtHeaders['Authorization'],
        statusCode: (value) => value.statusCode,
        expireTerminalSession: signOutOn401,
        authService: execution.auth,
        canSend: canSend,
        onAuthRefresh: onAuthRefresh,
        replay: () async {
          builtHeaders = await execution.headers(ApiRequest(url: url, method: method, headers: headers, body: body));
          ensureCurrentOwner();
          return execution.transport(ApiRequest(url: url, method: method, headers: builtHeaders, body: body));
        },
      );
    }
    await _expireSessionIfAccountDeleted(response.statusCode, response.body,
        sentAuthorization: builtHeaders['Authorization'],
        authService: execution.auth,
        beforeExpire: ensureCurrentOwner);
    return response;
  }

  Map<String, String> builtHeaders = await buildHeaders(
    requireAuthCheck: requireAuthCheck,
    fromHeaders: headers,
    expireTerminalSession: signOutOn401,
    url: url,
    method: method,
    canSend: canSend,
  );

  final effectiveTimeout = timeout ?? (method == 'GET' ? ApiClient.requestTimeoutRead : ApiClient.requestTimeoutWrite);
  final effectiveRetries = retries ?? 1;

  http.Response response = await HttpPoolManager.instance.send(
    () {
      ensureCurrentOwner();
      return _buildRequest(url, builtHeaders, body, method);
    },
    timeout: effectiveTimeout,
    retries: effectiveRetries,
    retryServerErrors: retryServerErrors,
    shareGet: shareGet,
  );

  if (requireAuthCheck && response.statusCode == 401) {
    ensureCurrentOwner();
    response = await refreshAndReplayAfter401(
      firstResponse: response,
      sentAuthorization: builtHeaders['Authorization'],
      statusCode: (value) => value.statusCode,
      expireTerminalSession: signOutOn401,
      canSend: canSend,
      onAuthRefresh: onAuthRefresh,
      replay: () async {
        builtHeaders = await buildHeaders(
          requireAuthCheck: true,
          fromHeaders: headers,
          expireTerminalSession: signOutOn401,
          url: url,
          method: method,
          canSend: canSend,
        );
        return HttpPoolManager.instance.send(
          () {
            ensureCurrentOwner();
            return _buildRequest(url, builtHeaders, body, method);
          },
          timeout: effectiveTimeout,
          retries: 0,
          shareGet: shareGet,
        );
      },
    );
  }
  if (requireAuthCheck) {
    await _expireSessionIfAccountDeleted(response.statusCode, response.body,
        sentAuthorization: builtHeaders['Authorization'], beforeExpire: ensureCurrentOwner);
  }

  _checkClockSkewResponse(response);
  // What an account read is of no use to the next one. How a write ended still is, to whoever recorded it.
  // The caller's own [canSend] is a condition for sending only: it can change while the account stays.
  if (method == 'GET' && response.statusCode < 300) _requireSender(sameSession);
  return response;
}

/// A caller that owns bounded diagnostics can distinguish null responses
/// without receiving an exception containing a URL or a response body.
enum ApiNoResponse { authUnavailable, timeout, connection, unexpected }

Future<http.Response?> makeApiCall({
  required String url,
  required Map<String, String> headers,
  required String body,
  required String method,
  Duration? timeout,
  int? retries,
  bool retryServerErrors = true,
  bool signOutOn401 = true,
  bool shareGet = true,
  ApiExecutionSeams? execution,
  bool Function()? canSend,
  void Function(ApiNoResponse)? onNoResponse,
}) async {
  try {
    return await sendUncaughtApiCall(
      url: url,
      headers: headers,
      body: body,
      method: method,
      timeout: timeout,
      retries: retries,
      retryServerErrors: retryServerErrors,
      signOutOn401: signOutOn401,
      shareGet: shareGet,
      execution: execution,
      canSend: canSend,
    );
  } on AuthTokenUnavailableException catch (e) {
    await _handleAuthUnavailable(e,
        expireTerminalSession: signOutOn401 && (canSend?.call() ?? true), authService: execution?.auth);
    onNoResponse?.call(ApiNoResponse.authUnavailable);
    Logger.debug('Authenticated HTTP request blocked before send: ${e.result.runtimeType}');
    return null;
  } catch (e, stackTrace) {
    Logger.debug('HTTP request failed: ${e.runtimeType}, $stackTrace');
    if (onNoResponse != null) {
      onNoResponse(e is TimeoutException
          ? ApiNoResponse.timeout
          : isTransientNetworkError(e) || e is http.ClientException
              ? ApiNoResponse.connection
              : ApiNoResponse.unexpected);
    } else if (!isTransientNetworkError(e)) {
      PlatformManager.instance.crashReporter.reportCrash(e, stackTrace, userAttributes: {'method': method});
    }
    return null;
  }
}

http.Request _buildRequest(String url, Map<String, String> headers, String body, String method) {
  final request = http.Request(method, Uri.parse(url));
  request.headers.addAll(headers);
  if (method != 'GET' && body.isNotEmpty) {
    request.headers['Content-Type'] = 'application/json';
    request.body = body;
  }
  return request;
}

/// Reads the Omi list-truncation header from a backend response.
///
/// The header name is case-insensitive because `package:http` may preserve
/// the server's casing, and the value is the literal string `"true"`.
bool isOmiListTruncated(http.Response? response) {
  if (response == null) return false;
  for (final entry in response.headers.entries) {
    if (entry.key.toLowerCase() == 'x-omi-list-truncated' && entry.value == 'true') {
      return true;
    }
  }
  return false;
}

Future<http.StreamedResponse> _sendMultipartWithProgress(
  http.MultipartRequest request,
  UploadProgressCallback? onProgress,
) async {
  if (onProgress == null) {
    return HttpPoolManager.instance.sendStreaming(request);
  }

  final totalBytes = request.contentLength;
  int bytesSent = 0;
  final startTime = DateTime.now();

  final originalStream = request.finalize();
  final progressStream = originalStream.transform(
    StreamTransformer<List<int>, List<int>>.fromHandlers(
      handleData: (data, sink) {
        sink.add(data);
        bytesSent += data.length;
        final elapsed = DateTime.now().difference(startTime).inMilliseconds / 1000.0;
        final speed = elapsed > 0.3 ? (bytesSent / 1024.0) / elapsed : 0.0;
        onProgress(bytesSent, totalBytes, speed);
      },
    ),
  );

  final abortTrigger = request is http.Abortable ? (request as http.Abortable).abortTrigger : null;
  final streamedRequest = abortTrigger == null
      ? http.StreamedRequest(request.method, request.url)
      : http.AbortableStreamedRequest(request.method, request.url, abortTrigger: abortTrigger);
  streamedRequest.headers.addAll(request.headers);
  streamedRequest.contentLength = totalBytes;

  final subscription = progressStream.listen(
    streamedRequest.sink.add,
    onError: (Object e, StackTrace st) {
      streamedRequest.sink.addError(e, st);
      streamedRequest.sink.close();
    },
    onDone: streamedRequest.sink.close,
    cancelOnError: true,
  );

  try {
    return await HttpPoolManager.instance.sendStreaming(streamedRequest);
  } finally {
    // Keep cleanup on the caller's future so a handled send failure does not
    // also escape through an unobserved whenComplete future.
    await subscription.cancel();
  }
}

/// Calls [onBody] as its first body byte is handed over, after the connection is made. The HTTP client offers
/// nothing later. If it throws, no byte of the body goes out.
class _ObservedUpload extends http.MultipartRequest with http.Abortable {
  _ObservedUpload(super.method, super.url, this.onBody, {this.abortTrigger});

  final void Function() onBody;
  @override
  final Future<void>? abortTrigger;

  @override
  http.ByteStream finalize() {
    var started = false;
    return http.ByteStream(super.finalize().map((bytes) {
      if (!started) onBody();
      started = true;
      return bytes;
    }));
  }
}

Future<http.MultipartRequest> _buildMultipartRequest({
  required String url,
  required List<File> files,
  required Map<String, String> headers,
  required Map<String, String> fields,
  required String fileFieldName,
  required String method,
  Future<void>? abortTrigger,
  Map<String, File> namedFiles = const {},
  Map<String, List<int>> wireBytes = const {},
  void Function()? onBody,
}) async {
  // Abortable when a trigger is supplied: an abandoned POST (setup deadline
  // expired) must not keep running server-side, or a user retry submits the
  // same turn twice. http 1.6 exposes this via AbortableMultipartRequest.
  var request = onBody != null
      ? _ObservedUpload(method, Uri.parse(url), onBody, abortTrigger: abortTrigger)
      : abortTrigger == null
          ? http.MultipartRequest(method, Uri.parse(url))
          : http.AbortableMultipartRequest(method, Uri.parse(url), abortTrigger: abortTrigger);
  request.headers.addAll(headers);
  request.fields.addAll(fields);

  for (var file in files) {
    final replacement = wireBytes[file.path];
    if (replacement != null) {
      request.files.add(http.MultipartFile.fromBytes(fileFieldName, replacement, filename: basename(file.path)));
      continue;
    }
    var stream = http.ByteStream(file.openRead());
    var length = await file.length();
    var multipartFile = http.MultipartFile(fileFieldName, stream, length, filename: basename(file.path));
    request.files.add(multipartFile);
  }
  for (var entry in namedFiles.entries) {
    var length = await entry.value.length();
    var stream = http.ByteStream(entry.value.openRead());
    request.files.add(http.MultipartFile(entry.key, stream, length, filename: basename(entry.value.path)));
  }

  return request;
}

typedef UploadProgressCallback = void Function(int bytesSent, int totalBytes, double speedKBps);

/// The upload send has a header timeout, but the body read had none: a socket
/// that dies after the headers would hold the upload lane (and its transfer
/// pass) forever. Bodies here are small JSON acknowledgements.
const multipartBodyReadTimeout = Duration(minutes: 2);

Future<http.Response> _readMultipartBody(http.StreamedResponse response) =>
    http.Response.fromStream(response).timeout(multipartBodyReadTimeout);

Future<http.Response> makeMultipartApiCall({
  required String url,
  required List<File> files,
  Map<String, String> headers = const {},
  Map<String, String> Function()? headersAtSend,
  Map<String, String> fields = const {},
  String fileFieldName = 'files',
  String method = 'POST',
  UploadProgressCallback? onUploadProgress,
  Future<void>? abortTrigger,
  Map<String, File> namedFiles = const {},
  Map<String, List<int>> wireBytes = const {},
  void Function() Function(int bytes)? onAttemptBody,
  bool Function()? canSend,
}) async {
  final requireAuthCheck = _isRequiredAuthCheck(url);
  canSend = _whileSignedIn(requireAuthCheck: requireAuthCheck, canSend: canSend);
  Future<http.Response> send(http.MultipartRequest request) async {
    _requireSender(canSend);
    if (headersAtSend != null) request.headers.addAll(headersAtSend());
    final finish = onAttemptBody?.call(request.contentLength);
    try {
      return await _readMultipartBody(await _sendMultipartWithProgress(request, onUploadProgress));
    } finally {
      finish?.call();
    }
  }

  try {
    Map<String, String> builtHeaders = await buildHeaders(
      requireAuthCheck: requireAuthCheck,
      fromHeaders: headers,
      url: url,
      method: method,
      canSend: canSend,
    );

    var request = await _buildMultipartRequest(
      url: url,
      files: files,
      headers: builtHeaders,
      fields: fields,
      fileFieldName: fileFieldName,
      method: method,
      abortTrigger: abortTrigger,
      namedFiles: namedFiles,
      wireBytes: wireBytes,
    );

    var response = await send(request);

    if (requireAuthCheck && response.statusCode == 401) {
      response = await refreshAndReplayAfter401(
        firstResponse: response,
        sentAuthorization: builtHeaders['Authorization'],
        statusCode: (value) => value.statusCode,
        expireTerminalSession: true,
        canSend: canSend,
        replay: () async {
          builtHeaders = await buildHeaders(
              requireAuthCheck: true, fromHeaders: headers, url: url, method: method, canSend: canSend);
          request = await _buildMultipartRequest(
            url: url,
            files: files,
            headers: builtHeaders,
            fields: fields,
            fileFieldName: fileFieldName,
            method: method,
            abortTrigger: abortTrigger,
            namedFiles: namedFiles,
            wireBytes: wireBytes,
          );
          return send(request);
        },
      );
    }
    if (requireAuthCheck) {
      await _expireSessionIfAccountDeleted(response.statusCode, response.body,
          sentAuthorization: builtHeaders['Authorization']);
    }

    _checkClockSkewResponse(response);
    return response;
  } on AuthTokenUnavailableException catch (e) {
    await _handleAuthUnavailable(e, expireTerminalSession: true);
    Logger.debug('Authenticated multipart request blocked before send: ${e.result.runtimeType}');
    return http.Response('', 401, reasonPhrase: 'Authentication unavailable');
  } catch (e, stackTrace) {
    Logger.debug('Multipart HTTP request failed: ${e.runtimeType}, $stackTrace');
    if (!isTransientNetworkError(e)) {
      PlatformManager.instance.crashReporter.reportCrash(e, stackTrace, userAttributes: {'method': method});
    }
    rethrow;
  }
}

/// Like [makeMultipartApiCall] but uses a dedicated HTTP client instead of the
/// shared connection pool. Prevents large uploads (e.g. voice recordings) from
/// blocking other app HTTP traffic. The client is created and disposed per call.
Future<http.Response> makeMultipartApiCallUnpooled({
  required String url,
  required List<File> files,
  Map<String, String> headers = const {},
  Map<String, String> fields = const {},
  String fileFieldName = 'files',
  String method = 'POST',
  bool Function()? canSend,
}) async {
  final requireAuthCheck = _isRequiredAuthCheck(url);
  canSend = _whileSignedIn(requireAuthCheck: requireAuthCheck, canSend: canSend);
  final client = http.Client();
  try {
    Map<String, String> builtHeaders = await buildHeaders(
      requireAuthCheck: requireAuthCheck,
      fromHeaders: headers,
      url: url,
      method: method,
      canSend: canSend,
    );

    var request = await _buildMultipartRequest(
      url: url,
      files: files,
      headers: builtHeaders,
      fields: fields,
      fileFieldName: fileFieldName,
      method: method,
    );
    HttpPoolManager.stampRequestTime(request);

    _requireSender(canSend);
    var streamedResponse = await client.send(request).timeout(const Duration(minutes: 10));
    ApiEdgeThrottleTelemetry.instance.observe(request, streamedResponse);
    var response = await _readMultipartBody(streamedResponse);

    if (requireAuthCheck && response.statusCode == 401) {
      response = await refreshAndReplayAfter401(
        firstResponse: response,
        sentAuthorization: builtHeaders['Authorization'],
        statusCode: (value) => value.statusCode,
        expireTerminalSession: true,
        canSend: canSend,
        replay: () async {
          builtHeaders = await buildHeaders(
              requireAuthCheck: true, fromHeaders: headers, url: url, method: method, canSend: canSend);
          request = await _buildMultipartRequest(
            url: url,
            files: files,
            headers: builtHeaders,
            fields: fields,
            fileFieldName: fileFieldName,
            method: method,
          );
          HttpPoolManager.stampRequestTime(request);
          _requireSender(canSend);
          streamedResponse = await client.send(request).timeout(const Duration(minutes: 10));
          ApiEdgeThrottleTelemetry.instance.observe(request, streamedResponse);
          return _readMultipartBody(streamedResponse);
        },
      );
    }
    if (requireAuthCheck) {
      await _expireSessionIfAccountDeleted(response.statusCode, response.body,
          sentAuthorization: builtHeaders['Authorization']);
    }

    _checkClockSkewResponse(response);
    return response;
  } on AuthTokenUnavailableException catch (e) {
    await _handleAuthUnavailable(e, expireTerminalSession: true);
    Logger.debug('Authenticated unpooled multipart request blocked before send: ${e.result.runtimeType}');
    return http.Response('', 401, reasonPhrase: 'Authentication unavailable');
  } catch (e, stackTrace) {
    Logger.debug('Unpooled multipart HTTP request failed: ${e.runtimeType}, $stackTrace');
    if (!isTransientNetworkError(e)) {
      PlatformManager.instance.crashReporter.reportCrash(e, stackTrace, userAttributes: {'method': method});
    }
    rethrow;
  } finally {
    client.close();
  }
}

class ApiStreamingSeams {
  const ApiStreamingSeams({required this.transport, this.headers, this.auth});

  final Future<http.StreamedResponse> Function(http.BaseRequest request) transport;
  final Future<Map<String, String>> Function(ApiRequest request)? headers;
  final AuthService? auth;
}

Stream<String> _sseBlocks(Stream<List<int>> byteStream) async* {
  final iterator = StreamIterator(byteStream.transform(utf8.decoder));
  final totalExpired = Completer<bool>();
  var expired = false;
  final totalTimer = Timer(ApiClient.streamTotalTimeout, () {
    expired = true;
    if (!totalExpired.isCompleted) totalExpired.complete(false);
  });
  // Stateful SSE parser: buffer partial data across TCP reads and only
  // emit complete events delimited by \n\n.  The previous 1024-byte
  // heuristic failed when TCP segments split an SSE line at arbitrary
  // byte boundaries (see issue #6284).
  var remainder = '';
  try {
    while (true) {
      if (expired) throw TimeoutException('stream exceeded total bound');
      final next = iterator.moveNext().timeout(ApiClient.streamInactivityTimeout);
      next.ignore();
      final hasNext = await Future.any<bool>([next, totalExpired.future]);
      if (expired) throw TimeoutException('stream exceeded total bound');
      if (!hasNext) break;
      remainder += iterator.current;
      var parts = remainder.split('\n\n');
      // Last element is either empty (if data ended with \n\n) or
      // an incomplete fragment — keep it in the remainder.
      remainder = parts.removeLast();
      for (var part in parts) {
        if (part.isNotEmpty) {
          yield part;
        }
      }
    }
    // Flush any trailing data that wasn't terminated by \n\n
    if (remainder.isNotEmpty) {
      yield remainder;
    }
  } catch (e) {
    throw _classifyStreamError(e);
  } finally {
    totalTimer.cancel();
    await iterator.cancel();
  }
}

ChatStreamException _classifyStreamError(Object e) {
  if (e is TimeoutException) return const ChatStreamException(ChatStreamFailureClass.timeout);
  // The setup-deadline abort fires exactly when the wait expired, so it is the
  // timeout failure, not an unknown client error.
  if (e is http.RequestAbortedException) return const ChatStreamException(ChatStreamFailureClass.timeout);
  if (isTransientNetworkError(e)) return const ChatStreamException(ChatStreamFailureClass.offline);
  return classifyChatStreamFailure(e);
}

Stream<String> _streamErrorOrThrow(
  http.StreamedResponse response, {
  void Function(http.Response response)? onErrorResponse,
}) async* {
  try {
    // Materialize error responses so clock-skew detection sees the JSON body;
    // streamed responses previously bypassed _checkClockSkewResponse().
    final errorResponse = await _materializeErrorResponse(response).timeout(ApiClient.streamSetupTimeout);
    _checkClockSkewResponse(errorResponse);
    onErrorResponse?.call(errorResponse);
    Logger.error('Streaming request failed: ${errorResponse.statusCode}');
    if (errorResponse.statusCode == 401) {
      throw const ChatStreamException(ChatStreamFailureClass.notSignedIn, statusCode: 401, notSent: true);
    }
    if (errorResponse.statusCode == 402) {
      try {
        yield 'error:402:${errorResponse.body}';
      } catch (_) {
        yield 'error:402:{}';
      }
      return;
    }
    if (errorResponse.statusCode == 404) {
      try {
        final error = jsonDecode(errorResponse.body);
        if (error is Map && error['detail'] == 'live_recap_unavailable') {
          throw const ChatStreamException(ChatStreamFailureClass.server,
              statusCode: 404, detail: 'live_recap_unavailable');
        }
      } on FormatException {
        // Other 404 responses keep the normal streaming failure classification.
      }
    }
    // Sign-in (above) and rate limits are checked before a request is processed.
    throw ChatStreamException(ChatStreamFailureClass.server,
        statusCode: errorResponse.statusCode, notSent: errorResponse.statusCode == 429);
  } catch (e) {
    throw e is ChatStreamException ? e : _classifyStreamError(e);
  }
}

Stream<String> makeStreamingApiCall({
  required String url,
  Map<String, String> headers = const {},
  String body = '',
  String method = 'POST',
  ApiStreamingSeams? seams,
  Future<void>? cancelSignal,
  bool Function()? canDispatch,
  // The whole refusal (status, headers, body) before it becomes a ChatStreamException, for a caller
  // that reads typed error details.
  void Function(http.Response response)? onErrorResponse,
}) async* {
  // Setup-deadline abort (same rationale as the multipart variant): the POST
  // must die with the wait, or a retry can submit the chat turn twice. Armed
  // before the try so the error handlers can cancel it.
  final setupAbort = Completer<void>();
  final setupAbortTimer = Timer(ApiClient.streamSetupTimeout, () {
    if (!setupAbort.isCompleted) setupAbort.complete();
  });
  // The caller's stop aborts the request at any point, including mid-body, so
  // the server sees the disconnect and stops generating.
  cancelSignal?.then((_) {
    if (!setupAbort.isCompleted) setupAbort.complete();
  });
  try {
    final requireAuthCheck = _isRequiredAuthCheck(url);
    // Injected headers bring their own sign-in.
    canDispatch = _whileSignedIn(
        requireAuthCheck: requireAuthCheck && seams?.headers == null, auth: seams?.auth, canSend: canDispatch);
    final apiRequest = ApiRequest(url: url, method: method, headers: headers, body: body);
    final send = seams?.transport ??
        (request) => HttpPoolManager.instance.sendStreaming(request, timeout: ApiClient.streamSetupTimeout);
    Future<Map<String, String>> requestHeaders() => seams?.headers != null
        ? seams!.headers!(apiRequest)
        : buildHeaders(
            requireAuthCheck: requireAuthCheck,
            fromHeaders: headers,
            url: url,
            method: method,
            authService: seams?.auth,
            canSend: canDispatch,
          );

    var builtHeaders = await requestHeaders().timeout(ApiClient.streamSetupTimeout);

    http.Request buildRequest() {
      final request = http.AbortableRequest(method, Uri.parse(url), abortTrigger: setupAbort.future);
      request.headers.addAll(builtHeaders);
      if (body.isNotEmpty) {
        request.headers['Content-Type'] = 'application/json';
        request.body = body;
      }
      return request;
    }

    Future<http.StreamedResponse> sendCurrentRequest() {
      if (canDispatch?.call() == false) {
        throw const ChatStreamException(ChatStreamFailureClass.notSignedIn);
      }
      return send(buildRequest()).timeout(ApiClient.streamSetupTimeout);
    }

    var streamedResponse = await sendCurrentRequest();

    AuthTokenResult? observedRefresh;
    if (requireAuthCheck && streamedResponse.statusCode == 401) {
      streamedResponse = await refreshAndReplayAfter401(
        firstResponse: streamedResponse,
        sentAuthorization: builtHeaders['Authorization'],
        statusCode: (value) => value.statusCode,
        disposeUnauthorizedResponse: _drainStreamedResponse,
        expireTerminalSession: true,
        authService: seams?.auth,
        canSend: canDispatch,
        onAuthRefresh: (refresh) => observedRefresh = refresh,
        replay: () async {
          builtHeaders = await requestHeaders().timeout(ApiClient.streamSetupTimeout);
          return sendCurrentRequest();
        },
      ).timeout(ApiClient.streamSetupTimeout);
      if (streamedResponse.statusCode == 401 && observedRefresh is AuthTokenTransientFailure) {
        throw const ChatStreamException(ChatStreamFailureClass.offline, statusCode: 401);
      }
    }

    if (streamedResponse.statusCode != 200) {
      setupAbortTimer.cancel();
      yield* _streamErrorOrThrow(streamedResponse, onErrorResponse: onErrorResponse);
      return;
    }

    // Headers arrived: the setup deadline no longer applies. Cancel before the
    // body streams so the abort cannot kill a healthy long-lived SSE read
    // (inactivity/total stream timeouts govern that phase).
    setupAbortTimer.cancel();
    yield* _sseBlocks(streamedResponse.stream);
  } on AuthTokenUnavailableException catch (e) {
    setupAbortTimer.cancel();
    await _handleAuthUnavailable(e, expireTerminalSession: true);
    Logger.debug('Authenticated streaming request blocked before send: ${e.result.runtimeType}');
    throw ChatStreamException(
      e.result is AuthTokenTransientFailure ? ChatStreamFailureClass.offline : ChatStreamFailureClass.notSignedIn,
    );
  } catch (e, stackTrace) {
    setupAbortTimer.cancel();
    final failure = _classifyStreamError(e);
    Logger.error('Streaming request error: ${failure.kind} status=${failure.statusCode}');
    if (!isTransientNetworkError(e) && e is! ChatStreamException && e is! TimeoutException) {
      PlatformManager.instance.crashReporter.reportCrash(e, stackTrace, userAttributes: {'method': method});
    }
    throw failure;
  }
}

Stream<String> makeMultipartStreamingApiCall({
  required String url,
  required List<File> files,
  Map<String, String> headers = const {},
  Map<String, String> fields = const {},
  String fileFieldName = 'files',
  ApiStreamingSeams? seams,
  Future<void>? abort,
  bool Function()? canSend,
  void Function(bool leaving)? onDispatch,
}) async* {
  // False while the server certainly has not taken the upload, so the caller may send it again.
  // [onDispatch] hears each change.
  var maybeTaken = false;
  // Setup-deadline abort: without this, the timeout below abandons the wait
  // but the POST keeps running and can still reach the server — a retry then
  // submits the same chat turn twice. The trigger aborts the in-flight
  // request as soon as the deadline passes. Armed before the try so the
  // error handlers can cancel it.
  final setupAbort = Completer<void>();
  final setupAbortTimer = Timer(ApiClient.streamSetupTimeout, () {
    if (!setupAbort.isCompleted) setupAbort.complete();
  });
  try {
    final bool requireAuthCheck = _isRequiredAuthCheck(url);
    final apiRequest = ApiRequest(url: url, method: 'POST', headers: headers, body: '');
    final send = seams?.transport ??
        (request) => HttpPoolManager.instance.sendStreaming(request, timeout: ApiClient.streamSetupTimeout);
    Future<Map<String, String>> requestHeaders() => seams?.headers != null
        ? seams!.headers!(apiRequest)
        : buildHeaders(
            requireAuthCheck: requireAuthCheck,
            fromHeaders: headers,
            url: url,
            method: 'POST',
            authService: seams?.auth,
            canSend: canSend,
          );

    _requireSender(canSend);
    Map<String, String> builtHeaders = await requestHeaders().timeout(ApiClient.streamSetupTimeout);

    Future<http.MultipartRequest> buildRequest() => _buildMultipartRequest(
          url: url,
          files: files,
          headers: builtHeaders,
          fields: fields,
          fileFieldName: fileFieldName,
          method: 'POST',
          // A caller's abort (for example a total response deadline) also ends the
          // request mid-body, so a stalled stream cannot keep the turn running.
          abortTrigger: abort == null ? setupAbort.future : Future.any([setupAbort.future, abort]),
          onBody: () {
            if (setupAbort.isCompleted) throw TimeoutException('Request setup deadline');
            onDispatch?.call(true);
            maybeTaken = true;
          },
        );

    Future<http.StreamedResponse> dispatch() async {
      final request = await buildRequest();
      _requireSender(canSend);
      final response = await send(request).timeout(ApiClient.streamSetupTimeout);
      if (response.statusCode == 401) {
        maybeTaken = false;
        onDispatch?.call(false);
      }
      return response;
    }

    var response = await dispatch();

    AuthTokenResult? observedRefresh;
    if (requireAuthCheck && response.statusCode == 401) {
      response = await refreshAndReplayAfter401(
        firstResponse: response,
        sentAuthorization: builtHeaders['Authorization'],
        statusCode: (value) => value.statusCode,
        disposeUnauthorizedResponse: _drainStreamedResponse,
        expireTerminalSession: true,
        authService: seams?.auth,
        canSend: canSend,
        onAuthRefresh: (refresh) => observedRefresh = refresh,
        replay: () async {
          builtHeaders = await requestHeaders().timeout(ApiClient.streamSetupTimeout);
          return dispatch();
        },
      ).timeout(ApiClient.streamSetupTimeout);
      if (response.statusCode == 401 && observedRefresh is AuthTokenTransientFailure) {
        throw const ChatStreamException(ChatStreamFailureClass.offline, statusCode: 401);
      }
    }

    if (canSend?.call() == false) {
      await _discardStaleResponse(response);
      _requireSender(canSend);
    }
    if (response.statusCode != 200) {
      setupAbortTimer.cancel();
      yield* _streamErrorOrThrow(response);
      return;
    }

    // Headers arrived: the setup deadline no longer applies (see
    // makeStreamingApiCall). The inactivity/total stream timeouts govern the
    // body phase.
    setupAbortTimer.cancel();

    // Stateful SSE parser: see makeStreamingApiCall for rationale (issue #6284).
    yield* _sseBlocks(response.stream);
  } on AuthTokenUnavailableException catch (e) {
    setupAbortTimer.cancel();
    if (canSend?.call() != false) {
      await _handleAuthUnavailable(e, expireTerminalSession: true, authService: seams?.auth);
    }
    Logger.debug('Authenticated multipart streaming request blocked before send: ${e.result.runtimeType}');
    throw ChatStreamException(
      e.result is AuthTokenTransientFailure ? ChatStreamFailureClass.offline : ChatStreamFailureClass.notSignedIn,
      notSent: !maybeTaken,
    );
  } catch (e, stackTrace) {
    setupAbortTimer.cancel();
    final failure = _classifyStreamError(e);
    Logger.error('Multipart streaming request error: ${failure.kind} status=${failure.statusCode}');
    if (!isTransientNetworkError(e) && e is! ChatStreamException && e is! TimeoutException) {
      PlatformManager.instance.crashReporter.reportCrash(e, stackTrace, userAttributes: {'method': 'POST'});
    }
    throw ChatStreamException(
      failure.kind,
      statusCode: failure.statusCode,
      detail: failure.detail,
      notSent: !maybeTaken,
    );
  }
}

// Function to extract content from the API response.
dynamic extractContentFromResponse(
  http.Response? response, {
  bool isEmbedding = false,
  bool isFunctionCalling = false,
}) {
  if (response != null && response.statusCode == 200) {
    var data = jsonDecode(response.body);
    if (isEmbedding) {
      var embedding = data['data'][0]['embedding'];
      return embedding;
    }
    var message = data['choices'][0]['message'];
    if (isFunctionCalling && message['tool_calls'] != null) {
      Logger.debug('message $message');
      Logger.debug('message ${message['tool_calls'].runtimeType}');
      return message['tool_calls'];
    }
    return data['choices'][0]['message']['content'];
  } else {
    Logger.debug('Error fetching data: ${response?.statusCode}');
    PlatformManager.instance.crashReporter.reportCrash(
      Exception('Error fetching data: ${response?.statusCode}'),
      StackTrace.current,
      userAttributes: {
        'response_null': (response == null).toString(),
        'response_status_code': response?.statusCode.toString() ?? '',
        'is_embedding': isEmbedding.toString(),
        'is_function_calling': isFunctionCalling.toString(),
      },
    );
    return null;
  }
}
