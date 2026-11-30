// Translate witnessed live frame ordinals into physical ring positions.
// The sealed WAL retains only geometry established within one connection.
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:omi/services/devices/ring_protocol.dart';

String ringDeviceKey(String device) => sha256.convert(utf8.encode(device)).toString();

/// Complete frame counts for successive ring records. A live WAL may start or
/// end inside a record. The sealed WAL's frame count bounds that slice.
class WalRingPosition {
  final int ring, seq, offset;
  final List<int> counts;
  WalRingPosition(this.ring, this.seq, this.offset, List<int> counts) : counts = List.unmodifiable(counts);

  Map<String, dynamic> toJson() => {'ring': ring.toString(), 'seq': seq, 'offset': offset, 'counts': counts};

  static WalRingPosition? parse(dynamic value) {
    if (value is! Map || value['ring'] is! String || value['seq'] is! int || value['offset'] is! int) return null;
    final ring = int.tryParse(value['ring']);
    final counts = value['counts'];
    if (ring == null || ring == 0 || counts is! List || counts.isEmpty || counts.any((v) => v is! int || v < 0)) {
      return null;
    }
    return WalRingPosition(ring, value['seq'], value['offset'], counts.cast<int>());
  }
}

typedef _Window = ({int seq, int endSeq, int first, int end});

/// Lives inside one BLE ordinal tracker. Only a continuous run of complete
/// frames observed on both clocks can translate a later firmware mark.
class RingSourceMarks {
  String? _root;
  int? _epoch;
  String? _recordingSession;
  String? _owner;
  int _first = 0, _last = -1, _delta = 0;
  final _windows = <_Window>[];
  Map<String, dynamic>? _pending;
  final _lengths = <int, int>{};

  Map<String, dynamic>? frame(String device, int ring, int ordinal, String root, int epoch, int source, int bytes,
      {String? recordingSession, String? owner}) {
    if (root != _root ||
        epoch != _epoch ||
        recordingSession != _recordingSession ||
        owner != _owner ||
        ordinal != _last + 1 ||
        source - ordinal != _delta) {
      _root = root;
      _recordingSession = recordingSession;
      _owner = owner;
      _epoch = epoch;
      _delta = source - ordinal;
      _first = ordinal;
      _windows.clear();
      _lengths.clear();
      _pending = null;
    }
    _last = ordinal;
    _lengths[ordinal] = bytes;
    if (_lengths.length > 4096) _lengths.remove(_lengths.keys.first);
    final w = _pending;
    _pending = null;
    return w == null ? null : {'device': ringDeviceKey(device), 'ring': ring.toString(), ...w};
  }

  void bracket(int seq, int endSeq, int startOrdinal, int endOrdinal) {
    if (_root == null || startOrdinal < _first || endOrdinal > _last + 1 || endOrdinal <= startOrdinal) return;
    if (endOrdinal - startOrdinal > _lengths.length || endSeq <= seq || endSeq - seq > 256) return;
    final sizes = <int>[];
    for (var i = startOrdinal; i < endOrdinal; i++) {
      final size = _lengths[i];
      if (size == null || size <= 0 || size > 255) return;
      sizes.add(size);
    }
    // The firmware may flush a partly-filled record. Greedy packing from
    // either end gives the extreme possible cuts. Only identical cuts prove
    // every record in a multi-record mark interval.
    List<int> pack(Iterable<int> sizes) {
      final counts = <int>[];
      var used = 0;
      for (final size in sizes) {
        if (used == 0 || used + 1 + size > RingProtocol.audioPayloadBytes - 1) {
          used = 0;
          counts.add(0);
        }
        used += 1 + size;
        counts[counts.length - 1]++;
      }
      return counts;
    }

    final counts = pack(sizes);
    if (counts.length != endSeq - seq) return;
    final reverse = pack(sizes.reversed);
    if (!counts.indexed.every((e) => e.$2 == reverse[counts.length - 1 - e.$1])) return;
    var first = startOrdinal + _delta;
    for (var i = 0; i < counts.length; i++) {
      if (_windows.length == 256) _windows.removeAt(0);
      _windows.add((seq: seq + i, endSeq: seq + i + 1, first: first, end: first + counts[i]));
      first += counts[i];
    }
    _pending = {'seq': seq, 'first': startOrdinal + _delta, 'counts': counts};
  }

  /// A drain normally has no recording stamp. Attach one only when every
  /// non-empty record has a complete live witness from this recording.
  String? recordingForDrain(int seq, List<int> counts, String owner) {
    if (owner.isEmpty ||
        owner == 'legacy' ||
        owner != _owner ||
        _recordingSession == null ||
        counts.isEmpty ||
        !counts.any((n) => n > 0)) {
      return null;
    }
    final sizes = {for (final w in _windows) w.seq: w.end - w.first};
    for (final entry in counts.indexed) {
      if (entry.$2 > 0 && sizes[seq + entry.$1] != entry.$2) return null;
      if (entry.$2 == 0 && sizes.containsKey(seq + entry.$1)) return null;
    }
    return _recordingSession;
  }

  WalRingPosition? forWal(String? root, int? epoch, int? first, int frames, int ring) {
    if (root == null || root != _root || epoch != _epoch || first == null || frames <= 0) return null;
    final counts = <int>[];
    int? seq;
    var offset = 0;
    var cursor = first;
    for (final w in _windows) {
      if (w.end <= cursor) continue;
      if (w.first > cursor || w.endSeq != w.seq + 1) return null;
      if (seq == null) {
        seq = w.seq;
        offset = cursor - w.first;
      } else if (w.seq != seq + counts.length || w.first != cursor) {
        return null;
      }
      counts.add(w.end - w.first);
      cursor = w.end;
      if (cursor >= first + frames) return WalRingPosition(ring, seq, offset, counts);
    }
    return null;
  }
}
