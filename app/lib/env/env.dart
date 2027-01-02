import 'package:flutter/foundation.dart';

import 'package:omi/flavors.dart';

import 'environment_profile.dart';

abstract class Env {
  static const productionApiBaseUrl = 'https://api.omi.me/';
  static const _apiBaseUrlFromDefine = String.fromEnvironment('OMI_API_BASE_URL');
  static const firebaseAuthEmulatorHost = String.fromEnvironment(
    'OMI_FIREBASE_AUTH_EMULATOR_HOST',
    defaultValue: '127.0.0.1',
  );
  static const _firebaseAuthEmulatorPort = String.fromEnvironment(
    'OMI_FIREBASE_AUTH_EMULATOR_PORT',
    defaultValue: '9099',
  );
  // Not final: Try Again runs start-up, and so [init], a second time in the same process.
  static late EnvFields _instance;
  static String? _apiBaseUrlOverride;
  static bool isTestFlight = false;

  /// Loopback hosts a debug hermetic journey may mark trusted. A user-configured
  /// override is never added here; only [armDebugJourneyCredentialTrust] plus
  /// [addDebugTrustedAuthority] from the journey boot can populate it.
  static final Set<String> _debugTrustedAuthorities = <String>{};
  static bool _debugJourneyCredentialTrustArmed = false;
  static const Set<String> _debugJourneyLoopbackHosts = {'localhost', '127.0.0.1', '::1'};

  /// Test seam for release and profile. ANDed with [kDebugMode], so setting it
  /// true cannot admit fixture trust once asserts are stripped.
  @visibleForTesting
  static bool debugJourneyTrustPermitted = kDebugMode;

  static bool get _debugJourneyTrustPermitted => kDebugMode && debugJourneyTrustPermitted;

  static AppEnvironmentProfile get profile =>
      AppEnvironmentProfile.forFlavor(productionFlavor: F.env == Environment.prod);

  static void init(EnvFields instance) {
    _instance = instance;
  }

  static void overrideApiBaseUrl(String url) {
    _apiBaseUrlOverride = url;
    // A replacement override is a new trust boundary. The hermetic journey
    // boot re-arms only after it has installed the fixture URL.
    _disarmDebugJourneyCredentialTrust();
  }

  /// The custody journal can send bearer credentials only to this build's
  /// fixed authority. A local development phone must use its own Auth emulator.
  static bool journalAuthority(String? base) {
    if (base == null || hasApiBaseUrlOverride) return false;
    final uri = Uri.tryParse(base);
    if (uri == null || uri.userInfo.isNotEmpty || uri.hasQuery || uri.hasFragment || uri.path != '/') return false;
    if (kLocalDevProfileBuild && F.env != Environment.prod) {
      return base == _apiBaseUrlFromDefine && uri.host == firebaseAuthEmulatorHost && _isLocalDevelopmentApi(base);
    }
    return base == profile.defaultApiBaseUrl && uri.scheme == 'https';
  }

  static bool get hasApiBaseUrlOverride => _apiBaseUrlOverride != null;

  static void clearApiBaseUrlOverride() {
    _apiBaseUrlOverride = null;
    _disarmDebugJourneyCredentialTrust();
  }

  static void clearApiBaseUrlOverrideForTesting() {
    clearApiBaseUrlOverride();
  }

  /// Arms the debug-only fixture trust registry. The hermetic journey boot is
  /// the only caller. Release and profile builds assert and leave the registry
  /// disarmed, so a user-configured backend override never receives Omi
  /// credentials through this path. [clearApiBaseUrlOverride] disarms it.
  static void armDebugJourneyCredentialTrust() {
    if (!_debugJourneyTrustPermitted) {
      assert(false, 'debug journey credential trust is unreachable outside debug journeys');
      return;
    }
    _debugJourneyCredentialTrustArmed = true;
  }

  /// Registers a loopback fixture host while [armDebugJourneyCredentialTrust]
  /// is armed. Non-loopback hosts are refused, including custom backends.
  static void addDebugTrustedAuthority(String host) {
    if (!_debugJourneyTrustPermitted) {
      assert(false, 'debug journey credential trust is unreachable outside debug journeys');
      return;
    }
    if (!_debugJourneyCredentialTrustArmed) {
      assert(false, 'debug trusted authorities require the journey boot flag');
      return;
    }
    final normalized = host.trim().toLowerCase();
    if (!_debugJourneyLoopbackHosts.contains(normalized)) {
      assert(false, 'debug journey trust only accepts a loopback fixture host');
      return;
    }
    _debugTrustedAuthorities.add(normalized);
  }

  static void _disarmDebugJourneyCredentialTrust() {
    _debugJourneyCredentialTrustArmed = false;
    _debugTrustedAuthorities.clear();
  }

