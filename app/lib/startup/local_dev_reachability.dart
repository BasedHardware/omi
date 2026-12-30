// Local-dev startup gate: a `local_dev` build whose stack is on another machine (a phone talking to
// the Mac over Wi-Fi) waits for that stack before its first backend or Auth-emulator request,
// instead of failing that request while iOS still shows the Local Network prompt.
//
// Every other build skips it, and so does a local_dev build that talks to loopback (a simulator or an
// emulator, including CI's Android acceptance APK): iOS never asks about loopback, and that build has
// to boot to sign-in even when nothing answers.
import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';

import 'package:http/http.dart' as http;

import 'package:omi/ui/components/omi_spinner.dart';
import 'package:omi/ui/omi_tokens.dart';

/// One thing on the Mac the app must reach before startup continues.
@immutable
class LocalDevEndpoint {
  const LocalDevEndpoint({required this.uri, required this.requireOk});

  final Uri uri;

  /// The backend health check must answer 200. The Auth emulator only has to answer at all.
  final bool requireOk;

  String get hostPort => '${uri.host}:${uri.port}';
}

/// The local dev stack: the backend's health check and, when the build signs in through it, the
/// Firebase Auth emulator. The emulator is checked too because the native Firebase SDK makes its
/// first token refresh during startup, and that request must not start before iOS allows the
/// connection either.
List<LocalDevEndpoint> localDevStackEndpoints({
  required String apiBaseUrl,
  String? authEmulatorHost,
  int? authEmulatorPort,
}) {
  final base = Uri.parse(apiBaseUrl.endsWith('/') ? apiBaseUrl : '$apiBaseUrl/');
  return [
    LocalDevEndpoint(uri: base.resolve('v1/health'), requireOk: true),
    if (authEmulatorHost != null && authEmulatorHost.isNotEmpty)
      LocalDevEndpoint(
        uri: Uri(scheme: 'http', host: authEmulatorHost, port: authEmulatorPort ?? 9099, path: '/'),
        requireOk: false,
      ),
  ];
}

/// `localhost`, `127.0.0.0/8` or `::1`.
bool isLoopbackHost(String host) {
  if (host.toLowerCase() == 'localhost') return true;
  return InternetAddress.tryParse(host)?.isLoopback ?? false;
}

/// What startup waits for: nothing outside a `local_dev` build or in a physical-qualification run,
/// and otherwise only the stack endpoints on a non-loopback host, the ones iOS's Local Network
/// permission can block.
List<LocalDevEndpoint> localDevEndpointsToAwait({
  required bool localDevBuild,
  required bool physicalQualification,
  required String? apiBaseUrl,
  String? authEmulatorHost,
  int? authEmulatorPort,
}) {
  if (!localDevBuild || physicalQualification || apiBaseUrl == null || apiBaseUrl.isEmpty) return const [];
  return localDevStackEndpoints(
    apiBaseUrl: apiBaseUrl,
    authEmulatorHost: authEmulatorHost,
    authEmulatorPort: authEmulatorPort,
  ).where((endpoint) => !isLoopbackHost(endpoint.uri.host)).toList(growable: false);
}

typedef LocalDevEndpointProbe = Future<bool> Function(LocalDevEndpoint endpoint);

/// One GET on a fresh client, so a connection opened while iOS was still blocking the local network
/// is never reused for the next attempt.
Future<bool> probeLocalDevEndpoint(
  LocalDevEndpoint endpoint, {
  Duration timeout = const Duration(seconds: 2),
}) async {
  final client = http.Client();
  try {
    final response = await client.get(endpoint.uri).timeout(timeout);
    return !endpoint.requireOk || response.statusCode == 200;
  } catch (_) {
    // Refused, unroutable (Local Network not yet allowed) or timed out: all mean "not yet".
    return false;
  } finally {
    client.close();
  }
}

enum LocalDevReachabilityPhase {
  /// A check is running.
  checking,

  /// The last check failed; another runs after [LocalDevReachability.retryInterval].
  retrying,

  /// Automatic retries ran out. Only Retry checks again.
  stopped,

  /// Every endpoint answered. Startup continues.
  reachable,

  /// The developer chose Continue anyway. Startup continues without the stack.
  skipped,
}

/// Retries the stack every [retryInterval] for [autoRetryWindow], then waits for a manual [retry],
/// which starts a new window. [done] completes when every endpoint answers or on
/// [continueWithoutStack].
class LocalDevReachability extends ChangeNotifier {
  LocalDevReachability({
    required this.endpoints,
    LocalDevEndpointProbe? probe,
    this.retryInterval = const Duration(seconds: 2),
    this.autoRetryWindow = const Duration(seconds: 60),
  }) : _probe = probe ?? probeLocalDevEndpoint;

