// SCA-6567: the zero-progress capture-stall conditions (DESIGN 2026-12-03, approved 17:48Z).
//
// Pure state machine: it never reads anything itself. The sync inventory refresh hands it a
// [CaptureStallSnapshot] built from WALs already in memory, and the monitor decides what to show.
// No timer, no BLE read, no request: a stall is only ever judged at an existing event.

import 'package:flutter/foundation.dart';

/// What one inventory refresh knows about the two queues. Built from in-memory WALs only.
@immutable
class CaptureStallSnapshot {
  const CaptureStallSnapshot({
    required this.phonePendingSeconds,
    required this.phoneWalStates,
    required this.hasNetwork,
    required this.connectedDeviceId,
    required this.devicePendingSeconds,
    required this.deviceOffsets,
  });

  /// Kept audio waiting to upload from the phone (`_isUploadStallCandidate` WALs).
  final int phonePendingSeconds;

  /// Per phone WAL id, its `status:retryCount`. A change, or a WAL leaving the set, is progress.
  final Map<String, String> phoneWalStates;

  /// Whether the phone reports a network path. Without one, waiting is expected, not a stall.
  final bool hasNetwork;

  /// The capture device attached right now, or null when none is connected.
  final String? connectedDeviceId;

  /// Audio still on the connected device (`missingWalsOnDevice`: sdcard and flashPage).
  final int devicePendingSeconds;

  /// Per on-device WAL id, its `storageOffset`. Any offset advancing is drain progress.
  final Map<String, int> deviceOffsets;
}

/// The persisted part of the detector: when each queue last moved, and when each condition first
/// fired in its current episode. Survives process death, so iOS killing the app does not restart
/// the 6 h window; fenced by identity epoch in the ledger.
@immutable
class CaptureStallClocks {
  const CaptureStallClocks({
    required this.phoneProgressAt,
    required this.deviceProgressAt,
    this.deviceId,
    this.phoneFiredAt,
    this.deviceFiredAt,
  });

  final DateTime phoneProgressAt;
  final DateTime deviceProgressAt;
  final String? deviceId;
  final DateTime? phoneFiredAt;
  final DateTime? deviceFiredAt;

  Map<String, Object?> toJson() => {
        'phone_progress_at': phoneProgressAt.millisecondsSinceEpoch,
        'device_progress_at': deviceProgressAt.millisecondsSinceEpoch,
        'device_id': deviceId,
        'phone_fired_at': phoneFiredAt?.millisecondsSinceEpoch,
        'device_fired_at': deviceFiredAt?.millisecondsSinceEpoch,
      };

  static CaptureStallClocks? fromJson(Map<dynamic, dynamic> json) {
    final phone = json['phone_progress_at'];
    final device = json['device_progress_at'];
    if (phone is! int || device is! int) return null;
    DateTime? at(Object? value) => value is int ? DateTime.fromMillisecondsSinceEpoch(value) : null;
    final deviceId = json['device_id'];
    return CaptureStallClocks(
      phoneProgressAt: DateTime.fromMillisecondsSinceEpoch(phone),
      deviceProgressAt: DateTime.fromMillisecondsSinceEpoch(device),
      deviceId: deviceId is String ? deviceId : null,
      phoneFiredAt: at(json['phone_fired_at']),
      deviceFiredAt: at(json['device_fired_at']),
    );
  }

  @override
  bool operator ==(Object other) =>
      other is CaptureStallClocks &&
      other.phoneProgressAt == phoneProgressAt &&
      other.deviceProgressAt == deviceProgressAt &&
      other.deviceId == deviceId &&
      other.phoneFiredAt == phoneFiredAt &&
      other.deviceFiredAt == deviceFiredAt;

  @override
  int get hashCode => Object.hash(phoneProgressAt, deviceProgressAt, deviceId, phoneFiredAt, deviceFiredAt);
}

/// One evaluation's verdict. A fired condition carries how much audio waits and for how long
/// nothing moved; [phoneClearedFiredAt]/[deviceClearedFiredAt] name the start of an episode that
/// ended on this evaluation, so the day record can say whether it cleared within 24 h.
@immutable
class CaptureStallVerdict {
  const CaptureStallVerdict({
    required this.phoneFired,
    required this.deviceFired,
    required this.phonePending,
    required this.devicePending,
    required this.phoneStalledFor,
    required this.deviceStalledFor,
    this.phoneClearedFiredAt,
    this.deviceClearedFiredAt,
  });

  final bool phoneFired;
  final bool deviceFired;
  final Duration phonePending;
  final Duration devicePending;
  final Duration phoneStalledFor;
  final Duration deviceStalledFor;
  final DateTime? phoneClearedFiredAt;
  final DateTime? deviceClearedFiredAt;
}

class CaptureStallDetector {
  /// Condition A floor: kept audio waiting on the phone.
  static const Duration phonePendingFloor = Duration(minutes: 10);

  /// Condition B floor: audio still on the connected capture device.
  static const Duration devicePendingFloor = Duration(minutes: 30);

  /// Zero-progress window for both conditions. A provisional, conservative floor above the shipped
  /// 2 h upload-silence row; NOT derived from the SCA-4753 baseline (which has no install-level
  /// series yet). A later SCA-4753 baseline supersedes it without a new flag or event.
  static const Duration stallWindow = Duration(hours: 6);

  CaptureStallClocks? _clocks;

