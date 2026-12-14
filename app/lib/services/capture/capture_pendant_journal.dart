// Bind a registered journal epoch to the current BLE producer.
// Unsupported or uncommitted packets remain on the existing capture path.
part of 'capture_controller.dart';

extension _PendantJournalCapture on CaptureController {
  void _journalAdvertisement(Object? capability, {required bool negotiate, required bool Function() currentSocket}) {
    final device = _recordingDevice;
    final lane = PendantJournal.instance;
    if (device == null || (capability == null && !negotiate)) {
      lane.disconnect(this);
      return;
    }
    final owner = _preferences.uid;
    final policy = _preferences.capturePolicy.revision;
    final deviceRevision = _deviceIdentityRevision;
    bool eligible() {
      if (_captureControllerDisposed ||
          _recordingDevice?.id != device.id ||
          _deviceIdentityRevision != deviceRevision ||
          _preferences.uid != owner ||
          !_admitsCapture(policy) ||
          _omiCallActive ||
          device.type != DeviceType.omi ||
          _preferences.batchModeEnabled ||
          _shouldEnableNativeBackgroundStreaming ||
          _preferences.customSttConfig.isEnabled ||
          _socket?.customSttMode == true ||
          OnDeviceTranscriptionController.instance.shouldKeepAudioLocal ||
          deviceOnboardingProvider?.isOnboardingActive == true) return false;
      final user = globalNavigatorKey.currentContext?.read<UserProvider>();
      return user != null && user.privateCloudSyncKnown && user.privateCloudSyncEnabled;
    }

    Future<void> activate() async {
      final key = ringDeviceKey(device.id);
      final offer = capability ?? await lane.register(owner, key, () => currentSocket() && eligible());
      if (!currentSocket()) return;
      await lane.advertise(this, offer,
          owner: owner,
          device: key,
          firmware: device.firmwareRevision,
          eligible: eligible,
          stream: () =>
              WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed ||
              _socket?.state == SocketServiceState.connected);
    }

    unawaited(activate());
  }

  bool _journalPacket(int counter, int fragment, List<int> payload) {
    final barrier = _pendingEnd;
    final exact = barrier != null &&
        barrier.barrier == EndBarrier.pendantMarker &&
        barrier.targetPacket != null &&
        barrier.closedBy(counter);
    final accepted = PendantJournal.instance.append(this, counter, fragment, payload, end: exact);
    if (accepted && exact) barrier.complete(EndLane.pending);
    return accepted;
  }
}
