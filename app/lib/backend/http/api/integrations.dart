import 'dart:convert';

import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/schema/gen/imports_integrations_wire.g.dart' as wire;
import 'package:omi/env/env.dart';
import 'package:omi/utils/logger.dart';

/// Response model for integration
class IntegrationResponse {
  final bool connected;
  final String appKey;

  /// False while the server cannot connect this integration for anyone yet.
  final bool available;

  IntegrationResponse({required this.connected, required this.appKey, this.available = true});

  factory IntegrationResponse.fromJson(Map<String, dynamic> json) {
    return IntegrationResponse.fromGenerated(wire.GeneratedIntegrationResponse.fromJson(json));
  }

  factory IntegrationResponse.fromGenerated(wire.GeneratedIntegrationResponse generated) {
    return IntegrationResponse(
        connected: generated.connected, appKey: generated.appKey, available: generated.available ?? true);
  }

  wire.GeneratedIntegrationResponse toGenerated() {
    return wire.GeneratedIntegrationResponse(connected: connected, appKey: appKey, available: available);
  }
}

/// Get integration connection status
Future<IntegrationResponse?> getIntegration(String appKey) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/integrations/$appKey',
    headers: {},
    method: 'GET',
    body: '',
  );

  if (response == null) return null;

  if (response.statusCode == 200) {
    var body = utf8.decode(response.bodyBytes);
    return IntegrationResponse.fromGenerated(
      wire.GeneratedIntegrationResponse.fromJson(jsonDecode(body) as Map<String, dynamic>),
    );
  } else {
    Logger.debug('getIntegration error ${response.statusCode}');
    return null;
  }
}

/// Save integration connection details
Future<bool> saveIntegration(String appKey, Map<String, dynamic> details) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/integrations/$appKey',
    headers: {},
    method: 'PUT',
    body: jsonEncode(details),
  );

  if (response == null) return false;

  if (response.statusCode == 200) {
    return true;
  } else {
    Logger.debug('saveIntegration error ${response.statusCode}');
    return false;
  }
}

/// Delete integration connection
Future<bool> deleteIntegration(String appKey) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/integrations/$appKey',
    headers: {},
    method: 'DELETE',
    body: '',
  );

  if (response == null) return false;

  if (response.statusCode == 204 || response.statusCode == 200) {
    return true;
  } else {
    Logger.debug('deleteIntegration error ${response.statusCode}');
    return false;
  }
}

/// Get OAuth URL for an integration
Future<String?> getIntegrationOAuthUrl(String appKey) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/integrations/$appKey/oauth-url',
    headers: {},
    method: 'GET',
    body: '',
  );

  if (response == null) return null;

  if (response.statusCode == 200) {
    var body = utf8.decode(response.bodyBytes);
    final data = wire.GeneratedOAuthUrlResponse.fromJson(jsonDecode(body) as Map<String, dynamic>);
    return data.authUrl;
  } else {
    Logger.debug('getIntegrationOAuthUrl error ${response.statusCode}');
    return null;
  }
}

/// Sync Apple Health data to backend
/// This sends health data collected from HealthKit to the server
Future<bool> syncAppleHealthData(Map<String, dynamic> healthData) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/integrations/apple-health/sync',
    headers: {},
    method: 'PUT',
    body: jsonEncode(healthData),
  );

  if (response == null) return false;

  if (response.statusCode == 200) {
    final data = wire.GeneratedAppleHealthSyncResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    Logger.debug('Apple Health data synced successfully');
    return data.status == 'ok';
  } else {
    Logger.debug('syncAppleHealthData error ${response.statusCode}');
    return false;
  }
}
