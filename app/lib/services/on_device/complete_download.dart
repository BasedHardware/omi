import 'dart:io';

/// Saves [bytes] as [target] only once every byte has arrived. Readers of a speech model ask only
/// whether its file exists, so a cancelled or broken download must leave nothing under that name,
/// and must leave an earlier complete file alone.
Future<void> saveCompleteDownload(Stream<List<int>> bytes, File target, {void Function(int length)? onChunk}) async {
  final partial = File('${target.path}.part');
  final sink = partial.openWrite();
  try {
    try {
      await for (final chunk in bytes) {
        sink.add(chunk);
        onChunk?.call(chunk.length);
      }
    } finally {
      await sink.close();
    }
    await partial.rename(target.path);
  } catch (_) {
    if (await partial.exists()) await partial.delete();
    rethrow;
  }
}