  final List<LocalDevEndpoint> endpoints;
  final LocalDevEndpointProbe _probe;
  final Duration retryInterval;
  final Duration autoRetryWindow;

  final Completer<void> _done = Completer<void>();
  LocalDevReachabilityPhase _phase = LocalDevReachabilityPhase.checking;
  LocalDevEndpoint? _unreachable;
  int _window = 0;
  bool _inFlight = false;
  bool _disposed = false;

  /// Completes once startup may continue: the stack answered, or the developer skipped it.
  Future<void> get done => _done.future;
  LocalDevReachabilityPhase get phase => _phase;

  /// The first endpoint that did not answer on the last check.
  LocalDevEndpoint? get unreachable => _unreachable;

  bool get _finished => _done.isCompleted || _disposed;

  int get _autoAttempts => (autoRetryWindow.inMilliseconds / retryInterval.inMilliseconds).floor();

  /// One check of every endpoint, in parallel. True when all of them answered.
  Future<bool> check() async {
    if (_finished) return false;
    _inFlight = true;
    _setPhase(LocalDevReachabilityPhase.checking);
    final List<bool> answered;
    try {
      answered = await Future.wait(endpoints.map(_probe));
    } finally {
      _inFlight = false;
    }
    // Continue anyway may have landed while the probes ran; it wins.
    if (_finished) return false;
    final failed = answered.indexOf(false);
    if (failed != -1) {
      _unreachable = endpoints[failed];
      _setPhase(LocalDevReachabilityPhase.retrying);
      return false;
    }
    _unreachable = null;
    _finish(LocalDevReachabilityPhase.reachable);
    return true;
  }

  /// Retries on [retryInterval] until the stack answers or [autoRetryWindow] runs out.
  void startAutoRetry() {
    if (_finished) return;
    final window = ++_window;
    _setPhase(LocalDevReachabilityPhase.retrying);
    unawaited(_autoRetry(window));
  }

  Future<void> _autoRetry(int window) async {
    for (var i = 0; i < _autoAttempts; i++) {
      await Future<void>.delayed(retryInterval);
      if (_finished || window != _window) return;
      if (await check()) return;
      if (_finished || window != _window) return;
    }
    _setPhase(LocalDevReachabilityPhase.stopped);
  }

  /// Manual Retry: check now, then start a new automatic window if it still fails.
  Future<void> retry() async {
    // A check already running answers for this tap too.
    if (_finished || _inFlight) return;
    _window++; // Ends the running window, so two loops never probe at once.
    if (await check()) return;
    startAutoRetry();
  }

  /// Continue anyway: start the app without the stack (it is off, or another host is wanted).
  void continueWithoutStack() {
    if (_finished) return;
    _window++;
    _finish(LocalDevReachabilityPhase.skipped);
  }

  void _finish(LocalDevReachabilityPhase phase) {
    _setPhase(phase);
    if (!_done.isCompleted) _done.complete();
  }

  void _setPhase(LocalDevReachabilityPhase phase) {
    if (_disposed) return;
    _phase = phase;
    notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    _window++;
    super.dispose();
  }
}

/// Holds startup until the local dev stack answers or the developer continues without it.
///
/// The first check is silent, so a stack that answers straight away shows nothing. Otherwise [show]
/// receives the waiting screen (`runApp` in `main.dart`). It stays up, saying the app is starting,
/// until the caller replaces it with the real app.
Future<void> waitForLocalDevStack({
  required List<LocalDevEndpoint> endpoints,
  required void Function(Widget app) show,
  LocalDevEndpointProbe? probe,
  Duration retryInterval = const Duration(seconds: 2),
  Duration autoRetryWindow = const Duration(seconds: 60),
}) async {
  if (endpoints.isEmpty) return;
  final reachability = LocalDevReachability(
    endpoints: endpoints,
    probe: probe,
    retryInterval: retryInterval,
    autoRetryWindow: autoRetryWindow,
  );
  if (await reachability.check()) return;
  show(LocalDevReachabilityApp(reachability: reachability));
  reachability.startAutoRetry();
  await reachability.done;
}

/// English only, on purpose: the local_dev profile is a developer build that never ships, and this
/// screen renders before localisation is set up.
abstract final class LocalDevReachabilityCopy {
  static const title = 'Waiting for the local dev stack';

  static String waiting(String hostPort) =>
      "Can't reach the local dev stack at $hostPort. Allow Local Network access if iOS asked; "
      'this retries automatically.';

