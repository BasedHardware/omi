/// Whether [fileName] is a framed WAL container the offline sync pipeline
/// understands (length-prefixed opus/PCM frames in a `.bin`).
///
/// Issue #5363: the live path already sends opus; uploading a decoded `.wav`
/// costs ~16× bandwidth. PCM-framed bins are valid for some devices — WAV is not.
bool isFramedWalSyncFileName(String fileName) {
  final base = fileName.split('/').last.toLowerCase();
  if (base.endsWith('.wav')) return false;
  return base.startsWith('audio_') && base.endsWith('.bin');
}

/// Safe across the batch response's string-only error boundary. Never include
/// local paths in this error or infer a codec from a failed name check.
class InvalidWalContainer extends ArgumentError {
  static const code = 'sync_invalid_file';

  InvalidWalContainer() : super(code);

  @override
  String toString() => code;
}

/// Rejects decoded WAV (and any other non-WAL name) before `custody upload`.
void assertWalSyncFilesAreFramedBins(Iterable<String> fileNames) {
  for (final name in fileNames) {
    if (!isFramedWalSyncFileName(name)) {
      throw InvalidWalContainer();
    }
  }
}
