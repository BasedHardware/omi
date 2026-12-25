class PlaybackState {
  final bool isProcessing;
  final bool canPlayOrShare;
  final Duration currentPosition;
  final double playbackProgress;

  const PlaybackState({
    required this.isProcessing,
    required this.canPlayOrShare,
    required this.currentPosition,
    required this.playbackProgress,
  });
}
