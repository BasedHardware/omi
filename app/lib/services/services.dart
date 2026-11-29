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
import 'package:omi/services/mic/mic_arbiter.dart';
import 'package:omi/services/mic/native_mic_recorder_service.dart';
import 'package:omi/services/sockets.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/utils/logger.dart';

class ServiceManager {
  late IMicRecorderService _mic;
  late IMicRecorderService _phoneMic;
  late DeviceService _device;
  late ISocketService _socket;
  late IWalService _wal;
  static ServiceManager? _instance;

  static ServiceManager _create() {
    ServiceManager sm = ServiceManager();
    final micArbiter = MicArbiter();
    sm._mic = ArbitratedMic(
      inner: MicRecorderBackgroundService(runner: BackgroundService()),
      arbiter: micArbiter,
      owner: 'mic',
    );
    // Conversation capture uses the native recorder on iOS (AVAudioEngine) and
    // Android (AudioRecord); chat voice memos and the speech profile stay on the
    // flutter_sound path via [mic]. The shared arbiter keeps the two stacks from
    // contending for the microphone.
    // iOS lengthens the healthy-state watchdog poll (5s, deadline-capped).
    // Android keeps the 1s poll; its native heartbeat also does mode checks
    // that this flag must not slow down.
    sm._phoneMic = (Platform.isIOS || Platform.isAndroid)
        ? ArbitratedMic(
            inner: NativeMicRecorderService(paceHealthyChecks: Platform.isIOS),
            arbiter: micArbiter,
            owner: 'conversation',
          )
        : sm._mic;
    sm._device = DeviceService();
    // iOS 18+: saved devices move to Apple's accessory setup on the first launch after the update;
    // reconnect the saved one as soon as that finishes rather than waiting for the next trigger.
    AccessorySetup.instance.listen();
    AccessorySetup.instance.events.where((event) => event.name == 'migrationFinished').listen((event) {
      if (event.ids('migrated').isNotEmpty) unawaited(sm._device.reconnectSavedDevice('accessory_migrated'));
    });
    sm._socket = SocketServicePool();
    sm._wal = WalService(fleetConnection: sm._device.connectionFor);

    return sm;
  }

  static ServiceManager instance() {
    if (_instance == null) {
      throw Exception("Service manager is not initiated");
    }

    return _instance!;
  }

  IMicRecorderService get mic => _mic;

  /// The recorder for conversation capture: native on iOS and Android,
  /// flutter_sound elsewhere. Chat voice memos and speech profile keep using [mic].
  IMicRecorderService get phoneMic => _phoneMic;

  DeviceService get device => _device;

  ISocketService get socket => _socket;

  IWalService get wal => _wal;

  static Future<void> init() async {
    if (_instance != null) {
      throw Exception("Service manager is initiated");
    }
    _instance = ServiceManager._create();
    await ConnectivityService().init();
    // Pooled sockets opened on the previous network fail once reused there.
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
      if (!identical(_phoneMic, _mic)) {
        _phoneMic.stop();
      }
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
  service.on('recorder.start').listen((event) async {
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
  });

  service.on('recorder.stop').listen((event) async {
    service.invoke("recorder.ui.stateUpdate", {"state": 'stopped'});
    recorder?.stop();
  });

  service.on('stop').listen((event) async {
    if (recorder?.status != RecorderServiceStatus.stop) {
      recorder?.stop();
    }
    service.invoke("recorder.ui.stateUpdate", {"state": 'stopped'});
    service.stopSelf();
  });

  // watchdog
  var pongAt = DateTime.now();
  service.on('pong').listen((event) async {
    pongAt = DateTime.now();
  });
  Timer.periodic(const Duration(seconds: 5), (timer) async {
    if (pongAt.isBefore(DateTime.now().subtract(const Duration(seconds: 15)))) {
      // retire
      if (recorder?.status != RecorderServiceStatus.stop) {
        recorder?.stop();
      }
      service.invoke("recorder.ui.stateUpdate", {"state": 'stopped'});
      service.stopSelf();
      return;
    }
    service.invoke("ui.ping");
  });
}

class BackgroundService {
  late FlutterBackgroundService _service;
  BackgroundServiceStatus? _status;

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
    await init();
    await start();
  }

  Future<void> start() async {
    _service.startService();

    // status
    if (await _service.isRunning()) {
      _status = BackgroundServiceStatus.running;
    }

    // heartbeat
    _service.on('ui.ping').listen((event) {
      _service.invoke("pong");
    });
  }

  void stop() {
    Logger.debug("invoke stop");
    if (_status == null) return;
    _service.invoke("stop");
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
      } else if (event['state'] == 'stopped') {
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
    if (_status == null) return;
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
    // Fired with began=true/false around an audio-session interruption. Only
    // NativeMicRecorderService emits it — capture resumes natively; Dart just
    // mirrors the state.
    Function(bool began)? onInterruption,
  });

  // Transcribe Later capture: audio is opus-encoded and written to WAL-compatible
  // .bin files natively (no onByteReceived — nothing streams to Dart). onBatchStalled
  // fires when the native liveness feed (onBatchProgress) goes silent; onError
  // forwards non-fatal native failures (e.g. batch_storage_full). Requires the native
  // recorder (`ServiceManager.phoneMic` on iOS/Android); the flutter_sound
  // implementations throw UnsupportedError.
  Future<void> startBatch({
    Function()? onStop,
    Function(bool began)? onInterruption,
    Function()? onBatchStalled,
    Function(String code, String message)? onError,
  });

  void stop();

  /// Soft-rearm frame/progress liveness after the app returns to foreground.
  /// iOS may suspend Dart timers while Stage Manager lets another app steal
  /// the mic (#4706). Must not immediately escalate — that races native rebuild
  /// and false-restarts healthy sessions. No-op on flutter_sound stacks.
  void probeStallAfterForeground();
}

class MicRecorderBackgroundService implements IMicRecorderService {
  late BackgroundService _runner;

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
    await _runner.ensureRunning();

    _runner.startRecorder(
      onByteReceived: onByteReceived,
      onRecording: onRecording,
      onStop: onStop,
      onInitializing: onInitializing,
      onStalled: onStalled,
    );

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
  void stop() {
    _runner.stopRecorder();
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
  void stop() {
    _stallTimer?.cancel();
    _stallTimer = null;
    _lastByteAt = null;
    _stallReported = false;

    _recorder.stopRecorder();
    _recorder.closeRecorder();
    _controller?.close();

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
