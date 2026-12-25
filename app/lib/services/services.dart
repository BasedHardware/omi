import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_background_service/flutter_background_service.dart';
import 'package:flutter_sound/flutter_sound.dart';

import 'package:omi/backend/http/http_pool_manager.dart';
import 'package:omi/services/connectivity_service.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/sockets.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';

class ServiceManager {
  late IMicRecorderService _mic;
  late DeviceService _device;
  late ISocketService _socket;
  late IWalService _wal;
  static ServiceManager? _instance;

  static ServiceManager _create() {
    ServiceManager sm = ServiceManager();
    sm._mic = MicRecorderBackgroundService(runner: BackgroundService());
    sm._device = DeviceService();
    // iOS 18+: saved devices move to Apple's accessory setup on the first launch after the update;
    // reconnect the saved one as soon as that finishes rather than waiting for the next trigger.
    AccessorySetup.instance.events.listen((event) {
      if (event.name == 'migrationFinished' && event.ids('migrated').isNotEmpty) {
        unawaited(sm._device.reconnectSavedDevice('accessory_migrated'));
      }
      final migration = event.migrationTelemetry;
      if (migration != null) const TypedEvents().emit(migration);
    });
    AccessorySetup.instance.listen();
    sm._socket = SocketServicePool();
    sm._wal = WalService(fleetConnection: sm._device.connectionFor);

    return sm;
  }

  static bool get isInitialized => _instance != null;

  static ServiceManager instance() {
    if (_instance == null) {
      throw Exception("Service manager is not initiated");
    }

    return _instance!;
  }

  IMicRecorderService get mic => _mic;

  DeviceService get device => _device;

  ISocketService get socket => _socket;

  IWalService get wal => _wal;

  static StreamSubscription<void>? _networkChanges;

  /// Creates the one manager. Called again after it failed or got stuck, it finishes that same one.
  static Future<void> init() async {
    _instance ??= ServiceManager._create();
    await ConnectivityService().init(awaitProbe: false);
    // Pooled sockets opened on the previous network fail once reused there.
    _networkChanges ??=
        ConnectivityService().onNetworkChange.listen((_) => HttpPoolManager.instance.resetConnections());
  }

  Future<void> start() async {
    _device.start();
    _wal.start();
  }

  Future<void> deinit() async {
    ConnectivityService().dispose();
    if (!LocalWalSyncImpl.stopTailDrainEnabled) await _wal.stop();
    try {
      _mic.stop();
      await _device.stop();
    } finally {
      if (LocalWalSyncImpl.stopTailDrainEnabled) await _wal.stop();
    }
  }
}

enum BackgroundServiceStatus { initiated, running }

@pragma('vm:entry-point')
Future<bool> onIosBackground(ServiceInstance service) async {
  WidgetsFlutterBinding.ensureInitialized();

  return true;
}

@pragma('vm:entry-point')
Future onStart(ServiceInstance service) async {
  // Recorder
  MicRecorderService? recorder;
  Future<void>? opening;
  Future<void> openRecorder() async {
    recorder = MicRecorderService(isInBG: Platform.isAndroid ? true : false);
    try {
      await recorder?.start(
        onByteReceived: (bytes) {
          Uint8List audioBytes = bytes;
          List<dynamic> audioBytesList = audioBytes.toList();
          service.invoke("recorder.ui.audioBytes", {"data": audioBytesList});
        },
        onStop: () {
          service.invoke("recorder.ui.stateUpdate", {"state": 'stopped'});
        },
        onRecording: () {
          service.invoke("recorder.ui.stateUpdate", {"state": 'recording'});
        },
        onStalled: () {
          service.invoke("recorder.ui.stalled");
        },
      );
    } catch (e) {
      service.invoke("recorder.ui.stateUpdate", {"state": 'error', "error": e.toString()});
    }
  }

  service.on('recorder.start').listen((_) {
    opening = openRecorder();
  });

  Future<void> closeRecorder() async {
    await opening;
    final active = recorder;
    if (active == null || active.status == RecorderServiceStatus.stop) return;
    await active.stopAndClose();
  }

  // watchdog
  Timer? watchdog;

  service.on('recorder.stop').listen((_) => closeRecorder());
  service.on('stop').listen((_) async {
    watchdog?.cancel();
    await closeRecorder();
    service.stopSelf();
  });

  var pongAt = DateTime.now();
  service.on('pong').listen((event) async {
    pongAt = DateTime.now();
  });
  watchdog = Timer.periodic(const Duration(seconds: 5), (timer) async {
    if (pongAt.isBefore(DateTime.now().subtract(const Duration(seconds: 15)))) {
      timer.cancel();
      await closeRecorder();
      service.stopSelf();
      return;
    }
    service.invoke("ui.ping");
  });
}

