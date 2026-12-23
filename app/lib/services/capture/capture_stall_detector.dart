// SCA-6567: the zero-progress capture-stall conditions (DESIGN 2026-12-03, approved 17:48Z).
//
// Pure state machine: it never reads anything itself. The sync inventory refresh hands it a
// [CaptureStallSnapshot] built from WALs already in memory; the monitor records the day and sends
// the episode's entry and clear (capture_stall_episode.dart). Nothing is shown (SCA-6567 ruling
// 15, 2026-12-04).
// No timer, no BLE read, no request: a stall is only ever judged at an existing event.

import 'dart:collection';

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
    this.deviceDownloadFractions = const {},
  }) : _ownedMaps = false;

  const CaptureStallSnapshot._owned({
    required this.phonePendingSeconds,
    required this.phoneWalStates,
    required this.hasNetwork,
    required this.connectedDeviceId,
    required this.devicePendingSeconds,
    required this.deviceOffsets,
    required this.deviceDownloadFractions,
  }) : _ownedMaps = true;

  static const _missStateTokens = <String>[
    'miss:0',
    'miss:1',
    'miss:2',
    'miss:3',
    'miss:4',
    'miss:5',
    'miss:6',
    'miss:7',
    'miss:8',
    'miss:9',
    'miss:10',
  ];

  /// Interned `status:retryCount` state token avoiding per-WAL string allocation for `miss:<n>`.
  static String walStateToken(String statusName, int retryCount) {
    if (statusName == 'miss' && retryCount >= 0 && retryCount < _missStateTokens.length) {
      return _missStateTokens[retryCount];
    }
    return '$statusName:$retryCount';
  }

  final bool _ownedMaps;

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

  /// Per on-device storage slot (`storage:fileNum`, stable across re-listings: the ring's virtual
  /// WAL gets a new id every probe), its `storageOffset`. Any offset advancing is drain progress.
  final Map<String, int> deviceOffsets;

  /// Per on-device storage slot, the running download's fraction. A multi-file or legacy SD
  /// download keeps its listed seconds and offset until the whole file lands, so a rising
  /// fraction is the only sign it is moving.
  final Map<String, double> deviceDownloadFractions;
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
    this.phoneEpisodeEntrySent = false,
    this.deviceEpisodeEntrySent = false,
    this.observedAt,
    this.phoneUploadedAt,
  });

  final DateTime phoneProgressAt;
  final DateTime deviceProgressAt;
  final String? deviceId;

  /// The start of each condition's current episode. An episode outlives a lapse of its condition
  /// (offline, a disconnect, falling below the floor) and ends only on real progress or once its
  /// 24 h outcome is settled.
  final DateTime? phoneFiredAt;
  final DateTime? deviceFiredAt;

  /// Whether the current episode's entry was sent (`Capture Stall Episode`). A clear is sent only
  /// for an episode whose entry was, so one opened while the flag was unresolved, or past the day's
  /// cap, never ends in a clear row without an entry row (capture_stall_episode.dart).
  final bool phoneEpisodeEntrySent;
  final bool deviceEpisodeEntrySent;

  /// The last successful phone upload: the only thing that clears a condition A episode.
  final DateTime? phoneUploadedAt;

  /// The last evaluation. A restart whose gap since then exceeds
  /// [CaptureStallDetector.maxUnobservedGap] restarts both windows: what happened while the app
  /// was not running (offline, device away) is unknown, so it never counts toward a stall.
  final DateTime? observedAt;

  Map<String, Object?> toJson() => {
        'phone_progress_at': phoneProgressAt.millisecondsSinceEpoch,
        'device_progress_at': deviceProgressAt.millisecondsSinceEpoch,
        'device_id': deviceId,
        'phone_fired_at': phoneFiredAt?.millisecondsSinceEpoch,
        'device_fired_at': deviceFiredAt?.millisecondsSinceEpoch,
        'phone_episode_entry_sent': phoneEpisodeEntrySent,
        'device_episode_entry_sent': deviceEpisodeEntrySent,
        'observed_at': observedAt?.millisecondsSinceEpoch,
        'phone_uploaded_at': phoneUploadedAt?.millisecondsSinceEpoch,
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
      // Absent in a row written before the mark existed: nothing had been sent for it either.
      phoneEpisodeEntrySent: json['phone_episode_entry_sent'] == true,
      deviceEpisodeEntrySent: json['device_episode_entry_sent'] == true,
      observedAt: at(json['observed_at']),
      phoneUploadedAt: at(json['phone_uploaded_at']),
    );
  }

  @override
  bool operator ==(Object other) =>
      other is CaptureStallClocks &&
      other.phoneProgressAt == phoneProgressAt &&
      other.deviceProgressAt == deviceProgressAt &&
      other.deviceId == deviceId &&
      other.phoneFiredAt == phoneFiredAt &&
      other.deviceFiredAt == deviceFiredAt &&
      other.phoneEpisodeEntrySent == phoneEpisodeEntrySent &&
      other.deviceEpisodeEntrySent == deviceEpisodeEntrySent &&
      other.observedAt == observedAt &&
      other.phoneUploadedAt == phoneUploadedAt;

  @override
  int get hashCode => Object.hash(phoneProgressAt, deviceProgressAt, deviceId, phoneFiredAt, deviceFiredAt,
      phoneEpisodeEntrySent, deviceEpisodeEntrySent, observedAt, phoneUploadedAt);

  CaptureStallClocks copyWith({
    DateTime? phoneProgressAt,
    DateTime? phoneUploadedAt,
    bool? phoneEpisodeEntrySent,
    bool? deviceEpisodeEntrySent,
  }) =>
      CaptureStallClocks(
        phoneProgressAt: phoneProgressAt ?? this.phoneProgressAt,
        deviceProgressAt: deviceProgressAt,
        deviceId: deviceId,
        phoneFiredAt: phoneFiredAt,
        deviceFiredAt: deviceFiredAt,
        phoneEpisodeEntrySent: phoneEpisodeEntrySent ?? this.phoneEpisodeEntrySent,
        deviceEpisodeEntrySent: deviceEpisodeEntrySent ?? this.deviceEpisodeEntrySent,
        observedAt: observedAt,
        phoneUploadedAt: phoneUploadedAt ?? this.phoneUploadedAt,
      );
}