  /// True when [uri] is the loopback fixture currently installed as the API
  /// override. A different host, port, or scheme is not the fixture, and a
  /// later [overrideApiBaseUrl] disarms the registry entirely.
  static bool debugTrustedFixtureAuthority(Uri uri) {
    if (!_debugJourneyTrustPermitted || !_debugJourneyCredentialTrustArmed) return false;
    if (!_debugJourneyWebScheme(uri.scheme)) return false;
    final override = _apiBaseUrlOverride;
    if (override == null || override.isEmpty) return false;
    final overrideUri = Uri.tryParse(override);
    if (overrideUri == null || overrideUri.host.isEmpty) return false;
    if (!_debugJourneyWebScheme(overrideUri.scheme)) return false;
    if (uri.scheme.toLowerCase() != overrideUri.scheme.toLowerCase()) return false;
    if (uri.host.toLowerCase() != overrideUri.host.toLowerCase()) return false;
    if (uri.port != overrideUri.port) return false;
    return _debugTrustedAuthorities.contains(overrideUri.host.toLowerCase());
  }

  static bool _debugJourneyWebScheme(String scheme) {
    switch (scheme.toLowerCase()) {
      case 'http':
      case 'https':
      case 'ws':
      case 'wss':
        return true;
      default:
        return false;
    }
  }

  static String? get posthogApiKey => _instance.posthogApiKey;

  // static String? get apiBaseUrl => 'https://omi-backend.ngrok.app/';
  static String? get apiBaseUrl {
    if (_apiBaseUrlOverride != null) return _apiBaseUrlOverride;
    if (_apiBaseUrlFromDefine.isNotEmpty) return _apiBaseUrlFromDefine;
    final configuredApiBaseUrl = _instance.apiBaseUrl;
    if (configuredApiBaseUrl != null && configuredApiBaseUrl.isNotEmpty) {
      return configuredApiBaseUrl;
    }
    return profile.defaultApiBaseUrl;
  }

  static int get firebaseAuthEmulatorPort => int.tryParse(_firebaseAuthEmulatorPort) ?? 9099;

  /// A preview build (its own bundle id) on the production servers returns from sign-in through
  /// its own scheme: the App Store app also registers `omi://`, and iOS gave it the redirect.
  static const _authCallbackSchemeFromDefine = String.fromEnvironment('OMI_AUTH_CALLBACK_SCHEME');

  /// Matches RFC 3986 custom scheme syntax and mirrors backend `_validate_redirect_uri`.
  static final RegExp _validAuthCallbackSchemePattern = RegExp(r'^[A-Za-z][A-Za-z0-9+.-]*$');
  static const Set<String> _forbiddenAuthCallbackSchemes = {
    'http',
    'https',
    'javascript',
    'data',
    'vbscript',
    'file',
    'blob',
    'filesystem',
    'about',
  };

  static bool isValidAuthCallbackScheme(String scheme) {
    final normalized = scheme.trim().toLowerCase();
    return _validAuthCallbackSchemePattern.hasMatch(normalized) && !_forbiddenAuthCallbackSchemes.contains(normalized);
  }

  static String get authCallbackScheme =>
      authCallbackSchemeForProfile(profile, definedScheme: _authCallbackSchemeFromDefine);

  static String authCallbackSchemeForProfile(
    AppEnvironmentProfile configuredProfile, {
    String definedScheme = _authCallbackSchemeFromDefine,
  }) {
    final normalized = definedScheme.trim().toLowerCase();
    if (normalized.isEmpty || !isValidAuthCallbackScheme(normalized)) {
      return configuredProfile.authCallbackScheme;
    }
    return normalized;
  }

  static String get authRedirectUri => '$authCallbackScheme://auth/callback';

  /// OAuth remains on the production identity plane even when mobile Beta
  /// uses the development serving API for product traffic.
  static String get authApiBaseUrl => authApiBaseUrlForProfile(profile, servingApiBaseUrl: apiBaseUrl);

  static String authApiBaseUrlForProfile(AppEnvironmentProfile configuredProfile, {String? servingApiBaseUrl}) {
    if (configuredProfile == AppEnvironmentProfile.mobileBeta) {
      return productionApiBaseUrl;
    }
    return servingApiBaseUrl ?? configuredProfile.defaultApiBaseUrl;
  }

  static void validateProfilePairing() {
    final productionFlavor = F.env == Environment.prod;
    if (!productionFlavor && profile != AppEnvironmentProfile.localDev) {
      throw StateError('Profile ${profile.name} must be built with the prod flavor.');
    }
    if (productionFlavor && profile == AppEnvironmentProfile.localDev) {
      throw StateError('The prod flavor cannot use the local_dev profile.');
    }
  }

  static void validateFirebaseProject({required String projectId, AppEnvironmentProfile? configuredProfile}) {
    final effectiveProfile = configuredProfile ?? profile;
    if (projectId != effectiveProfile.firebaseProjectId) {
      throw StateError(
        'Mobile profile ${effectiveProfile.name} requires Firebase project ${effectiveProfile.firebaseProjectId}, '
        'but the app was initialized with $projectId.',
      );
    }
  }

