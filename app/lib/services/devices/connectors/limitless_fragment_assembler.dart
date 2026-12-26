/// Limitless BLE fragment reassembly for `LimitlessDeviceConnection` (iOS twin:
/// `LimitlessFragmentAssembler` in `LimitlessFlashDrainEngine.swift`).
library;

import 'package:omi/utils/logger.dart';

/// Reassembles a Limitless BLE message from its fragments. A message is emitted only when every
/// fragment `0 ..< numFrags` is present, so a lost fragment never splices a hole into audio or a flash
/// page. A fragment outside its message is dropped, a fragment declaring a different count restarts its
/// message so a stale fragment never fills a gap, and messages more than [window] indices from the
/// newest packet are evicted, so packets lost for the rest of a connection never grow the buffer.
class LimitlessFragmentAssembler {
  static const int window = 64;

  final Map<int, _PendingMessage> _buffer = {};

  /// Messages waiting for a fragment.
  int get length => _buffer.length;

  /// The complete message once [payload] was its last missing fragment, else null.
  List<int>? add({required int index, required int seq, required int numFrags, required List<int> payload}) {
    if (numFrags <= 0 || seq < 0 || seq >= numFrags) {
      Logger.debug('Limitless: Dropped fragment outside its message: seq=$seq numFrags=$numFrags');
      return null;
    }
    if (_buffer.length > window) {
      _buffer.removeWhere((key, _) => (key - index).abs() > window);
    }
    // A fragment declaring a different count belongs to another message under the same index:
    // restart the message so a stale fragment can never fill a gap in the new one.
    var pending = _buffer[index];
    if (pending == null || pending.numFrags != numFrags) {
      pending = _PendingMessage(numFrags);
      _buffer[index] = pending;
    }
    final fragments = pending.fragments;
    fragments[seq] = payload;
    for (int i = 0; i < numFrags; i++) {
      if (!fragments.containsKey(i)) return null;
    }
    _buffer.remove(index);
    return [for (int i = 0; i < numFrags; i++) ...fragments[i]!];
  }

  void clear() => _buffer.clear();
}

class _PendingMessage {
  _PendingMessage(this.numFrags);

  final int numFrags;
  final Map<int, List<int>> fragments = {};
}
