// What the saved pendant's button does, for the screens that tell a person to press it.

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/capture/pendant_button_mapping.dart';
import 'package:omi/utils/device.dart';

/// Whether one press of this account's saved pendant asks a question: a pendant with a button, its actions on, and
/// the question not moved to the double press.
bool pendantPressAsks() {
  final prefs = SharedPreferencesUtil();
  final device = prefs.accountSavedDevice;
  return device.id.isNotEmpty &&
      device.type == DeviceType.omi &&
      DeviceUtils.isOmiCv1(modelNumber: device.modelNumber, deviceName: device.name) &&
      prefs.pendantButtonMapping.askGesture == PendantButtonGesture.singleTap;
}
