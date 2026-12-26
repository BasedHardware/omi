import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/apps.dart';
import 'package:omi/backend/http/api/folders.dart';
import 'package:omi/backend/http/api/phone_calls.dart';
import 'package:omi/backend/http/api/speech_profile.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/dev_api_key.dart';
import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/dev_api_key_provider.dart';
import 'package:omi/providers/mcp_provider.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';

class _LocalEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'https://auth-not-required.invalid/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

const _secret = 'omi_app_key_SECRET_must_not_be_logged';
const _profileUrl = 'https://storage.invalid/speech.wav?X-Goog-Signature=$_secret';

const _folder = {
  'id': 'folder-1',
  'name': _secret,
  'created_at': '2026-10-25T09:00:00Z',
  'updated_at': '2026-10-25T09:00:00Z',
};

/// Responses a secret-bearing endpoint returns on success, keyed by path.
final _responses = <String, Object>{
  '/v1/apps/app-1/keys:POST': {'id': 'key-1', 'label': 'sk_...ged', 'secret': _secret, 'created_at': null},
  '/v1/apps/app-1/keys:GET': [
    {'id': 'key-1', 'label': 'sk_...ged', 'secret': _secret},
  ],
  '/v1/apps/mcp:POST': {'app_id': 'mcp-1', 'requires_oauth': true, 'auth_url': 'https://idp.invalid/a?state=$_secret'},
  '/v1/phone/token:POST': {'access_token': _secret, 'identity': 'user-1', 'ttl': 3600},
  '/v4/speech-profile:GET': {'url': _profileUrl},
  '/v3/speech-profile/expand:GET': [_profileUrl],
  '/v3/upload-audio:POST': {'url': _profileUrl},
  '/v1/apps/app-1:GET': {
    'id': 'app-1',
    'name': 'Backup',
    'author': 'Omi',
    'description': 'Backup fixture',
    'category': 'productivity',
    'image': '',
    'capabilities': ['external_integration'],
    'external_integration': {'auth_steps': [], 'app_home_url': 'https://plugin.invalid/setup?omi_token=$_secret'},
  },
  '/plugin/status:GET': {'is_setup_completed': true},
  '/v1/folders:POST': _folder,
  '/v1/folders/folder-1:PATCH': _folder,
};

/// Runs [body] while capturing every channel a log line can leave through: the app's [Logger]
/// (talker history), `debugPrint`, and zone `print`.
Future<String> _captureLogs(Future<void> Function() body) async {
  final captured = StringBuffer();
  Logger.instance.talker.cleanHistory();
  final previousDebugPrint = debugPrint;
  debugPrint = (String? message, {int? wrapWidth}) => captured.writeln(message);
  try {
    await runZoned(body, zoneSpecification: ZoneSpecification(print: (_, __, ___, line) => captured.writeln(line)));
  } finally {
    debugPrint = previousDebugPrint;
  }
  for (final entry in Logger.instance.talker.history) {
    captured.writeln(entry.generateTextMessage());
  }
  return captured.toString();
}

