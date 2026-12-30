// Encode a sparse multipart member without modifying its original WAL.
// Verify frame boundaries before replacing any payload by a reference.
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

const maxSharedReceiptBytes = 8 * 1024 * 1024;

({String digest, Uint8List bytes})? sparseCaptureWire(Uint8List original, int first, int count, List<dynamic> ranges) {
  if (original.length > maxSharedReceiptBytes || count <= 0 || count > 16384 || ranges.isEmpty || ranges.length > 32) {
    return null;
  }
  final borrowed = Uint8List(count);
  for (final range in ranges) {
    if (range case [final int start, final int end] when start >= first && end <= first + count && end > start) {
      borrowed.fillRange(start - first, end - first, 1);
    } else {
      return null;
    }
  }
  final reader = ByteData.sublistView(original);
  final output = BytesBuilder(copy: false);
  final zero = Uint8List(4);
  var offset = 0;
  for (var i = 0; i < count; i++) {
    if (offset + 4 > original.length) return null;
    final size = reader.getUint32(offset, Endian.little);
    final end = offset + 4 + size;
    if (size == 0 || size > 65536 || end > original.length) return null;
    output.add(borrowed[i] == 1 ? zero : Uint8List.sublistView(original, offset, end));
    offset = end;
  }
  if (offset != original.length || output.length >= original.length) return null;
  return (digest: sha256.convert(original).toString(), bytes: output.takeBytes());
}