class BackgroundService {
  late FlutterBackgroundService _service;
  BackgroundServiceStatus? _status;
  StreamSubscription? _pingSubscription;
  Future<void>? _stopping;
  bool _stopPending = false;

  BackgroundServiceStatus? get status => _status;

  Future<void> init() async {
    _service = FlutterBackgroundService();
    _status = BackgroundServiceStatus.initiated;

    await _service.configure(
      iosConfiguration: IosConfiguration(autoStart: false, onForeground: onStart, onBackground: onIosBackground),
      androidConfiguration: AndroidConfiguration(
        autoStart: false,
        onStart: onStart,
        isForegroundMode: true,
        autoStartOnBoot: false,
        foregroundServiceTypes: [AndroidForegroundType.microphone],
      ),
    );

    _status = BackgroundServiceStatus.initiated;
  }

  Future<void> ensureRunning() async {
    // A stop sent for the last voice note ends with stopSelf(); starting before it lands would
    // have that stopSelf() kill the new recording.
    if (_stopPending) await (_stopping ?? _awaitStopped());
    if (_stopPending) throw StateError('The previous microphone service is still stopping');
    await init();
    await start();
  }

  Future<void> start() async {
    _service.startService();

    // status
    if (await _service.isRunning()) {
      _status = BackgroundServiceStatus.running;
    }

    // heartbeat: one listener per running service, not one more per start.
    await _pingSubscription?.cancel();
    _pingSubscription = _service.on('ui.ping').listen((event) {
      _service.invoke("pong");
    });
  }

  /// Stops the microphone foreground service. Without this it stays up after the voice note,
  /// kept alive by the UI answering its watchdog pings.
  void stop() {
    Logger.debug("invoke stop");
    if (_status == null) return;
    _pingSubscription?.cancel();
    _pingSubscription = null;
    _service.invoke("stop");
    _status = BackgroundServiceStatus.initiated;
    _stopPending = true;
    _stopping ??= _awaitStopped();
  }

  Future<void> _awaitStopped() async {
    try {
      for (var i = 0; i < 30; i++) {
        if (!await _service.isRunning()) {
          _stopPending = false;
          return;
        }
        await Future<void>.delayed(const Duration(milliseconds: 100));
      }
    } catch (e) {
      Logger.debug('background service stop check failed: $e');
    } finally {
      _stopping = null;
    }
  }

  void onStop(ServiceInstance instance) async {
    _service.invoke("recorder.stateUpdate", {"state": 'stopped'});
    instance.stopSelf();
  }

