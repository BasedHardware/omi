import 'package:omi/utils/device.dart';

/// A help-center article. Intercom opens it in the app by [intercomId]; without Intercom, [url]
/// opens the same article in the browser, so the two can never point at different pages.
class HelpArticle {
  const HelpArticle(this.intercomId);

  final String intercomId;

  Uri get url => Uri.parse('https://help.omi.me/en/articles/$intercomId');

  static const chargeDevKit2 = HelpArticle('10003257-how-to-charge-devkit2');
  static const chargeOmi = HelpArticle('12123047-how-to-charge-omi');
  static const chargeDevice = HelpArticle('9907475-how-to-charge-the-device');

  /// How to charge the device with this advertised name; Friend and DevKit 1 share the last one.
  static HelpArticle charging(String deviceName) {
    if (deviceName == 'Omi DevKit 2') return chargeDevKit2;
    if (DeviceUtils.isDefaultOmiName(deviceName)) return chargeOmi;
    return chargeDevice;
  }
}