/// One evaluation's verdict. A fired condition carries how much audio waits and for how long
/// nothing moved; [phoneClearedFiredAt]/[deviceClearedFiredAt] name the start of an episode that
/// real progress ended on this evaluation (an upload, or the device draining), so the day record
/// can say whether it cleared within 24 h. A lapse (offline, a disconnect, retries running out)
/// never clears an episode.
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

  /// The longest gap between restored clocks' last evaluation and this process's first one that
  /// still counts as observed. Longer, and both windows start again.
  static const Duration maxUnobservedGap = Duration(minutes: 30);

  /// How long an episode waits for real progress before its 24 h outcome is settled as not cleared.
  static const Duration clearanceWindow = Duration(hours: 24);

  CaptureStallClocks? _clocks;

  // In memory only: the previous snapshot's per-WAL state. After a restart the first snapshot
  // re-seeds these without claiming progress; the persisted clocks carry the window across. Every
  // WAL change already triggers a coalesced refresh, so nothing moves unseen between snapshots
  // while the process is alive.
  Map<String, String>? _previousPhone;
  int? _previousDevicePending;
  Map<String, int>? _previousOffsets;
  Map<String, double>? _previousFractions;
  bool? _previousHadNetwork;
  bool? _previousPhoneBelowFloor;
  bool? _previousDeviceBelowFloor;

  CaptureStallClocks? get clocks => _clocks;

  /// Restores persisted clocks. Ignored once the detector has its own (a live process wins).
  void restore(CaptureStallClocks? clocks) {
    _clocks ??= clocks;
  }

  /// A successful upload is progress for condition A, whatever the snapshot says, and the only
  /// thing that clears an A episode.
  void markPhoneProgress(DateTime now) {
    final clocks = _clocks;
    if (clocks == null) return;
    _clocks = clocks.copyWith(phoneProgressAt: now, phoneUploadedAt: now);
  }

  /// The phone gained or lost its network path. Either way the phone window starts again: offline
  /// waiting is expected, and the time before a reconnect may have been offline unseen.
  void markNetworkChange(DateTime now) {
    final clocks = _clocks;
    if (clocks == null) return;
    _previousHadNetwork = null;
    _clocks = clocks.copyWith(phoneProgressAt: now);
  }

  /// The entry of the current episode was sent, for each condition given true. Nothing else moves.
  /// The monitor calls it once the entry went out, so a clear is sent for none but an episode whose
  /// entry did (capture_stall_episode.dart).
  void markEpisodeEntrySent({bool phone = false, bool device = false}) {
    final clocks = _clocks;
    if (clocks == null) return;
    _clocks = clocks.copyWith(
      phoneEpisodeEntrySent: phone || clocks.phoneEpisodeEntrySent,
      deviceEpisodeEntrySent: device || clocks.deviceEpisodeEntrySent,
    );
  }

  void reset() {
    _clocks = null;
    _previousPhone = null;
    _previousDevicePending = null;
    _previousOffsets = null;
    _previousFractions = null;
    _previousHadNetwork = null;
    _previousPhoneBelowFloor = null;
    _previousDeviceBelowFloor = null;
  }

  CaptureStallVerdict evaluate(CaptureStallSnapshot snapshot, DateTime now) {
    var prior = _clocks ??
        CaptureStallClocks(phoneProgressAt: now, deviceProgressAt: now, deviceId: snapshot.connectedDeviceId);
    final lastObserved = prior.observedAt;
    final unobserved = lastObserved != null && now.difference(lastObserved) > maxUnobservedGap;
    if (_previousPhone == null && unobserved) {
      // First evaluation since restored clocks, after the app was not running long enough that
      // the phone may have been offline or the device away unseen: restart both windows, keeping
      // the fired episodes so this evaluation still closes them. Within a live process every WAL
      // change and connectivity-driven drain refreshes, so the window keeps accruing.
      prior = CaptureStallClocks(
        phoneProgressAt: now,
        deviceProgressAt: now,
        deviceId: prior.deviceId,
        phoneFiredAt: prior.phoneFiredAt,
        deviceFiredAt: prior.deviceFiredAt,
        phoneEpisodeEntrySent: prior.phoneEpisodeEntrySent,
        deviceEpisodeEntrySent: prior.deviceEpisodeEntrySent,
        phoneUploadedAt: prior.phoneUploadedAt,
      );
    }

    // ---- Condition A: phone queue not uploading.
    var phoneProgressAt = prior.phoneProgressAt;
    final phoneBelowFloor = snapshot.phonePendingSeconds < phonePendingFloor.inSeconds;
    // Nothing worth waiting for, or no network to upload over: the window starts again. Waiting
    // offline is expected, so a stall must accrue its 6 h while the phone could upload.
    // The first online observation after an offline one also restarts it: the phone may have been
    // offline for the whole gap between the two.
    final networkReturned = snapshot.hasNetwork && _previousHadNetwork == false;
    // A queue that was below the floor last time starts its window now, however long ago that was:
    // the new audio has not waited for an upload yet.
    final phoneBecameEligible = _previousPhoneBelowFloor == true && !phoneBelowFloor;
    // SCA-6567 F2: within a live process, the transfer watchdog refreshes every 10 min while phone
    // work is pending, so a longer gap means the app was suspended. It may have been offline for
    // all of it without seeing the transition, so that time never counts toward a stall.
    final processWasSuspended = _previousPhone != null && unobserved;
    if (phoneBelowFloor ||
        processWasSuspended ||
        !snapshot.hasNetwork ||
        networkReturned ||
        phoneBecameEligible ||
        _phoneMoved(snapshot.phoneWalStates)) {
      phoneProgressAt = now;
    }
    _previousHadNetwork = snapshot.hasNetwork;
    _previousPhoneBelowFloor = phoneBelowFloor;
    if (phoneProgressAt.isAfter(now)) phoneProgressAt = now; // a clock set ahead never fires early
    _previousPhone = snapshot._ownedMaps
        ? snapshot.phoneWalStates
        : (snapshot.phoneWalStates.isEmpty ? const {} : Map.of(snapshot.phoneWalStates));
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
      _previousFractions = null;
    }
    // Drain progress on the same connected device: the only thing that clears a B episode.
    final deviceDrained = deviceId != null && deviceId == prior.deviceId && _deviceMoved(snapshot);
    if (deviceId != null &&
        deviceId == prior.deviceId &&
        (deviceBelowFloor || _previousDeviceBelowFloor == true || deviceDrained)) {
      deviceProgressAt = now;
    }
    _previousDeviceBelowFloor = deviceId == null ? null : deviceBelowFloor;
    if (deviceProgressAt.isAfter(now)) deviceProgressAt = now;
    if (deviceId != null) {
      _previousDevicePending = snapshot.devicePendingSeconds;
      _previousOffsets = snapshot._ownedMaps
          ? snapshot.deviceOffsets
          : (snapshot.deviceOffsets.isEmpty ? const {} : Map.of(snapshot.deviceOffsets));
      _previousFractions = snapshot._ownedMaps
          ? snapshot.deviceDownloadFractions
          : (snapshot.deviceDownloadFractions.isEmpty ? const {} : Map.of(snapshot.deviceDownloadFractions));
    }
    final deviceStalledFor = now.difference(deviceProgressAt);
    final deviceFired = deviceId != null && !deviceBelowFloor && deviceStalledFor >= stallWindow;

    // ---- Episodes (SCA-6567 F6): the first fire starts one. Real progress ends it as cleared; a
    // lapse leaves it open, so the 24 h outcome counts only stalls that actually moved. One that
    // is not firing and is past the 24 h window is settled as not cleared and dropped.
    final uploadedAt = prior.phoneUploadedAt;
    final priorPhoneFiredAt = prior.phoneFiredAt;
    final phoneCleared = priorPhoneFiredAt != null && uploadedAt != null && uploadedAt.isAfter(priorPhoneFiredAt);
    final priorDeviceFiredAt = prior.deviceFiredAt;
    final deviceCleared = priorDeviceFiredAt != null && deviceDrained;
    // Each episode carries whether its entry was sent: only a clear reads it, and none is sent for
    // an episode whose entry was not. A new episode starts unsent; one that keeps its start,
    // firing or lapsed, keeps what it had.
    ({DateTime? firedAt, bool entrySent}) episode(bool fired, bool cleared, DateTime? start, bool entrySent) {
      if (fired) {
        return cleared || start == null ? (firedAt: now, entrySent: false) : (firedAt: start, entrySent: entrySent);
      }
      if (cleared || start == null || now.difference(start) > clearanceWindow) return (firedAt: null, entrySent: false);
      return (firedAt: start, entrySent: entrySent);
    }

    final phone = episode(phoneFired, phoneCleared, priorPhoneFiredAt, prior.phoneEpisodeEntrySent);
    final device = episode(deviceFired, deviceCleared, priorDeviceFiredAt, prior.deviceEpisodeEntrySent);
    _clocks = CaptureStallClocks(
      phoneProgressAt: phoneProgressAt,
      deviceProgressAt: deviceProgressAt,
      deviceId: deviceId,
      phoneFiredAt: phone.firedAt,
      deviceFiredAt: device.firedAt,
      phoneEpisodeEntrySent: phone.entrySent,
      deviceEpisodeEntrySent: device.entrySent,
      observedAt: now,
      phoneUploadedAt: uploadedAt,
    );
    return CaptureStallVerdict(
      phoneFired: phoneFired,
      deviceFired: deviceFired,
      phonePending: Duration(seconds: snapshot.phonePendingSeconds),
      devicePending: Duration(seconds: snapshot.devicePendingSeconds),
      phoneStalledFor: phoneStalledFor,
      deviceStalledFor: deviceStalledFor,
      phoneClearedFiredAt: phoneCleared ? priorPhoneFiredAt : null,
      deviceClearedFiredAt: deviceCleared ? priorDeviceFiredAt : null,
    );
  }

  /// A WAL present last time whose status or retry count changed, or that left the queue
  /// (uploaded, retired, deleted), is movement. A WAL that only appeared is new audio, not progress.
  bool _phoneMoved(Map<String, String> current) {
    final previous = _previousPhone;
    if (previous == null || identical(previous, current)) return false;
    if (previous is _PhoneStates && current is _PhoneStates) {
      for (var i = 0; i < previous.buckets.length; i++) {
        final before = previous.buckets[i], after = current.buckets[i];
        if (identical(before, after)) continue;
        for (final id in before.keys) {
          if (before[id] != after[id]) return true;
        }
      }
      return false;
    }
    for (final entry in previous.entries) {
      final now = current[entry.key];
      if (now == null || now != entry.value) return true;
    }
    return false;
  }

  /// Fewer seconds on the device, a storage slot leaving it, any storage offset advancing, or a
  /// running download's fraction rising is drain progress. New audio recorded onto the device is
  /// not.
  bool _deviceMoved(CaptureStallSnapshot snapshot) {
    final previousPending = _previousDevicePending;
    if (previousPending != null && snapshot.devicePendingSeconds < previousPending) return true;
    final previous = _previousOffsets;
    if (previous == null) return false;
    for (final entry in previous.entries) {
      final offset = snapshot.deviceOffsets[entry.key];
      if (offset == null || offset > entry.value) return true;
    }
    final previousFractions = _previousFractions;
    if (previousFractions != null) {
      for (final entry in snapshot.deviceDownloadFractions.entries) {
        final before = previousFractions[entry.key];
        if (before != null && entry.value > before) return true;
      }
    }
    return false;
  }
}