  /// Production-family packages have one pinned backend authority. This runs
  /// during startup so a misconfigured signing group fails before networking.
  static void validateStartupRouting({
    required bool productionFamily,
    String? configuredApiBaseUrl,
    AppEnvironmentProfile? configuredProfile,
    bool releaseBuild = kReleaseMode,
  }) {
    final effectiveProfile = configuredProfile ?? (productionFamily ? AppEnvironmentProfile.production : profile);
    final normalized = (configuredApiBaseUrl ?? apiBaseUrl ?? '').trim().replaceFirst(RegExp(r'/+$'), '');
    final expected = effectiveProfile.defaultApiBaseUrl.replaceFirst(RegExp(r'/+$'), '');

    if (effectiveProfile == AppEnvironmentProfile.localDev) {
      if (!_isLocalDevelopmentApi(normalized)) {
        throw StateError(
          'Profile local_dev requires a loopback or private-network API endpoint; '
          'use mobile_beta for https://api.omiapi.com/.',
        );
      }
      return;
    }

    if (effectiveProfile == AppEnvironmentProfile.localProd) {
      if (releaseBuild) {
        throw StateError('Profile local_prod is only available in debug builds.');
      }
      final uri = Uri.tryParse(normalized);
      if (uri == null || uri.host.isEmpty || (uri.scheme != 'http' && uri.scheme != 'https')) {
        throw StateError('Profile local_prod requires a valid http(s) API endpoint.');
      }
      return;
    }

    if (normalized != expected) {
      throw StateError('Profile ${effectiveProfile.name} requires API_BASE_URL=${effectiveProfile.defaultApiBaseUrl}');
    }
  }

  static void requireProductionRouting() => validateStartupRouting(productionFamily: true);

  static bool _isLocalDevelopmentApi(String base) {
    final uri = Uri.tryParse(base);
    if (uri == null || uri.host.isEmpty || (uri.scheme != 'http' && uri.scheme != 'https')) {
      return false;
    }
    final host = uri.host.toLowerCase();
    if (host == 'localhost' || host == 'host.docker.internal' || host == '::1') {
      return true;
    }
    // A Tailscale MagicDNS name. It resolves into 100.64.0.0/10 — the same
    // shared address space accepted below — so it is exactly as private as the
    // literal address, and it is the better thing to configure: a tailnet
    // address changes when a machine re-joins, the name does not. Matched on
    // the full suffix so a host merely containing it ('ts.net.example.com')
    // stays rejected.
    if (host == 'ts.net' || host.endsWith('.ts.net')) {
      return true;
    }
    final octets = host.split('.').map(int.tryParse).toList();
    if (octets.length != 4 || octets.any((octet) => octet == null || octet < 0 || octet > 255)) {
      return false;
    }
    final first = octets[0]!;
    final second = octets[1]!;
    return first == 10 ||
        (first == 172 && second >= 16 && second <= 31) ||
        (first == 192 && second == 168) ||
        // 100.64.0.0/10 — RFC 6598 shared address space, the range Tailscale
        // assigns. Included because a physical device has no other route to a
        // developer's local harness: the harness binds loopback only by design,
        // so the device cannot use 127.x, and a plain LAN address does not reach
        // it either. Bounded to the real /10 — 100.63.x and 100.128.x are public.
        (first == 100 && second >= 64 && second <= 127) ||
        (first == 127);
  }

  static String? get intercomAppId => _instance.intercomAppId;

  static String? get intercomIOSApiKey => _instance.intercomIOSApiKey;

  static String? get intercomAndroidApiKey => _instance.intercomAndroidApiKey;

  /// Klaviyo public API key (Site ID) for production mobile push.
  /// Ships on by default for the prod flavor; override or pass an empty value
  /// via `--dart-define=OMI_KLAVIYO_PUBLIC_API_KEY=` as a kill switch.
  static const _klaviyoPublicApiKeyFromDefine = String.fromEnvironment(
    'OMI_KLAVIYO_PUBLIC_API_KEY',
    defaultValue: 'UF3yF8',
  );

  static String? get klaviyoPublicApiKey {
    if (F.env != Environment.prod) return null;
    final key = _klaviyoPublicApiKeyFromDefine.trim();
    return key.isEmpty ? null : key;
  }

  static String? get googleClientId => _instance.googleClientId;

  static String? get googleClientSecret => _instance.googleClientSecret;

  static bool get useWebAuth => _instance.useWebAuth ?? false;

  static bool get useAuthCustomToken => _instance.useAuthCustomToken ?? false;
}

abstract class EnvFields {
  String? get posthogApiKey;

  String? get apiBaseUrl;

  String? get intercomAppId;

  String? get intercomIOSApiKey;

  String? get intercomAndroidApiKey;

  String? get googleClientId;

  String? get googleClientSecret;

  bool? get useWebAuth;

  bool? get useAuthCustomToken;
}
