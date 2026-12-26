import 'dart:async';

import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:internet_connection_checker_plus/internet_connection_checker_plus.dart';
import 'package:omi/env/env.dart';
import 'package:omi/env/environment_profile.dart';
import 'package:omi/env/physical_qualification.dart';
import 'package:omi/utils/logger.dart';

class ConnectivityService with WidgetsBindingObserver {
  static const eventDrivenConnectivityEnabled =
      bool.fromEnvironment('OMI_EVENT_DRIVEN_CONNECTIVITY', defaultValue: true);
  static const _recheckInterval = Duration(seconds: 3);
  static const _offlineRetryDelays = [
    Duration(seconds: 15),
    Duration(seconds: 30),
    Duration(minutes: 1),
    Duration(minutes: 2),
    Duration(minutes: 5),
  ];

  static ConnectivityService? _instance;
  factory ConnectivityService() => _instance ??= ConnectivityService._internal();

  /// The HTTP pool can report a failed transport even before app startup.
  /// Only probe an initialized, online service. Offline recovery has its own
  /// backoff, and a test that never initializes the singleton stays hermetic.
  static void recheckIfInitialized() {
    final service = _instance;
    if (service == null ||
        service._disposed ||
        !service._isInitialized ||
        !service._eventDriven ||
        !service._isConnected) {
      return;
    }
    unawaited(service.recheck());
  }

  ConnectivityService._internal()
      : _readInterfaces = null,
        _interfaceChanges = null,
        _probeInternet = null,
        _refreshTicks = null,
        _newStopwatch = Stopwatch.new,
        _eventDriven = eventDrivenConnectivityEnabled;

  @visibleForTesting
  ConnectivityService.forTesting({
    required Future<List<ConnectivityResult>> Function() readInterfaces,
    required Stream<List<ConnectivityResult>> interfaceChanges,
    required Future<bool> Function() probeInternet,
    Stream<void>? refreshTicks,
    Stopwatch Function() newStopwatch = Stopwatch.new,
    bool eventDriven = true,
  })  : _readInterfaces = readInterfaces,
        _interfaceChanges = interfaceChanges,
        _probeInternet = probeInternet,
        _refreshTicks = refreshTicks,
        _newStopwatch = newStopwatch,
        _eventDriven = eventDriven;

  final Future<List<ConnectivityResult>> Function()? _readInterfaces;
  final Stream<List<ConnectivityResult>>? _interfaceChanges;
  final Future<bool> Function()? _probeInternet;
  final Stream<void>? _refreshTicks;
  final Stopwatch Function() _newStopwatch;
  final bool _eventDriven;

  // Lazy: Env is not initialized when tests construct the singleton.
  late final InternetConnection _internetConnection = createConnectivityChecker(
    physicalQualification: PhysicalQualification.enabled,
    profile: Env.profile,
    apiBaseUrl: Env.apiBaseUrl!,
  );
  InternetConnection get internetConnection => _internetConnection;
  late final Connectivity _connectivity = Connectivity();
  StreamSubscription<List<ConnectivityResult>>? _connectivitySubscription;
  StreamSubscription<void>? _probeSubscription;
  WidgetsBinding? _binding;

  final _connectionChangeController = StreamController<bool>.broadcast();
  Stream<bool> get onConnectionChange => _connectionChangeController.stream;

  /// Fires when the set of active interfaces changes while one remains (wifi ->
  /// cellular). [onConnectionChange] stays silent for those: the phone never
  /// reported offline, yet sockets and uploads on the old interface are dead.
  final _networkChangeController = StreamController<void>.broadcast();
  Stream<void> get onNetworkChange => _networkChangeController.stream;
  String? _networkSignature;
  Stopwatch? _sinceInterfaceChange;
  int? get interfaceChangeAgeMs => _sinceInterfaceChange?.elapsedMilliseconds;
  String get observedInterface => switch (_networkSignature) {
        'wifi' => 'wifi',
        'mobile' => 'cellular',
        'none' => 'offline',
        null => 'unknown',
        final signature when signature.contains(',') => 'mixed',
        _ => 'other',
      };