/// Stateful [CaptureStallSnapshot] builder that memoizes the immutable `phoneWalStates`
/// map across refreshes when the eligible queue is unchanged, interns common `miss:<n>`
/// tokens, and gathers connected-device metrics in a single pass.
class CaptureStallSnapshotBuilder<T> {
  CaptureStallSnapshotBuilder({
    required String Function(T) idOf,
    required Object Function(T) statusOf,
    required String Function(T) statusNameOf,
    required int Function(T) retryCountOf,
    required bool Function(T, String) isOnConnectedDevice,
    required int Function(T) secondsOf,
    required String Function(T) deviceSlotOf,
    required int Function(T) storageOffsetOf,
    required double? Function(T) downloadFractionOf,
  })  : _idOf = idOf,
        _statusOf = statusOf,
        _statusNameOf = statusNameOf,
        _retryCountOf = retryCountOf,
        _isOnConnectedDevice = isOnConnectedDevice,
        _secondsOf = secondsOf,
        _deviceSlotOf = deviceSlotOf,
        _storageOffsetOf = storageOffsetOf,
        _downloadFractionOf = downloadFractionOf;

  final String Function(T) _idOf;
  final Object Function(T) _statusOf;
  final String Function(T) _statusNameOf;
  final int Function(T) _retryCountOf;
  final bool Function(T, String) _isOnConnectedDevice;
  final int Function(T) _secondsOf;
  final String Function(T) _deviceSlotOf;
  final int Function(T) _storageOffsetOf;
  final double? Function(T) _downloadFractionOf;