  void startRecorder({
    required Function(Uint8List bytes) onByteReceived,
    Function()? onRecording,
    Function()? onStop,
    Function()? onInitializing,
    Function()? onStalled,
  }) {
    StreamSubscription? recordAudioByteStream = _service.on('recorder.ui.audioBytes').listen((event) {
      Uint8List bytes = Uint8List.fromList(event!['data'].cast<int>());
      onByteReceived(bytes);
    });
    StreamSubscription? recordStalledStream;
    if (onStalled != null) {
      recordStalledStream = _service.on('recorder.ui.stalled').listen((event) {
        onStalled();
      });
    }
    StreamSubscription? recordStateStream;
    recordStateStream = _service.on('recorder.ui.stateUpdate').listen((event) {
      if (event!['state'] == 'recording') {
        if (onRecording != null) {
          onRecording();
        }
      } else if (event['state'] == 'initializing') {
        if (onInitializing != null) {
          onInitializing();
        }
      } else if (event['state'] == 'stopped' || event['state'] == 'error') {
        // Close streams
        recordAudioByteStream.cancel();
        recordStalledStream?.cancel();
        recordStateStream?.cancel();

        // Callback
        if (onStop != null) {
          onStop();
        }
      }
    });

    // tell service > start record
    _service.invoke("recorder.start");
  }

  void stopRecorder() {
    _service.invoke("recorder.stop");
  }
}

enum RecorderServiceStatus { initialising, recording, stop }

abstract class IMicRecorderService {
  Future<void> start({
    required Function(Uint8List bytes) onByteReceived,
    Function()? onRecording,
    Function()? onStop,
    Function()? onInitializing,
    Function()? onStalled,
    // Optional audio-session interruption callback used by recorder implementations that report it.
    Function(bool began)? onInterruption,
  });

  // Legacy recorder interface used by capture fixtures. Production Transcribe
  // Later writes wearable audio through its device-specific batch route.
  Future<void> startBatch({
    Function()? onStop,
    Function(bool began)? onInterruption,
    Function()? onBatchStalled,
    Function(String code, String message)? onError,
  });

  void stop();

  /// Optional recorder liveness probe after the app returns to foreground.
  void probeStallAfterForeground();
}

class MicRecorderBackgroundService implements IMicRecorderService {
  late BackgroundService _runner;
  Object? _lease;
  bool _sentStart = false;

  MicRecorderBackgroundService({required BackgroundService runner}) {
    _runner = runner;
  }

  @override
  Future<void> start({
    required Function(Uint8List bytes) onByteReceived,
    Function()? onRecording,
    Function()? onStop,
    Function()? onInitializing,
    Function()? onStalled,
    Function(bool began)? onInterruption,
  }) async {
    final lease = MicrophoneAccess.acquire();
    _lease = lease;
    try {
      await _runner.ensureRunning();
      if (!identical(_lease, lease)) {
        // Stopped while the service was starting, and no newer start owns it now.
        if (_lease == null) _runner.stop();
        return;
      }
      _sentStart = true;

      _runner.startRecorder(
        onByteReceived: onByteReceived,
        onRecording: onRecording,
        onStop: () {
          MicrophoneAccess.release(lease);
          if (identical(_lease, lease)) {
            _lease = null;
            _sentStart = false;
            // No newer recording started: let the microphone foreground service go.
            _runner.stop();
          }
          onStop?.call();
        },
        onInitializing: onInitializing,
        onStalled: onStalled,
      );
    } catch (_) {
      MicrophoneAccess.release(lease);
      if (identical(_lease, lease)) _lease = null;
      rethrow;
    }
  }

  @override
  Future<void> startBatch({
    Function()? onStop,
    Function(bool began)? onInterruption,
    Function()? onBatchStalled,
    Function(String code, String message)? onError,
  }) async {
    throw UnsupportedError('batch capture requires the native recorder');
  }

  @override
  void stop() {
    if (_lease == null) return;
    if (_sentStart) {
      _runner.stopRecorder();
    } else {
      MicrophoneAccess.release(_lease);
      _lease = null;
    }
  }

  @override
  void probeStallAfterForeground() {}
}

class MicRecorderService implements IMicRecorderService {
  // Window without a single audio byte that counts as a stall.
  // Phone mic at 16 kHz/PCM16 emits ~10 buffer events per second; 3 s of silence
  // is well past any normal jitter and comfortably covers an iOS audio-session
  // interruption (the OS pauses the engine, bytes stop flowing immediately).
  static const Duration _stallThreshold = Duration(seconds: 3);
  static const Duration _stallCheckInterval = Duration(seconds: 1);