  // In memory only: the previous snapshot's per-WAL state. After a restart the first snapshot
  // re-seeds these without claiming progress; the persisted clocks carry the window across. Every
  // WAL change already triggers a coalesced refresh, so nothing moves unseen between snapshots
  // while the process is alive.
  Map<String, String>? _previousPhone;
  int? _previousDevicePending;
  Map<String, int>? _previousOffsets;

  CaptureStallClocks? get clocks => _clocks;

  /// Restores persisted clocks. Ignored once the detector has its own (a live process wins).
  void restore(CaptureStallClocks? clocks) {
    _clocks ??= clocks;
  }

  /// A successful upload is progress for condition A, whatever the snapshot says.
  void markPhoneProgress(DateTime now) {
    final clocks = _clocks;
    if (clocks == null) return;
    _clocks = CaptureStallClocks(
      phoneProgressAt: now,
      deviceProgressAt: clocks.deviceProgressAt,
      deviceId: clocks.deviceId,
      phoneFiredAt: clocks.phoneFiredAt,
      deviceFiredAt: clocks.deviceFiredAt,
    );
  }

  void reset() {
    _clocks = null;
    _previousPhone = null;
    _previousDevicePending = null;
    _previousOffsets = null;
  }

  CaptureStallVerdict evaluate(CaptureStallSnapshot snapshot, DateTime now) {
    final prior = _clocks ??
        CaptureStallClocks(phoneProgressAt: now, deviceProgressAt: now, deviceId: snapshot.connectedDeviceId);

    // ---- Condition A: phone queue not uploading.
    var phoneProgressAt = prior.phoneProgressAt;
    final phoneBelowFloor = snapshot.phonePendingSeconds < phonePendingFloor.inSeconds;
    // Nothing worth waiting for, or no network to upload over: the window starts again. Waiting
    // offline is expected, so a stall must accrue its 6 h while the phone could upload.
    if (phoneBelowFloor || !snapshot.hasNetwork || _phoneMoved(snapshot.phoneWalStates)) {
      phoneProgressAt = now;
    }
    if (phoneProgressAt.isAfter(now)) phoneProgressAt = now; // a clock set ahead never fires early
    _previousPhone = Map.of(snapshot.phoneWalStates);
    final phoneStalledFor = now.difference(phoneProgressAt);
    final phoneFired = !phoneBelowFloor && snapshot.hasNetwork && phoneStalledFor >= stallWindow;

    // ---- Condition B: audio stuck on a connected capture device.
    var deviceProgressAt = prior.deviceProgressAt;
    final deviceId = snapshot.connectedDeviceId;
    final deviceBelowFloor = snapshot.devicePendingSeconds < devicePendingFloor.inSeconds;
    if (deviceId == null || deviceId != prior.deviceId) {
      // Disconnected (audio is safe on the device, and leaving it at home is not a stall) or a
      // different device: the drain window starts again from its first connected observation.
      deviceProgressAt = now;
      _previousDevicePending = null;
      _previousOffsets = null;
    } else if (deviceBelowFloor || _deviceMoved(snapshot)) {
      deviceProgressAt = now;
    }
    if (deviceProgressAt.isAfter(now)) deviceProgressAt = now;
    if (deviceId != null) {
      _previousDevicePending = snapshot.devicePendingSeconds;
      _previousOffsets = Map.of(snapshot.deviceOffsets);
    }
    final deviceStalledFor = now.difference(deviceProgressAt);
    final deviceFired = deviceId != null && !deviceBelowFloor && deviceStalledFor >= stallWindow;

    // ---- Episodes: the first fire starts one; the first evaluation without the condition ends it.
    final phoneFiredAt = phoneFired ? (prior.phoneFiredAt ?? now) : null;
    final deviceFiredAt = deviceFired ? (prior.deviceFiredAt ?? now) : null;
    _clocks = CaptureStallClocks(
      phoneProgressAt: phoneProgressAt,
      deviceProgressAt: deviceProgressAt,
      deviceId: deviceId,
      phoneFiredAt: phoneFiredAt,
      deviceFiredAt: deviceFiredAt,
    );
    return CaptureStallVerdict(
      phoneFired: phoneFired,
      deviceFired: deviceFired,
      phonePending: Duration(seconds: snapshot.phonePendingSeconds),
      devicePending: Duration(seconds: snapshot.devicePendingSeconds),
      phoneStalledFor: phoneStalledFor,
      deviceStalledFor: deviceStalledFor,
      phoneClearedFiredAt: phoneFired ? null : prior.phoneFiredAt,
      deviceClearedFiredAt: deviceFired ? null : prior.deviceFiredAt,
    );
  }

  /// A WAL present last time whose status or retry count changed, or that left the queue
  /// (uploaded, retired, deleted), is movement. A WAL that only appeared is new audio, not progress.
  bool _phoneMoved(Map<String, String> current) {
    final previous = _previousPhone;
    if (previous == null) return false;
    for (final entry in previous.entries) {
      final now = current[entry.key];
      if (now == null || now != entry.value) return true;
    }
    return false;
  }

  /// Fewer seconds on the device, a WAL leaving it, or any storage offset advancing is drain
  /// progress. New audio recorded onto the device is not.
  bool _deviceMoved(CaptureStallSnapshot snapshot) {
    final previousPending = _previousDevicePending;
    if (previousPending != null && snapshot.devicePendingSeconds < previousPending) return true;
    final previous = _previousOffsets;
    if (previous == null) return false;
    for (final entry in previous.entries) {
      final offset = snapshot.deviceOffsets[entry.key];
      if (offset == null || offset > entry.value) return true;
    }
    return false;
  }
}