  final _phoneInput = <String, _PhoneInput>{};
  // Each phone item's id as last recorded, so a delta can drop an id the item no longer has.
  final _idByItem = HashMap<T, String>.identity();
  // Each phone id's item, or [_shared] when two or more items carry it. A shared id resolves by
  // list order, which only a full [build] sees, so a delta touching one falls back; a delta
  // elsewhere in the queue does not.
  final _itemsById = <String, Object?>{};
  static const _shared = Object();
  var _phoneStates = _PhoneStates.empty();
  int _revision = 0;
  @visibleForTesting
  int entriesCopiedForTesting = 0;
  @visibleForTesting
  int phoneRebuildsForTesting = 0;

  void clear() {
    _phoneInput.clear();
    _idByItem.clear();
    _itemsById.clear();
    _phoneStates = _PhoneStates.empty();
  }

  List<Map<String, String>>? _next;
  Map<String, String> _writable(String id) {
    final previous = _phoneStates.buckets;
    final buckets = _next ??= List.of(previous);
    final i = _PhoneStates.index(id);
    if (identical(buckets[i], previous[i])) {
      entriesCopiedForTesting += previous[i].length;
      buckets[i] = Map.of(previous[i]);
    }
    return buckets[i];
  }

  void _put(T item, String id) {
    final status = _statusOf(item);
    final retry = _retryCountOf(item);
    final input = _phoneInput[id];
    if (input == null || input.status != status || input.retry != retry) {
      _writable(id)[id] = CaptureStallSnapshot.walStateToken(_statusNameOf(item), retry);
      _phoneInput[id] = _PhoneInput(status, retry)..seen = _revision;
    } else {
      input.seen = _revision;
    }
  }

