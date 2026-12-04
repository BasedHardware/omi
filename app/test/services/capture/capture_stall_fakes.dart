import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/utils/analytics/capture_stall_day_record.dart';

/// In-memory key-value store for a detector under test.
class MemoryCaptureStallStore implements CaptureStallStore {
  final Map<String, String> values = {};

  @override
  Future<String?> read(String key) async => values[key];

  @override
  Future<void> write(String key, String value) async => values[key] = value;

  @override
  Future<void> removeWhere(bool Function(String key) predicate) async => values.removeWhere((key, _) => predicate(key));
}

const liveCaptureStall = CaptureStallTreatment(CaptureStallVariant.live, resolved: true);
const shadowCaptureStall = CaptureStallTreatment(CaptureStallVariant.shadow, resolved: true);
const offCaptureStall = CaptureStallTreatment(CaptureStallVariant.off, resolved: true);
const defaultCaptureStall = CaptureStallTreatment(CaptureStallVariant.live, resolved: false);

CaptureStallPhoneCandidate stallRow(String id, {String status = 'miss', int retryCount = 0}) =>
    CaptureStallPhoneCandidate(id: id, status: status, retryCount: retryCount);

/// A phone queue holding [rows] with twelve minutes of kept audio unless given.
CaptureStallObservation phoneQueued(
  List<CaptureStallPhoneCandidate> rows, {
  int pendingSeconds = 12 * 60,
  bool network = true,
  bool deviceConnected = false,
}) =>
    CaptureStallObservation(
      phoneCandidates: rows,
      phonePendingSeconds: pendingSeconds,
      phoneHasNetwork: network,
      onDevice: const [],
      captureDeviceConnected: deviceConnected,
    );

/// A connected capture device (unless given) holding [minutes] of audio.
CaptureStallObservation deviceHolding(int minutes, {bool connected = true}) => CaptureStallObservation(
      phoneCandidates: const [],
      phonePendingSeconds: 0,
      phoneHasNetwork: true,
      onDevice: [
        CaptureStallDeviceWal(id: 'device-wal-1', seconds: minutes * 60, storageOffset: 0),
      ],
      captureDeviceConnected: connected,
    );

/// Both queues stalled at once: the phone holds [rows], the device [minutes].
CaptureStallObservation bothStalled(List<CaptureStallPhoneCandidate> rows, int minutes) => CaptureStallObservation(
      phoneCandidates: rows,
      phonePendingSeconds: 12 * 60,
      phoneHasNetwork: true,
      onDevice: [
        CaptureStallDeviceWal(id: 'device-wal-1', seconds: minutes * 60, storageOffset: 0),
      ],
      captureDeviceConnected: true,
    );

Map<String, Object>? stallDayFields(MemoryCaptureStallStore store, DateTime day, {required int epoch}) =>
    CaptureStallDayRecord.fieldsFrom(store.values[CaptureStallDayRecord.dayKey(day)], identityEpoch: epoch);

/// Drains the device by [toMinutes] from offset [storageOffset].
CaptureStallObservation deviceDrainedTo(int toMinutes, {int storageOffset = 0}) => CaptureStallObservation(
      phoneCandidates: const [],
      phonePendingSeconds: 0,
      phoneHasNetwork: true,
      onDevice: [
        CaptureStallDeviceWal(id: 'device-wal-1', seconds: toMinutes * 60, storageOffset: storageOffset),
      ],
      captureDeviceConnected: true,
    );
