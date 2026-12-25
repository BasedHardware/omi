// Records interrupted Android Sherpa decodes across process restarts.
// A shared lock protects the journal while foreground or headless audio enters native code.

import 'dart:convert';
import 'dart:io';

import 'package:omi/utils/wal_index_lock.dart';

enum SherpaQuarantineScope { chunk, model }

class SherpaDecodeQuarantined implements Exception {
  const SherpaDecodeQuarantined(this.scope);
  final SherpaQuarantineScope scope;
}

/// One journal per model on this installation, scoped to its revision and the app build.
/// Foreground and headless engines use the same file and hold an OS lock through the native call.
class SherpaDecodeGuard {
  const SherpaDecodeGuard(this.file, this.scope);
  final File file;
  final String scope;

  Future<void> checkModel() => _locked(() async {
        final state = await _recover();
        if (state.consecutive >= 3) throw const SherpaDecodeQuarantined(SherpaQuarantineScope.model);
      });

  Future<T> decode<T>(String chunk, T Function() nativeCall) => _locked(() async {
        final state = await _recover();
        if (state.consecutive >= 3) throw const SherpaDecodeQuarantined(SherpaQuarantineScope.model);
        if ((state.failures[chunk] ?? 0) >= 2) throw const SherpaDecodeQuarantined(SherpaQuarantineScope.chunk);

        await _write(state, pending: chunk);
        try {
          return nativeCall();
        } finally {
          // A Dart exception returns control here too. A process abort leaves the flushed attempt.
          await _write((consecutive: 0, failures: state.failures));
        }
      });

  Future<T> _locked<T>(Future<T> Function() operation) async {
    await file.parent.create(recursive: true);
    return withWalIndexLock(file.path, operation);
  }

  Future<_DecodeState> _recover() async {
    final initial = (consecutive: 0, failures: <String, int>{});
    final String content;
    try {
      content = await file.readAsString();
    } on PathNotFoundException {
      return initial;
    }
    final saved = jsonDecode(content) as Map<String, dynamic>;
    if (saved['scope'] != scope) return initial;
    final failures = Map<String, int>.from(saved['failures'] as Map);
    final consecutive = saved['consecutive'] as int;
    final pending = saved['pending'] as String?;
    if (pending == null) return (consecutive: consecutive, failures: failures);

    failures.update(pending, (count) => count + 1, ifAbsent: () => 1);
    final recovered = (consecutive: consecutive + 1, failures: failures);
    await _write(recovered);
    return recovered;
  }

  Future<void> _write(_DecodeState state, {String? pending}) async {
    final staging = File('${file.path}.tmp');
    await staging.writeAsString(
      jsonEncode({
        'scope': scope,
        'consecutive': state.consecutive,
        'failures': state.failures,
        'pending': pending,
      }),
      flush: true,
    );
    await staging.rename(file.path);
  }
}

typedef _DecodeState = ({int consecutive, Map<String, int> failures});