  /// Order-independent identity of the active interfaces.
  @visibleForTesting
  static String networkSignature(List<ConnectivityResult> result) =>
      (result.map((r) => r.name).toList()..sort()).join(',');

  bool _isConnected = true;
  bool get isConnected => _isConnected;
  bool _isInitialized = false;
  Future<void>? _initializing;
  bool _disposed = false;
  bool _interfaceKnown = false;
  bool _hasInterface = false;
  bool _interfaceStale = false;
  int _networkRevision = 0;
  int _probeRevision = 0;
  Future<void>? _resumeCheck;
  bool _resumeAgain = false;
  Future<bool>? _inFlightProbe;
  Stopwatch? _sinceLastProbe;
  ({Timer timer, Completer<bool> result})? _queuedRecheck;
  Timer? _offlineRetry;
  int _offlineRetryIndex = 0;

  /// Completes once the active interfaces are known and, unless [awaitProbe] is false, the first
  /// reachability probe has answered. Launch does not wait for the probe: it can take three seconds
  /// on a dead network, and [isConnected] stays true until it fails.
  Future<void> init({bool awaitProbe = true}) {
    if (_disposed) return Future.error(StateError('ConnectivityService is disposed'));
    if (_isInitialized) return Future.value();
    return _initializing ??= _initialize(awaitProbe);
  }

  Future<void> _initialize(bool awaitProbe) async {
    final revision = _networkRevision;
    try {
      if (_eventDriven && _readInterfaces == null) {
        _binding = WidgetsBinding.instance..addObserver(this);
      }
      // Subscribe before the snapshot so an interface change during startup
      // takes precedence over the older snapshot.
      _connectivitySubscription = (_interfaceChanges ?? _connectivity.onConnectivityChanged).listen(
        (result) => unawaited(_handleConnectivityChange(result, debounceUnchanged: true)),
        onError: (Object error) {
          _interfaceStale = true;
          Logger.debug('Network interface stream failed: ${error.runtimeType}');
        },
        onDone: () => _interfaceStale = true,
      );
      if (!_eventDriven) {
        _probeSubscription = (_refreshTicks ?? Stream<void>.periodic(const Duration(seconds: 10), (_) {})).listen(
          (_) => unawaited(_refreshInternet()),
        );
      }
      final result = await _checkConnectivity();
      if (_isCurrentNetwork(revision)) {
        final probe = _handleConnectivityChange(result);
        awaitProbe ? await probe : unawaited(probe);
      }
      if (!_disposed) _isInitialized = true;
    } catch (_) {
      _invalidateNetworkWork();
      try {
        await Future.wait(_removeObservers());
      } finally {
        _initializing = null;
      }
      rethrow;
    }
  }

