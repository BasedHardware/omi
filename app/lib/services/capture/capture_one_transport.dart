part of 'capture_controller.dart';

// Reliability experiment one_capture_transport.
//
// The server says per socket whether it recognises the audio live or only keeps it for batch: on
// `ready` always (absent is live), and on each `mobile_batch_admission` when it runs the experiment.
// On a batch-only socket pendant audio that is safe in a phone file or in the safety copy is not
// sent: the upload is its one transport. Off: the mode is recorded and never acted on.

/// What the server last said about the current socket. Reset with every new or closed socket.
class _SocketMode {
  bool batchOnly = false;
  bool known = false;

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
    }
  }
}

extension _CaptureOneTransport on CaptureController {
  bool get _oneCaptureTransport => ReliabilityExperiments.enabled('one_capture_transport');

  /// Pendant audio stays off the current socket (experiment on, and the server keeps it only for batch).
  bool get _withholdsSocketAudio => _oneCaptureTransport && _socketMode.batchOnly;

  /// Until `ready` says how this socket is transcribed, its frames are held as a socket that asked for
  /// the preview is held, so none reaches a batch-only socket first.
  bool get _awaitsSocketMode => _oneCaptureTransport && !_socketMode.known;

  /// The sender for frames the preview router held or routes: a frame the safety copy holds does not
  /// reach a socket the experiment keeps audio off. Custody first: a frame the safety copy refused
  /// always goes out.
  void _sendRoutedPendant(HeldPendantFrame frame) {
    if (frame.walAccepted && _withholdsSocketAudio) return;
    _sendPendantToSocket(frame);
  }
}
