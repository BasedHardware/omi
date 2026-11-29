// Local-dev startup gate: a `local_dev` build waits for the Mac's dev stack before its first backend
// or Auth-emulator request, instead of failing that request while iOS still shows the Local Network
// prompt.
//
// Every other build skips it: `kLocalDevProfileBuild` is a compile-time constant, so production,
// mobile_beta and real-server dev builds never probe, never wait and never show this screen.
import 'dart:async';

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
}

/// Retries the stack every [retryInterval] for [autoRetryWindow], then waits for a manual [retry],
/// which starts a new window. [reachable] completes the first time every endpoint answers.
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

  final Completer<void> _reachable = Completer<void>();
  LocalDevReachabilityPhase _phase = LocalDevReachabilityPhase.checking;
  LocalDevEndpoint? _unreachable;
  int _attempts = 0;
  int _window = 0;
  bool _inFlight = false;
  bool _disposed = false;

  Future<void> get reachable => _reachable.future;
  LocalDevReachabilityPhase get phase => _phase;

  /// The first endpoint that did not answer on the last check.
  LocalDevEndpoint? get unreachable => _unreachable;

  /// Checks run so far, the first silent one included.
  int get attempts => _attempts;

  int get _autoAttempts => (autoRetryWindow.inMilliseconds / retryInterval.inMilliseconds).floor();

  /// One check of every endpoint, in order. True when all of them answered.
  Future<bool> check() async {
    _attempts++;
    _inFlight = true;
    _setPhase(LocalDevReachabilityPhase.checking);
    try {
      for (final endpoint in endpoints) {
        if (!await _probe(endpoint)) {
          if (_disposed) return false;
          _unreachable = endpoint;
          _setPhase(LocalDevReachabilityPhase.retrying);
          return false;
        }
      }
    } finally {
      _inFlight = false;
    }
    if (_disposed) return false;
    _unreachable = null;
    _setPhase(LocalDevReachabilityPhase.reachable);
    if (!_reachable.isCompleted) _reachable.complete();
    return true;
  }

  /// Retries on [retryInterval] until the stack answers or [autoRetryWindow] runs out.
  void startAutoRetry() {
    if (_disposed || _reachable.isCompleted) return;
    final window = ++_window;
    _setPhase(LocalDevReachabilityPhase.retrying);
    unawaited(_autoRetry(window));
  }

  Future<void> _autoRetry(int window) async {
    for (var i = 0; i < _autoAttempts; i++) {
      await Future<void>.delayed(retryInterval);
      if (_disposed || window != _window || _reachable.isCompleted) return;
      if (await check()) return;
      if (_disposed || window != _window) return;
    }
    _setPhase(LocalDevReachabilityPhase.stopped);
  }

  /// Manual Retry: check now, then start a new automatic window if it still fails.
  Future<void> retry() async {
    // A check already running answers for this tap too.
    if (_disposed || _reachable.isCompleted || _inFlight) return;
    _window++; // Ends the running window, so two loops never probe at once.
    if (await check()) return;
    startAutoRetry();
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

/// Holds startup until the local dev stack answers.
///
/// The first check is silent, so a stack that answers straight away shows nothing. Otherwise [show]
/// receives the waiting screen (`runApp` in `main.dart`), which stays up until the stack answers and
/// the caller carries on to the real app.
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
  await reachability.reachable;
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

  static const retrying = 'Retrying';
  static const retry = 'Retry';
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
    final stopped = phase == LocalDevReachabilityPhase.stopped;
    return Column(
      key: const Key('local_dev_reachability'),
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ExcludeSemantics(child: Icon(Icons.wifi_off_rounded, size: 40, color: OmiColors.textTertiary)),
        const SizedBox(height: OmiSpacing.md),
        Semantics(
          header: true,
          child: Text(LocalDevReachabilityCopy.title, style: OmiType.title2, textAlign: TextAlign.center),
        ),
        const SizedBox(height: OmiSpacing.xs),
        Text(
          stopped
              ? LocalDevReachabilityCopy.stopped(endpoint.hostPort)
              : LocalDevReachabilityCopy.waiting(endpoint.hostPort),
          key: const Key('local_dev_reachability_message'),
          textAlign: TextAlign.center,
          style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.4),
        ),
        const SizedBox(height: OmiSpacing.xs),
        SelectableText(
          endpoint.uri.toString(),
          textAlign: TextAlign.center,
          style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
        ),
        const SizedBox(height: OmiSpacing.xl),
        if (!stopped) ...[
          const Center(child: OmiSpinner(size: OmiSpinnerSize.small, label: LocalDevReachabilityCopy.retrying)),
          const SizedBox(height: OmiSpacing.md),
        ],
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
      ],
    );
  }
}