  Map<String, String> _publish() {
    if (_next != null) _phoneStates = _PhoneStates(_next!, _phoneInput.length);
    _next = null;
    return _phoneStates;
  }

  Map<String, String> _buildPhoneStates(List<T> items) {
    entriesCopiedForTesting = 0;
    phoneRebuildsForTesting++;
    _revision++;
    _idByItem.clear();
    _itemsById.clear();
    for (final item in items) {
      final id = _idOf(item);
      _put(item, id);
      _idByItem[item] = id;
      _itemsById[id] = _itemsById.containsKey(id) ? _shared : item;
    }
    if (_itemsById.length != _phoneInput.length) {
      _phoneInput.removeWhere((id, input) {
        if (input.seen == _revision) return false;
        _writable(id).remove(id);
        return true;
      });
    }
    return _publish();
  }

  /// Updates the phone states for [changed] items only: each is kept if [isPhoneItem] holds and
  /// dropped otherwise. Equals a full [build] over the resulting item set, or returns false without
  /// changing anything when it cannot (a changed item leaving or taking an id another item holds or
  /// shares): pass `phoneItems` to [build] then. Ids shared by unchanged items do not matter.
  bool applyPhoneDelta(Iterable<T> changed, bool Function(T) isPhoneItem) {
    final claimed = <String>{};
    for (final item in changed) {
      final old = _idByItem[item];
      if (old != null && !identical(_itemsById[old], item)) return false;
      if (!isPhoneItem(item)) continue;
      final id = _idOf(item);
      final owner = _itemsById[id];
      if ((owner != null && !identical(owner, item)) || !claimed.add(id)) return false;
    }
    entriesCopiedForTesting = 0;
    _revision++;
    for (final item in changed) {
      final id = isPhoneItem(item) ? _idOf(item) : null;
      final old = _idByItem[item];
      if (old != null && old != id) {
        _idByItem.remove(item);
        _itemsById.remove(old);
        _phoneInput.remove(old);
        _writable(old).remove(old);
      }
      if (id == null) continue;
      _put(item, id);
      _idByItem[item] = id;
      _itemsById[id] = item;
    }
    _publish();
    return true;
  }