  static String stopped(String hostPort) =>
      "Can't reach the local dev stack at $hostPort. Check that the stack is running and that Omi has "
      'Local Network access in Settings › Privacy & Security › Local Network, then tap Retry.';

  static const startingTitle = 'Starting Omi';

  static String connected(String hostPort) => 'Connected to the local dev stack at $hostPort.';

  static String skipped(String hostPort) =>
      'Continuing without the local dev stack. Requests to $hostPort fail until it answers.';

  static const retrying = 'Retrying';
  static const retry = 'Retry';
  static const continueAnyway = 'Continue anyway';
}

/// The waiting screen. Self-contained like the startup failure screen: no providers, no theme lookups
/// and no localisation scope, because none of them exist yet.
class LocalDevReachabilityApp extends StatelessWidget {
  const LocalDevReachabilityApp({super.key, required this.reachability});

  final LocalDevReachability reachability;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      home: Scaffold(
        backgroundColor: OmiColors.surface0,
        body: SafeArea(
          child: Center(
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(OmiSpacing.xl),
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 400),
                child: ListenableBuilder(
                  listenable: reachability,
                  builder: (context, _) => _LocalDevReachabilityBody(reachability: reachability),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _LocalDevReachabilityBody extends StatelessWidget {
  const _LocalDevReachabilityBody({required this.reachability});

  final LocalDevReachability reachability;

  @override
  Widget build(BuildContext context) {
    final endpoint = reachability.unreachable ?? reachability.endpoints.first;
    final phase = reachability.phase;
    // The stack answered (or was skipped) and the rest of startup is running: say so, not "Can't reach".
    final starting = phase == LocalDevReachabilityPhase.reachable || phase == LocalDevReachabilityPhase.skipped;
    final stopped = phase == LocalDevReachabilityPhase.stopped;
    final message = switch (phase) {
      LocalDevReachabilityPhase.reachable => LocalDevReachabilityCopy.connected(endpoint.hostPort),
      LocalDevReachabilityPhase.skipped => LocalDevReachabilityCopy.skipped(endpoint.hostPort),
      LocalDevReachabilityPhase.stopped => LocalDevReachabilityCopy.stopped(endpoint.hostPort),
      _ => LocalDevReachabilityCopy.waiting(endpoint.hostPort),
    };
    return Column(
      key: const Key('local_dev_reachability'),
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ExcludeSemantics(
          child: Icon(
            starting ? Icons.wifi_rounded : Icons.wifi_off_rounded,
            size: 40,
            color: OmiColors.textTertiary,
          ),
        ),
        const SizedBox(height: OmiSpacing.md),
        Semantics(
          header: true,
          child: Text(
            starting ? LocalDevReachabilityCopy.startingTitle : LocalDevReachabilityCopy.title,
            key: const Key('local_dev_reachability_title'),
            style: OmiType.title2,
            textAlign: TextAlign.center,
          ),
        ),
        const SizedBox(height: OmiSpacing.xs),
        Text(
          message,
          key: const Key('local_dev_reachability_message'),
          textAlign: TextAlign.center,
          style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.4),
        ),
        if (!starting) ...[
          const SizedBox(height: OmiSpacing.xs),
          SelectableText(
            endpoint.uri.toString(),
            textAlign: TextAlign.center,
            style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
          ),
        ],
        const SizedBox(height: OmiSpacing.xl),
        if (!stopped) ...[
          Center(
            child: OmiSpinner(
              size: OmiSpinnerSize.small,
              label: starting ? LocalDevReachabilityCopy.startingTitle : LocalDevReachabilityCopy.retrying,
            ),
          ),
          if (!starting) const SizedBox(height: OmiSpacing.md),
        ],
        if (!starting) ...[
          FilledButton(
            key: const Key('local_dev_reachability_retry'),
            style: FilledButton.styleFrom(
              backgroundColor: OmiColors.accent,
              foregroundColor: OmiColors.onAccent,
              minimumSize: const Size.fromHeight(50),
              shape: const RoundedRectangleBorder(borderRadius: OmiRadius.pillAll),
            ),
            onPressed: () => unawaited(reachability.retry()),
            child: Text(LocalDevReachabilityCopy.retry, style: OmiType.headline.copyWith(color: OmiColors.onAccent)),
          ),
          const SizedBox(height: OmiSpacing.xs),
          TextButton(
            key: const Key('local_dev_reachability_continue'),
            style: TextButton.styleFrom(
              foregroundColor: OmiColors.textPrimary,
              minimumSize: const Size.fromHeight(44),
            ),
            onPressed: reachability.continueWithoutStack,
            child: Text(LocalDevReachabilityCopy.continueAnyway, style: OmiType.headline),
          ),
        ],
      ],
    );
  }
}
