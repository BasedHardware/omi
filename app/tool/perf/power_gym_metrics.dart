import 'dart:async';
import 'dart:convert';
import 'dart:developer' as developer;
import 'dart:ffi';
import 'dart:io';
import 'dart:isolate';

import 'package:ffi/ffi.dart';
import 'package:flutter/foundation.dart';

/// Process-wide CPU time (all threads), in microseconds on Darwin and Linux.
int processCpuMicros() => _clock();

final _clock = _libc.lookupFunction<Long Function(), int Function()>('clock');

// The native durability channel only allows app Documents. Use directory
// fsync on the isolated fixture volume; an error still fails the WAL write.
Future<void> gymSyncDirectory(Directory directory) async {
  final name = directory.path.toNativeUtf8();
  try {
    final fd = _open(name, 0); // O_RDONLY
    if (fd < 0) throw FileSystemException('open directory failed', directory.path);
    try {
      if (_fsync(fd) != 0) throw FileSystemException('directory fsync failed', directory.path);
    } finally {
      _close(fd);
    }
  } finally {
    malloc.free(name);
  }
}

final _libc = Platform.isAndroid ? DynamicLibrary.open('libc.so') : DynamicLibrary.process();
final _open = _libc.lookupFunction<Int32 Function(Pointer<Utf8>, Int32), int Function(Pointer<Utf8>, int)>('open');
final _fsync = _libc.lookupFunction<Int32 Function(Int32), int Function(int)>('fsync');
final _close = _libc.lookupFunction<Int32 Function(Int32), int Function(int)>('close');

class GymCounters {
  final _wall = Stopwatch()..start();
  final _vmStartUs = developer.Timeline.now;
  final _epochStartUs = DateTime.now().microsecondsSinceEpoch;
  final _cpu = processCpuMicros();
  final _rss = ProcessInfo.currentRss;
  final _peak = ProcessInfo.maxRss;

  Map<String, Object?> finish() => {
        'wall_ms': _wall.elapsedMicroseconds / 1000,
        'measurement_vm_start_us': _vmStartUs,
        'measurement_vm_end_us': developer.Timeline.now,
        'measurement_start_epoch_s': _epochStartUs / 1e6,
        'cpu_ms': (processCpuMicros() - _cpu) / 1000,
        'current_rss_bytes': ProcessInfo.currentRss,
        'max_rss_bytes': ProcessInfo.maxRss,
        'current_rss_delta_bytes': ProcessInfo.currentRss - _rss,
        'max_rss_delta_bytes': ProcessInfo.maxRss - _peak,
      };
}

/// The two barriers bracket the measured code. The host can turn profiling on
/// before work starts and collect samples before the Flutter isolate exits.
class GymObservation {
  GymObservation(this.enabled);
  final bool enabled;
  final _start = Completer<void>();
  final _finish = Completer<void>();
  String? _receipt;
  bool _attached = false;

  Future<void> start() async {
    if (!enabled) return;
    developer.registerExtension('ext.omi.power.start', (_, __) async {
      if (!_start.isCompleted) _start.complete();
      return developer.ServiceExtensionResponse.result('{}');
    });
    developer.registerExtension('ext.omi.power.receipt', (_, __) async {
      final receipt = _receipt;
      if (receipt == null) {
        return developer.ServiceExtensionResponse.error(
            developer.ServiceExtensionResponse.extensionError, 'Power receipt is not ready');
      }
      return developer.ServiceExtensionResponse.result(receipt);
    });
    developer.registerExtension('ext.omi.power.finish', (_, __) async {
      if (!_finish.isCompleted) _finish.complete();
      return developer.ServiceExtensionResponse.result('{}');
    });
    final info = await developer.Service.getInfo();
    if (info.serverUri == null) return;
    debugPrintSynchronously('OMI_POWER_VM ${jsonEncode({
          'uri': info.serverUri.toString(),
          // The app still declares SDK 3.0 compatibility.
          // ignore: deprecated_member_use
          'isolate': developer.Service.getIsolateID(Isolate.current)
        })}');
    // VM attribution is optional on device targets. If the host cannot
    // attach, still deliver the workload counters and frame timings.
    await _start.future.timeout(const Duration(seconds: 25), onTimeout: () {});
    _attached = _start.isCompleted;
  }

  Future<void> report(String marker, Map<String, Object?> data, {String? out, bool compactMarker = false}) async {
    final json = jsonEncode(data);
    _receipt = json;
    if (out != null && out.isNotEmpty) await File(out).writeAsString('$json\n');
    // iOS can truncate console messages. The simulator reports a short marker
    // and returns the complete receipt through VM RPC and the test driver.
    final notice = compactMarker ? jsonEncode({'via': _attached ? 'vm' : 'driver'}) : json;
    debugPrintSynchronously('$marker $notice');
    if (_attached) {
      await _finish.future.timeout(const Duration(seconds: 45), onTimeout: () {});
    }
  }
}