void main() {
  late HttpServer server;
  late HttpOverrides? previousHttpOverrides;
  var profileUploadUnavailable = false;

  setUpAll(() async {
    previousHttpOverrides = HttpOverrides.current;
    HttpOverrides.global = null;
    Env.init(_LocalEnv());
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await PlatformManager.initializeServices();
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      if (request.uri.path == '/v3/upload-audio' && request.method == 'POST') {
        await request.drain<void>();
        if (profileUploadUnavailable) {
          request.response.statusCode = HttpStatus.serviceUnavailable;
          request.response.headers.contentType = ContentType.json;
          request.response.write(jsonEncode({'detail': 'Provider rejected $_secret'}));
          await request.response.close();
          return;
        }
      }
      final payload = _responses['${request.uri.path}:${request.method}'];
      request.response.statusCode = payload == null ? HttpStatus.notFound : HttpStatus.ok;
      request.response.headers.contentType = ContentType.json;
      request.response.write(jsonEncode(payload ?? {'detail': 'not found $_secret'}));
      await request.response.close();
    });
    // A runtime override is credential-free, so requests reach the local server unauthenticated.
    Env.overrideApiBaseUrl('http://${server.address.host}:${server.port}/');
  });

  tearDownAll(() async {
    Env.clearApiBaseUrlOverrideForTesting();
    await server.close(force: true);
    HttpOverrides.global = previousHttpOverrides;
  });

  test('a created app API key reaches the caller but never the logs', () async {
    Map<String, dynamic>? created;
    final logs = await _captureLogs(() async => created = await createApiKeyServer('app-1'));

    expect(created?['secret'], _secret);
    expect(logs, contains('createApiKeyServer: 200'), reason: 'The status is still logged');
    expect(logs, isNot(contains(_secret)));
  });

  test('a folder reaches the caller but never the logs', () async {
    final logs = await _captureLogs(() async {
      expect((await createFolderApi(name: 'n'))?.name, _secret);
      expect((await updateFolderApi('folder-1', name: 'n'))?.name, _secret);
    });
    expect(logs, allOf(contains('createFolderApi: 200'), contains('updateFolderApi: 200')));
    expect(logs, isNot(contains(_secret)));
  });

  test('a key that was not revoked logs the status and never the answer', () async {
    final created = DateTime(2026);
    final logs = await _captureLogs(() async {
      final dev = DevApiKeyProvider()
        ..keys.add(DevApiKey(id: 'k', name: 'n', keyPrefix: 'p', createdAt: created, scopes: const []));
      final mcp = McpProvider()..keys.add(McpApiKey(id: 'k', name: 'n', keyPrefix: 'p', createdAt: created));
      expect(await dev.deleteKey('k'), isFalse);
      expect(await mcp.deleteKey('k'), isFalse);
    });
    expect(RegExp('API key was not revoked: .*404').allMatches(logs), isNotEmpty);
    expect(logs, isNot(contains(_secret)));
  });

  test('listing app API keys never logs a returned secret', () async {
    final logs = await _captureLogs(() async => expect(await listApiKeysServer('app-1'), hasLength(1)));
    expect(logs, isNot(contains(_secret)));
  });

  test('adding an MCP server never logs its OAuth auth_url', () async {
    final logs =
        await _captureLogs(() async => expect((await addMcpServer('n', 'https://mcp.invalid'))?['app_id'], 'mcp-1'));
    expect(logs, isNot(contains(_secret)));
  });

  test('a minted phone call token never reaches the logs', () async {
    final logs = await _captureLogs(() async => expect((await getPhoneCallToken()).token, isNotNull));
    expect(logs, isNot(contains(_secret)));
  });

  test('voice sample playback receives its signed URLs without logging them', () async {
    final logs = await _captureLogs(() async {
      expect(await getUserSpeechProfile(), _profileUrl);
      expect(await getExpandedProfileSamples(), [_profileUrl]);
    });
    expect(logs, isNot(contains(_secret)));
    expect(logs, contains('getUserSpeechProfile: 200'));
    expect(logs, contains('getExpandedProfileSamples: 200'));
  });

  test('voice sample upload succeeds without logging its response URL', () async {
    final directory = await Directory.systemTemp.createTemp('voice-profile-log-test-');
    addTearDown(() => directory.delete(recursive: true));
    final sample = await File('${directory.path}/sample.wav').writeAsBytes([1, 2, 3]);
    final logs = await _captureLogs(() async => expect(await uploadProfile(sample), isTrue));
    expect(logs, isNot(contains(_secret)));
    expect(logs, contains('uploadProfile: 200'));
  });

  test('voice sample upload reports typed 503 without logging the response body', () async {
    final directory = await Directory.systemTemp.createTemp('voice-profile-error-log-test-');
    addTearDown(() => directory.delete(recursive: true));
    final sample = await File('${directory.path}/sample.wav').writeAsBytes([1, 2, 3]);
    profileUploadUnavailable = true;
    addTearDown(() => profileUploadUnavailable = false);
    final failureLogs = await _captureLogs(() async {
      await expectLater(
        uploadProfile(sample),
        throwsA(isA<SpeechProfileUploadException>()
            .having((error) => error.statusCode, 'statusCode', HttpStatus.serviceUnavailable)
            .having((error) => error.detail, 'detail', contains(_secret))),
      );
    });
    expect(failureLogs, isNot(contains(_secret)));
    expect(failureLogs, contains('uploadProfile: 503'));
  });

  test('fresh app details return the launch grant without logging it', () async {
    Map<String, dynamic>? detail;
    final logs = await _captureLogs(() async => detail = await getAppDetailsServer('app-1'));
    expect((detail?['external_integration'] as Map)['app_home_url'], contains(_secret));
    expect(logs, contains('getAppDetailsServer: 200'));
    expect(logs, isNot(contains(_secret)));
  });

  test('vendor completion uses the real HTTP pool without forwarding an Omi bearer or logging the grant', () async {
    final vendor = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    String? authorization;
    vendor.listen((request) async {
      authorization = request.headers.value(HttpHeaders.authorizationHeader);
      expect(request.uri.queryParameters['omi_token'], _secret);
      request.response.headers.contentType = ContentType.json;
      request.response.write('{"is_setup_completed":true}');
      await request.response.close();
    });
    try {
      final logs = await _captureLogs(() async => expect(
          await getAppSetupStatus('http://${vendor.address.host}:${vendor.port}/plugin/status?omi_token=$_secret'),
          isA<ApiSuccess<AppSetupStatus>>().having((result) => result.data, 'status', AppSetupStatus.completed)));
      expect(authorization, isNull);
      expect(logs, isNot(contains(_secret)));
    } finally {
      await vendor.close(force: true);
    }
  });
}
