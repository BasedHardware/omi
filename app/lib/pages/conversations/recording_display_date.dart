import 'package:clock/clock.dart';
import 'package:omi/services/wals/device_capture_clock.dart' show deviceCaptureTimePlausible;

/// Display only. An implausible saved clock value does not name a calendar day.
/// This leaves the recording's stored timestamp and sync policy alone.
DateTime? recordingDisplayDate(int seconds, {int? nowSeconds}) {
  final now = nowSeconds ?? clock.now().millisecondsSinceEpoch ~/ 1000;
  if (!deviceCaptureTimePlausible(seconds, now)) return null;
  return DateTime.fromMillisecondsSinceEpoch(seconds * 1000);
}