  RecorderServiceStatus? _status;

  late FlutterSoundRecorder _recorder;
  StreamController<Uint8List>? _controller;

  Function(Uint8List bytes)? _onByteReceived;
  Function? _onRecording;
  Function? _onStop;
  Function? _onStalled;

  bool _isInBG = false;

  DateTime? _lastByteAt;
  Timer? _stallTimer;
  bool _stallReported = false;

  MicRecorderService({bool isInBG = false}) {
    _recorder = FlutterSoundRecorder();
    _isInBG = isInBG;
  }

  get status => _status;

  @override
  Future<void> start({
    required Function(Uint8List bytes) onByteReceived,
    Function()? onRecording,
    Function()? onStop,
    Function()? onInitializing,
    Function()? onStalled,
    Function(bool began)? onInterruption,
  }) async {
    if (_status == RecorderServiceStatus.recording) {
      throw Exception("Recorder is recording, please stop it before start new recording.");
    }
    if (_status == RecorderServiceStatus.initialising) {
      throw Exception("Recorder is initialising");
    }

    _closing = null;
    _status = RecorderServiceStatus.initialising;

    // callback
    _onByteReceived = onByteReceived;
    _onStop = onStop;
    _onRecording = onRecording;
    _onStalled = onStalled;

    try {
      // new record
      await _recorder.openRecorder(isBGService: _isInBG);
      final controller = StreamController<Uint8List>();
      _controller = controller;

      await _recorder.startRecorder(
        toStream: controller.sink,
        codec: Codec.pcm16,
        numChannels: 1,
        sampleRate: 16000,
        bufferSize: 8192,
      );
      _lastByteAt = DateTime.now();
      _stallReported = false;
      controller.stream.listen((buffer) {
        _lastByteAt = DateTime.now();
        _stallReported = false;
        if (_onByteReceived != null) {
          _onByteReceived!(buffer);
        }
      });

      _stallTimer?.cancel();
      _stallTimer = Timer.periodic(_stallCheckInterval, (_) {
        // The stream going silent for longer than the threshold means the native
        // audio engine has stopped delivering bytes — on iOS this happens when
        // AVAudioSession is interrupted (incoming call) and is not resumed.
        if (_stallReported || _lastByteAt == null) return;
        if (DateTime.now().difference(_lastByteAt!) >= _stallThreshold) {
          _stallReported = true;
          _onStalled?.call();
        }
      });

      _status = RecorderServiceStatus.recording;
      if (_onRecording != null) {
        _onRecording!();
      }
    } catch (_) {
      _status = RecorderServiceStatus.stop;
      _stallTimer?.cancel();
      _stallTimer = null;
      _lastByteAt = null;
      _stallReported = false;
      try {
        await _recorder.stopRecorder();
      } catch (_) {}
      try {
        await _recorder.closeRecorder();
      } catch (_) {}
      try {
        _controller?.close();
      } catch (_) {}
      rethrow;
    }
    return;
  }

  @override
  Future<void> startBatch({
    Function()? onStop,
    Function(bool began)? onInterruption,
    Function()? onBatchStalled,
    Function(String code, String message)? onError,
  }) async {
    throw UnsupportedError('batch capture requires the native recorder');
  }

  @override
  void stop() => unawaited(stopAndClose());

  Future<void>? _closing;
  Future<void> stopAndClose() => _closing ??= _closeRecorder();

  Future<void> _closeRecorder() async {
    _stallTimer?.cancel();
    _stallTimer = null;
    _lastByteAt = null;
    _stallReported = false;

    try {
      await _recorder.stopRecorder();
    } finally {
      await _recorder.closeRecorder();
    }
    await _controller?.close();

    // callback
    _status = RecorderServiceStatus.stop;
    if (_onStop != null) {
      _onStop!();
    }

    _onByteReceived = null;
    _onStop = null;
    _onRecording = null;
    _onStalled = null;
  }

  @override
  void probeStallAfterForeground() {}
}
