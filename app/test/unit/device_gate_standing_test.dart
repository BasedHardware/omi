// What onboarding's connect step learns about the account from the server. A read that got no answer must
// never pass for a new account: that would hold a paying customer who only changed phones.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_state.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/developer_webhook_auth_fixture.dart';

const _onboarding = '/v1/users/onboarding';
const _conversations = '/v1/conversations';

final _conversation = {
  'id': 'c1',
  'created_at': '2026-12-01T10:00:00Z',
  'started_at': '2026-12-01T10:00:00Z',
  'finished_at': '2026-12-01T10:05:00Z',
  'status': 'completed',
  'discarded': false,
  'structured': {'title': 'Plan', 'overview': '', 'emoji': ''},
  'transcript_segments': const <Object>[],
};

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late HttpServer server;
  late HttpOverrides? previousOverrides;

  /// What the server says at each path; it refuses the ones left out, with a status that is not retried.
  late Map<String, Object> answers;

  /// The server ran out of time on the list and says so.
  late bool cutShort;
  late List<Uri> requests;
  late List<Object?> visits;

  setUp(() async {
    final auth = DeveloperWebhookAuthFixture();
    SharedPreferences.setMockInitialValues({'uid': auth.uid!});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    AuthService.installLocalHarnessTokenGateway(auth);
    previousOverrides = HttpOverrides.current;
    HttpOverrides.global = null;
    answers = {};
    cutShort = false;
    requests = [];
    visits = [];
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      final body = await utf8.decoder.bind(request).join();
      if (request.uri.path == '/v1/users/waiting-room' && request.method == 'POST') {
        visits.add(jsonDecode(body));
      }
      requests.add(request.uri);
      final answer = answers[request.uri.path];
      if (cutShort) request.response.headers.set('X-Omi-List-Truncated', 'true');
      request.response
        ..statusCode = answer == null ? HttpStatus.notFound : HttpStatus.ok
        ..headers.contentType = ContentType.json
        ..write(jsonEncode(answer ?? {'detail': 'no'}));
      await request.response.close();
    });
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
  });

  tearDown(() async {
    Env.clearApiBaseUrlOverrideForTesting();
    HttpOverrides.global = previousOverrides;
    await server.close(force: true);
  });

  test('only the current account records entry and retries pending owner signals', () async {
    final uid = SharedPreferencesUtil().uid;
    expect(await syncWaitingRoom('other', change: DeviceWait.browsing), isFalse);
    await syncWaitingRoom(uid, change: DeviceWait.browsing);
    expect(await syncWaitingRoom(uid, change: DeviceWait.ordered), isFalse);
    answers['/v1/users/waiting-room'] = {'status': 'ok'};
    await syncWaitingRoom(uid, change: DeviceWait.browsing);
    await syncWaitingRoom(uid);
    expect(await syncWaitingRoom(uid, change: DeviceWait.none), isTrue);
    expect(visits, [
      {'action': 'entered'},
      {'action': 'ordered'},
      {'action': 'ordered'},
      {'action': 'have_omi'},
    ]);
  });

  for (final (name, says, standing) in <(String, Map<String, Object>, DeviceGateStanding)>[
    (
      'not finished and no conversations: new',
      {
        _onboarding: {'completed': false},
        _conversations: const <Object>[]
      },
      DeviceGateStanding.newcomer
    ),
    (
      'not finished, with a conversation: already uses Omi',
      {
        _onboarding: {'completed': false},
        _conversations: [_conversation]
      },
      DeviceGateStanding.customer
    ),
    (
      'finished before',
      {
        _onboarding: {'completed': true},
        _conversations: const <Object>[]
      },
      DeviceGateStanding.finished
    ),
    (
      'finished before, conversations not answered',
      {
        _onboarding: {'completed': true}
      },
      DeviceGateStanding.finished
    ),
    (
      'onboarding not answered, with a conversation: already uses Omi',
      {
        _conversations: [_conversation]
      },
      DeviceGateStanding.customer
    ),
    (
      'onboarding not answered: nobody can say this account is new',
      {_conversations: const <Object>[]},
      DeviceGateStanding.unknown
    ),
    (
      'conversations not answered: nobody can say this account is new',
      {
        _onboarding: {'completed': false}
      },
      DeviceGateStanding.unknown
    ),
    ('nothing answered', const {}, DeviceGateStanding.unknown),
  ]) {
    test(name, () async {
      answers = says;
      expect(await readDeviceGateStanding(), standing);
    });
  }

  test('an empty list the server cut short does not make an account new', () async {
    answers = {
      _onboarding: {'completed': false},
      _conversations: const <Object>[]
    };
    cutShort = true;
    expect(await readDeviceGateStanding(), DeviceGateStanding.unknown);
  });

  test('conversations that Home hides count too', () async {
    await readDeviceGateStanding();
    final asked = requests.singleWhere((uri) => uri.path == _conversations);
    expect(asked.queryParameters['include_discarded'], 'true');
  });
}
