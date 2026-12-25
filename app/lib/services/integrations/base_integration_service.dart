import 'package:omi/services/integrations/integration_oauth.dart';

import 'package:omi/backend/http/api/integrations.dart';
import 'package:omi/backend/preferences.dart';

abstract class BaseIntegrationService {
  final String prefKey;

  /// Key whose OAuth flow grants this integration. Several integrations can share
  /// one grant (Gmail rides Google Calendar).
  final String oauthAppKey;

  BaseIntegrationService({required this.prefKey, required this.oauthAppKey});

  bool get isAuthenticated {
    return SharedPreferencesUtil().getBool(prefKey);
  }

  Future<bool> authenticate({bool Function()? isCurrent}) =>
      launchIntegrationOAuth(() => getIntegrationOAuthUrl(oauthAppKey), isCurrent: isCurrent);
}