  Future<List<ConnectivityResult>> _checkConnectivity() => _readInterfaces?.call() ?? _connectivity.checkConnectivity();

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    // Android can miss interface broadcasts while backgrounded. Even an
    // unchanged transport type after a pause can be a different network.
    if (state == AppLifecycleState.paused) {
      _interfaceStale = true;
      _resumeAgain = false;
    }
    if (state == AppLifecycleState.resumed) unawaited(onAppResumed());
  }

  Future<void> onAppResumed() {
    if (!_eventDriven || _disposed || (_isConnected && !_interfaceStale)) return Future.value();
    if (!_isInitialized) {
      // The init caller owns reporting and retrying initialization failures.
      return _initializing?.then((_) => onAppResumed(), onError: (Object _) {}) ?? Future.value();
    }
    final pending = _resumeCheck;
    if (pending != null) {
      if (_interfaceStale) _resumeAgain = true;
      return pending;
    }
    return _resumeCheck = _refreshOnResume().whenComplete(() async {
      _resumeCheck = null;
      if (_resumeAgain) {
        _resumeAgain = false;
        await onAppResumed();
      }
    });
  }

  Future<void> _refreshOnResume() async {
    final revision = _networkRevision;
    final wasStale = _interfaceStale;
    // Clear at admission so a pause or stream error during the await remains stale.
    _interfaceStale = false;
    final List<ConnectivityResult> result;
    try {
      result = await _checkConnectivity();
    } catch (error) {
      if (!_isCurrentNetwork(revision)) return;
      _interfaceStale = true;
      Logger.debug('Network interface resume check failed: ${error.runtimeType}');
      await _refreshInternet();
      return;
    }
    if (!_isCurrentNetwork(revision)) return;
    if (wasStale && networkSignature(result) == _networkSignature) {
      // A same-type replacement can still invalidate a pre-resume probe.
      _invalidateNetworkWork();
    }
    await _handleConnectivityChange(result);
  }

  /// Revalidate after a transport failure. Concurrent callers share a probe,
  /// deferring it if necessary to keep three seconds between probe starts.
  Future<bool> recheck() => _refreshInternet(debounce: true);

  void dispose() {
    if (_disposed) return;
    _disposed = true;
    _invalidateNetworkWork();
    for (final cancellation in _removeObservers()) {
      unawaited(cancellation);
    }
    unawaited(_connectionChangeController.close());
    unawaited(_networkChangeController.close());
  }

  Iterable<Future<void>> _removeObservers() sync* {
    _binding?.removeObserver(this);
    _binding = null;
    final connectivity = _connectivitySubscription;
    final probe = _probeSubscription;
    _connectivitySubscription = null;
    _probeSubscription = null;
    if (connectivity != null) yield connectivity.cancel();
    if (probe != null) yield probe.cancel();
  }

  void _invalidateNetworkWork() {
    _networkRevision++;
    _probeRevision++;
    _inFlightProbe = null;
    _sinceLastProbe = null;
    final queued = _takeQueuedRecheck();
    // Let the synchronous interface update publish before answering a
    // superseded recheck with the current state.
    queued?.complete(Future<bool>.microtask(() => _isConnected));
    _resetOfflineRetry();
  }

  bool _isCurrentNetwork(int network) => !_disposed && network == _networkRevision;

  Future<void> _handleConnectivityChange(List<ConnectivityResult> result, {bool debounceUnchanged = false}) async {
    if (_disposed) return;
    final signature = networkSignature(result);
    if (_eventDriven && _networkSignature == signature) {
      await _refreshInternet(debounce: debounceUnchanged);
      return;
    }
    _invalidateNetworkWork();
    _interfaceKnown = true;
    // VPN, Bluetooth tethering and other interfaces can carry internet too.
    // Reachability still has to pass before they are considered online.
    _hasInterface = result.any((interface) => interface != ConnectivityResult.none);
    final changed = _networkSignature != null && signature != _networkSignature;
    if (changed) _sinceInterfaceChange = _newStopwatch()..start();
    _networkSignature = signature;
    if (changed && _hasInterface && !_networkChangeController.isClosed) _networkChangeController.add(null);
    await _refreshInternet();
  }

  Future<bool> _refreshInternet({bool debounce = false}) {
    if (_disposed || !_interfaceKnown) return Future.value(_isConnected);
    if (!_hasInterface) {
      _updateConnectionState(false);
      return Future.value(false);
    }
    if (_eventDriven || debounce) {
      final pending = _inFlightProbe;
      if (pending != null) return pending;
    }
    final elapsed = _sinceLastProbe?.elapsed ?? _recheckInterval;
    if (debounce && elapsed < _recheckInterval) {
      return _queueRecheck(_recheckInterval - elapsed);
    }
    _sinceLastProbe = _newStopwatch()..start();
    final pending = _inFlightProbe = _probe(_networkRevision, ++_probeRevision);
    _takeQueuedRecheck()?.complete(pending);
    return pending;
  }

  Future<bool> _queueRecheck(Duration delay) {
    final queued = _queuedRecheck;
    if (queued != null) return queued.result.future;
    final network = _networkRevision;
    final result = Completer<bool>();
    _queuedRecheck = (
      timer: Timer(delay, () {
        if (_isCurrentNetwork(network)) unawaited(_refreshInternet());
      }),
      result: result,
    );
    return result.future;
  }

  Completer<bool>? _takeQueuedRecheck() {
    final queued = _queuedRecheck;
    _queuedRecheck = null;
    queued?.timer.cancel();
    return queued?.result;
  }

  Future<bool> _probe(int network, int probe) async {
    bool connected;
    try {
      connected = await Future<bool>.sync(() => _probeInternet?.call() ?? _internetConnection.hasInternetAccess);
    } catch (error) {
      Logger.debug('Internet reachability probe failed: ${error.runtimeType}');
      connected = false;
    }
    if (!_isCurrentNetwork(network) || probe != _probeRevision) return _isConnected;
    _inFlightProbe = null;
    _updateConnectionState(connected);
    return connected;
  }

  void _resetOfflineRetry() {
    _offlineRetry?.cancel();
    _offlineRetry = null;
    _offlineRetryIndex = 0;
  }

  void _reconcileOfflineRetry() {
    if (!_eventDriven) return;
    if (_isConnected || !_hasInterface) {
      _resetOfflineRetry();
      return;
    }
    if (_offlineRetry != null) return;
    final network = _networkRevision;
    _offlineRetry = Timer(_offlineRetryDelays[_offlineRetryIndex], () {
      if (!_isCurrentNetwork(network)) return;
      _offlineRetry = null;
      if (_offlineRetryIndex < _offlineRetryDelays.length - 1) _offlineRetryIndex++;
      unawaited(_refreshInternet());
    });
  }

  void _updateConnectionState(bool newIsConnected) {
    if (_isConnected != newIsConnected) {
      _isConnected = newIsConnected;
      _connectionChangeController.add(_isConnected);
    }
    _reconcileOfflineRetry();
  }
}

