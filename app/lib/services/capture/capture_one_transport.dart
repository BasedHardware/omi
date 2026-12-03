part of 'capture_controller.dart';

// Reliability experiment one_capture_transport.
//
// The server says per socket whether it recognises the audio live or only keeps it for batch: on
// `ready` always (absent is live), and on each `mobile_batch_admission` when it runs the experiment.
// On a batch-only socket pendant audio that is safe in a phone file or in the safety copy is not
// sent: the upload is its one transport. Off: the mode is recorded and never acted on.
//
// It acts only for an account that also has end_open_conversation: with no socket audio the
// baseline End, which finalizes the socket's recording row, closes nothing and the conversation
// would stay open until the silence rule.

/// What the server last said about the current socket. Reset with every new or closed socket.
class _SocketMode {
  bool batchOnly = false;
  bool known = false;

  /// The conversation window (its revision and its recording) whose pendant audio was last kept off a
  /// socket. Not reset with the socket: a window spans reconnects.
  (int, String?)? withheldIn;

  void reset() {
    batchOnly = false;
    known = false;
  }

  void learn(MessageServiceStatusEvent event) {
    if (event.status == 'ready') {
      batchOnly = event.serverBatchOnly == true;
      known = true;
    } else if (event.serverBatchOnly != null) {
      batchOnly = event.serverBatchOnly!;
      known = true;
    }
  }
}

extension _CaptureOneTransport on CaptureController {
  bool get _oneCaptureTransport =>
      ReliabilityExperiments.enabled('one_capture_transport') &&
      ReliabilityExperiments.enabled('end_open_conversation');

  /// A withheld packet reaches the server only when the phone uploads its files by itself. With
  /// Auto-Sync off, or audio kept for the user's own transcription service, nothing uploads, so the
  /// connection stays the transport.
  bool get _uploadsByItself => _preferences.autoSyncOfflineRecordings && !_preferences.useCustomStt;

  /// Pendant audio stays off the current socket (experiment on, the server keeps it only for batch,
  /// and the upload that carries it instead is running).
  bool get _withholdsSocketAudio => _oneCaptureTransport && _socketMode.batchOnly && _uploadsByItself;

  // Null keeps legacy visibility routing. An unknown connection must wait for its own grant and mode.
  bool? get _journalBatchOnly => _oneCaptureTransport ? (_socketMode.known && _socketMode.batchOnly) : null;

  /// Until `ready` says how this socket is transcribed, its frames are held as a socket that asked for
  /// the preview is held, so none reaches a batch-only socket first.
  bool get _awaitsSocketMode => _oneCaptureTransport && !_socketMode.known;

  /// The server's answer for this socket. Frames held for that answer on a socket that turns out
  /// batch-only are never sent (a refusal withholds them, a grant keeps them as copies), so their
  /// window is noted here as well as per frame.
  void _learnSocketMode(MessageServiceStatusEvent event) {
    _socketMode.learn(event);
    if (_withholdsSocketAudio && _localPreview.holdsFrames) _noteWithheld();
  }

  void _noteWithheld() => _socketMode.withheldIn = (_conversationWindowRevision, activeRecordingId);

  /// Whether a pendant frame stays off the current socket, noting its conversation window when it
  /// does. Custody first: a frame the safety copy refused never stays off.
  bool _keepsOffSocket(bool walAccepted) {
    if (!walAccepted || !_withholdsSocketAudio) return false;
    _noteWithheld();
    return true;
  }

  /// Pendant audio of the current conversation window was kept off a socket, so the server's
  /// recording row does not hold all of it. Decided per window, not by the socket's mode at the
  /// close: a renewal can change the mode mid-window, and audio that was sent (the phone
  /// microphone's always is) keeps today's tagging.
  bool get _windowWithheldAudio => _socketMode.withheldIn == (_conversationWindowRevision, activeRecordingId);

  /// The sender for frames the preview router held or routes: a frame the safety copy holds does not
  /// reach a socket the experiment keeps audio off.
  void _sendRoutedPendant(HeldPendantFrame frame) {
    if (_keepsOffSocket(frame.walAccepted)) return;
    _sendPendantToSocket(frame);
  }
}
