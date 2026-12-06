import 'dart:async';

import 'package:intercom_flutter/intercom_flutter.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/platform/platform_service.dart';

class IntercomManager {
  static final IntercomManager _instance = IntercomManager._internal();
  static IntercomManager get instance => _instance;
  static final SharedPreferencesUtil _preferences = SharedPreferencesUtil();

  IntercomManager._internal();

  Intercom get intercom => Intercom.instance;

  /// Whether the messenger can be shown on this platform with the configured
  /// credentials. UI that offers a chat entry point hides itself when false.
  bool get isIntercomEnabled => _isIntercomEnabled;

  bool get _isIntercomEnabled =>
      PlatformService.isIntercomSupported && (Env.intercomAppId != null && Env.intercomAppId!.isNotEmpty);

  factory IntercomManager() {
    return _instance;
  }

  Future<void> initIntercom() async {
    if (Env.intercomAppId == null) return;
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => intercom.initialize(
        Env.intercomAppId!,
        iosApiKey: Env.intercomIOSApiKey,
        androidApiKey: Env.intercomAndroidApiKey,
      ),
    );
  }

  Future displayChargingArticle(String device) async {
    return PlatformService.executeIfSupportedAsync(_isIntercomEnabled, () async {
      if (device == 'Omi DevKit 2') {
        return await intercom.displayArticle('10003257-how-to-charge-devkit2');
      } else if (DeviceUtils.isDefaultOmiName(device)) {
        return await intercom.displayArticle('12123047-how-to-charge-omi');
      } else {
        return await intercom.displayArticle('9907475-how-to-charge-the-device');
      }
    });
  }

  Future loginIdentifiedUser(String uid) async {
    return PlatformService.executeIfSupportedAsync(_isIntercomEnabled, () => intercom.loginIdentifiedUser(userId: uid));
  }

  Future loginUnidentifiedUser() async {
    return PlatformService.executeIfSupportedAsync(_isIntercomEnabled, () => intercom.loginUnidentifiedUser());
  }

  Future displayEarnMoneyArticle() async {
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => intercom.displayArticle('10401566-build-publish-and-earn-with-omi-apps'),
    );
  }

  Future displayFirmwareUpdateArticle() async {
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => intercom.displayArticle('9995941-updating-your-devkit2-firmware'),
    );
  }

  Future logEvent(String eventName, {Map<String, dynamic>? metaData}) async {
    return PlatformService.executeIfSupportedAsync(_isIntercomEnabled, () => intercom.logEvent(eventName, metaData));
  }

  Future updateCustomAttributes(Map<String, dynamic> attributes) async {
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => intercom.updateUser(customAttributes: attributes),
    );
  }

  /// Empty values go as null: the SDK sends "" as a real value, which would erase a known email or name.
  Future updateUser(String? email, String? name, String? uid) async {
    String? orNull(String? value) => value == null || value.isEmpty ? null : value;
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => intercom.updateUser(email: orNull(email), name: orNull(name), userId: orNull(uid)),
    );
  }

  Future<void> setUserAttributes() async {
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => updateCustomAttributes({
        'Notifications Enabled': _preferences.notificationsEnabled,
        'Location Enabled': _preferences.locationEnabled,
        'Apps Enabled Count': _preferences.enabledAppsCount,
        'Apps Integrations Enabled Count': _preferences.enabledAppsIntegrationsCount,
        'Speaker Profile': _preferences.hasSpeakerProfile,
        'Calendar Enabled': _preferences.calendarEnabled,
        'Primary Language': _preferences.userPrimaryLanguage,
        'Authorized Storing Recordings': _preferences.permissionStoreRecordingsEnabled,
      }),
    );
  }

  Future<void> sendTokenToIntercom(String token) async {
    return PlatformService.executeIfSupportedAsync(
      _isIntercomEnabled,
      () => Intercom.instance.sendTokenToIntercom(token),
    );
  }
}