/// Ordinary production consumers need internet access, not backend readiness.
/// Any successful non-Omi HEAD is enough. Apple's connectivity host provides
/// an independent alternative when Cloudflare is blocked. Local/non-prod
/// profiles instead check their configured backend so a private offline fixture
/// cannot be made "online" by an unrelated public host.
InternetConnection createConnectivityChecker({
  required bool physicalQualification,
  required AppEnvironmentProfile profile,
  required String apiBaseUrl,
}) =>
    InternetConnection.createInstance(
      useDefaultOptions: false,
      enableStrictCheck: false,
      checkInterval: const Duration(seconds: 10),
      customCheckOptions: connectivityProbeOptions(
        physicalQualification: physicalQualification,
        profile: profile,
        apiBaseUrl: apiBaseUrl,
      ),
    );

List<InternetCheckOption> connectivityProbeOptions({
  required bool physicalQualification,
  required AppEnvironmentProfile profile,
  required String apiBaseUrl,
}) {
  final base = Uri.parse(apiBaseUrl.endsWith('/') ? apiBaseUrl : '$apiBaseUrl/');
  final privateProbe = physicalQualification || profile != AppEnvironmentProfile.production;
  // Even a dev override must not restore the production edge's periodic load.
  final uris = privateProbe && base.host != 'api.omi.me'
      ? [base.resolve('v1/health')]
      : [
          Uri.parse('https://one.one.one.one'),
          Uri.parse('https://captive.apple.com/'),
        ];
  return [
    for (final uri in uris)
      InternetCheckOption(
        uri: uri,
        timeout: const Duration(seconds: 3),
        responseStatusFn: (response) => response.statusCode == 200,
      ),
  ];
}
