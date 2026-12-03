part of 'capture_controller.dart';

// Reliability experiment one_capture_transport_v2.
//
// The server says per socket whether it recognises the audio live or only keeps it for batch: on
// `ready` always (absent is live), and on each `mobile_batch_admission` when it runs the experiment.
// Only a successful phone-file journal append owns a packet for upload. A refused packet
// continues through the ordinary safety WAL and the open socket.
//
// It acts only for an account that also has end_open_conversation: with no socket audio the
// baseline End, which finalizes the socket's recording row, closes nothing and the conversation
// would stay open until the silence rule.
//
// It acts only on a phone that uploads what it holds without being asked (Auto-Sync on, Omi's
// transcription). A phone that does not has no upload to rely on: the socket is its one transport
// already, and stays so. Read per packet, so the setting takes effect at once in both directions.

/// What the server last said about the current socket. Reset with every new or closed socket.
class _SocketMode {
  bool batchOnly = false;

  void reset() {
    batchOnly = false;
  }

  void learn(MessageServiceStatusEvent event) {
    if (event.status == 'ready') {
      batchOnly = event.serverBatchOnly == true;
    } else if (event.serverBatchOnly != null) {
      batchOnly = event.serverBatchOnly!;
    }
  }
}

extension _CaptureOneTransport on CaptureController {
  bool get _oneTransportAccount =>
      ReliabilityExperiments.enabled('one_capture_transport_v2') &&
      ReliabilityExperiments.enabled('end_open_conversation');

  // An unknown or live socket cannot give a file sole ownership of the packet.
  bool? get _journalBatchOnly =>
      _oneTransportAccount ? _socketMode.batchOnly && _preferences.uploadsHeldAudioUnasked : null;
}
