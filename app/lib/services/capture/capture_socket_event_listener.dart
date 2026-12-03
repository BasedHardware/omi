// Accept callbacks only from the current socket generation. An old listener
// must never change journal eligibility or deliver another session’s receipt.
part of 'capture_controller.dart';

class _CaptureSocketEventListener implements ITransctiptSegmentSocketServiceListener, ListenCustodyReceiptListener {
  const _CaptureSocketEventListener({required this.controller, required this.socket, required this.generation});

  final CaptureController controller;
  final TranscriptSegmentSocketService socket;
  final int generation;

  bool get _isCurrent => controller._isCurrentSocketListener(socket, generation);

  @override
  void onMessageEventReceived(MessageEvent event) {
    if (!_isCurrent) return;
    if (event is MessageServiceStatusEvent && (event.status == 'ready' || event.status == 'pendant_journal_policy')) {
      controller._journalAdvertisement(event.pendantJournal,
          negotiate: event.status == 'ready', currentSocket: () => _isCurrent);
    }
    controller.onMessageEventReceived(event);
  }

  @override
  void onSegmentReceived(List<TranscriptSegment> segments) {
    if (_isCurrent) controller.onSegmentReceived(segments);
  }

  @override
  void onError(Object err) {
    if (_isCurrent) controller.onError(err);
  }

  @override
  void onConnected() => controller._onSocketConnected(socket, generation);

  @override
  void onClosed([int? closeCode]) => controller._onSocketClosed(socket, generation, closeCode);

  @override
  void onCustodyReceipt(
    TranscriptSegmentSocketService socket,
    MessageEvent event, {
    required String owner,
    String? recordingSessionId,
  }) {
    if (_isCurrent) {
      controller.onCustodyReceipt(socket, event, owner: owner, recordingSessionId: recordingSessionId);
    }
  }
}