  /// [phoneItems] null keeps the phone states of the last [build] or [applyPhoneDelta].
  /// [missingItems] need only include on-device items: the rest are skipped.
  CaptureStallSnapshot build({
    List<T>? phoneItems,
    required int phonePendingSeconds,
    required bool hasNetwork,
    required String? connectedDeviceId,
    required Iterable<T> missingItems,
  }) {
    if (phoneItems != null) _buildPhoneStates(phoneItems);
    var devicePendingSeconds = 0;
    Map<String, int>? deviceOffsets;
    Map<String, double>? deviceDownloadFractions;
    if (connectedDeviceId != null) {
      for (final item in missingItems) {
        if (!_isOnConnectedDevice(item, connectedDeviceId)) continue;
        final seconds = _secondsOf(item);
        if (seconds > 0) devicePendingSeconds += seconds;
        final slot = _deviceSlotOf(item);
        (deviceOffsets ??= {})[slot] = _storageOffsetOf(item);
        final fraction = _downloadFractionOf(item);
        if (fraction != null) (deviceDownloadFractions ??= {})[slot] = fraction;
      }
    }
    return CaptureStallSnapshot._owned(
      phonePendingSeconds: phonePendingSeconds,
      phoneWalStates: _phoneStates,
      hasNetwork: hasNetwork,
      connectedDeviceId: connectedDeviceId,
      devicePendingSeconds: devicePendingSeconds,
      deviceOffsets: deviceOffsets ?? const {},
      deviceDownloadFractions: deviceDownloadFractions ?? const {},
    );
  }
}

class _PhoneInput {
  _PhoneInput(this.status, this.retry);
  final Object status;
  final int retry;
  int seen = 0;
}

/// Queued evaluations can retain any earlier snapshot. Copy only the buckets
/// touched by a change and share all others, including with the detector.
class _PhoneStates extends UnmodifiableMapBase<String, String> {
  _PhoneStates(this.buckets, this.length);
  _PhoneStates.empty() : this(List.filled(_size, const {}), 0);
  static const _size = 128;
  static int index(Object? id) => id.hashCode % _size;
  final List<Map<String, String>> buckets;
  @override
  final int length;
  @override
  String? operator [](Object? key) => buckets[index(key)][key];
  @override
  Iterable<String> get keys => buckets.expand((bucket) => bucket.keys);
}
