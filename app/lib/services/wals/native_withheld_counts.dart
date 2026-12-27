import 'package:flutter/foundation.dart';

/// Only closed categories and capped counts leave a scan. Neither the file
/// name nor any account or clock value is retained.
enum NativeWithheldReason {
  beforeSignIn,
  withinTenMinutes,
  clock,
  missingAuthTime,
  unknownOwner,
  otherOwner,
  corruptMarker,
  unverifiedDevice,
}

class NativeWithheldCounts {
  static const maxCount = 10000;
  static Map<String, int> _batch = const {};
  static Map<String, int> _overflow = const {};
  static Map<String, int> get snapshot => {..._batch, ..._overflow};

  static final _unlinked = ValueNotifier<int>(0);
  static ValueListenable<int> get unlinked => _unlinked;
  static int _batchTotal = 0, _overflowTotal = 0;
  int _total = 0;

  final _counts = <String, int>{};

  void add(String name, NativeWithheldReason reason, {bool publishing = false}) {
    if (!name.startsWith('audio_') || !name.endsWith('.bin')) return;
    final type = switch (name.split('_').elementAtOrNull(1)) {
      'omibatch' => 'omibatch',
      'omibatchphone' || 'omibatchphoneauto' => 'phone',
      'omibatchoverflow' => 'overflow',
      'omibatchlimitless' => 'limitless',
      _ => null,
    };
    if (type == null) return;
    // A slow token refresh or an in-flight move is not an ownership decision.
    if (!publishing && reason != NativeWithheldReason.otherOwner && reason != NativeWithheldReason.missingAuthTime) {
      _total++;
    }
    final key = '$type.${reason.name}';
    final count = _counts[key] ?? 0;
    if (count < maxCount) _counts[key] = count + 1;
  }

  /// Each intake publishes its last completed scan. A repeated wake must
  /// replace the same counts, and a cancelled scan must not replace them.
  void flush({bool overflowOnly = false}) {
    if (overflowOnly) {
      _overflow = Map.of(_counts);
      _overflowTotal = _total;
    } else {
      _batch = Map.of(_counts);
      _batchTotal = _total;
    }
    _total = 0;
    _counts.clear();
    _unlinked.value = _batchTotal + _overflowTotal;
  }
}
