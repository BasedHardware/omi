// Owns one rule: a request ends with the sign-in that made it. Nothing of it is sent, or handed back, after
// that account has left, whoever is signed in next, the same person included.
//
// The repeat after a 401 under another account is covered by repeat_after_401_account_test.dart.

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/messages.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';

String _token(String account, {Duration life = const Duration(hours: 1)}) {
  final exp = DateTime.now().add(life).millisecondsSinceEpoch ~/ 1000;
  return 'header.${base64Url.encode(utf8.encode(jsonEncode({'sub': account, 'exp': exp})))}.signature';
}

String _account(String? header) {
  if (header == null) return 'nobody';
  return (jsonDecode(utf8.decode(base64Url.decode(base64Url.normalize(header.split('.')[1])))) as Map)['sub'] as String;
}

final class _Accounts implements AuthTokenGateway {
  String? uid = 'first';
  void Function()? duringRefresh;

  @override
  AuthUserSnapshot? get currentUser => uid == null ? null : AuthUserSnapshot(uid: uid!);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async {
    final account = uid!;
    final hook = duringRefresh;
    duringRefresh = null;
    hook?.call();
    return RefreshedAuthToken(token: _token(account), expirationTime: DateTime.now().add(const Duration(hours: 1)));
  }

  @override
  Future<void> signOut() async => uid = null;
}

/// The account can change while an upload reads its file, after the request was signed.
class _WatchedFile extends Fake implements File {
  _WatchedFile(this._file, this._onLength);
  final File _file;
  final void Function() _onLength;

  @override
  String get path => _file.path;
  @override
  Future<int> length() {
    _onLength();
    return _file.length();
  }

  @override
  Stream<List<int>> openRead([int? start, int? end]) => _file.openRead(start, end);
}

class _LocalServer implements EnvFields {
  @override
  String apiBaseUrl = '';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  final local = _LocalServer();
  late HttpServer server;
  late _Accounts accounts;
  late File upload;
  late String url;

  /// Who asked for what, in order.
  final received = <String>[];

  /// The status of each answer; 200 once it runs out.
  final statuses = <int>[];
  var answer = <String, Object?>{'status': 'ok', 'transcript': 'words'};
  void Function()? beforeAnswer;
  Completer<void>? held;

  setUpAll(() => Env.init(local));

  setUp(() async {
    HttpOverrides.global = null;
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    accounts = _Accounts();
    AuthService.installLocalHarnessTokenGateway(accounts);
    AuthService.instance.markAuthenticatedUser('first');
    SharedPreferencesUtil().authToken = _token('first');
    received.clear();
    statuses.clear();
    beforeAnswer = null;
    held = null;
    upload = File('${Directory.systemTemp.path}/omi-request-session-$pid.wav')..writeAsBytesSync([1, 2, 3]);
    addTearDown(upload.deleteSync);
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      await request.drain<void>();
      if (request.uri.path == '/held') {
        await held!.future;
      } else if (request.uri.path == '/who') {
        final header = request.headers.value('authorization')!;
        received.add(header);
        if (received.length == 1) await held!.future;
        request.response.write(header);
      } else {
        received.add('${_account(request.headers.value('authorization'))} ${request.method}');
        final hook = beforeAnswer;
        beforeAnswer = null;
        hook?.call();
        request.response.statusCode = statuses.isEmpty ? 200 : statuses.removeAt(0);
        request.response.write(jsonEncode(answer));
      }
      await request.response.close();
    });
    local.apiBaseUrl = 'http://${server.address.host}:${server.port}/';
    url = '${local.apiBaseUrl}v1/anything';
  });

  tearDown(() => server.close(force: true));

  void leave() {
    accounts.uid = null;
    AuthService.instance.handleAuthUserChanged(null);
    SharedPreferencesUtil().authToken = '';
  }

  void arrive(String uid) {
    accounts.uid = uid;
    AuthService.instance.handleAuthUserChanged(uid);
    AuthService.instance.markAuthenticatedUser(uid);
    SharedPreferencesUtil().authToken = _token(uid);
  }

  final changes = <String, void Function()>{
    'the account signs out': leave,
    'another account signs in': () => arrive('second'),
    'the same account signs out and in again': () {
      leave();
      arrive('first');
    },
  };

  Future<Object?> quietly(Future<Object?> request) async {
    try {
      return await request;
    } catch (error) {
      return error;
    }
  }

  // The streamed voice question has its own owner check, in saved pendant questions.
  final kinds = <String, Future<Object?> Function(File file)>{
    'a plain request': (_) => makeApiCall(url: url, headers: {}, body: '{}', method: 'POST'),
    'a raw request': (_) => makeRawApiCall(url: url, method: 'POST', body: '{}'),
    'an upload': (file) => makeMultipartApiCall(url: url, files: [file]),
    'an upload outside the pool': (file) => makeMultipartApiCallUnpooled(url: url, files: [file]),
    'a streamed question': (_) => makeStreamingApiCall(url: url, body: '{}').toList(),
    'account deletion': (_) => deleteAccount(reason: 'other'),
  };

  for (final MapEntry(key: change, value: happen) in changes.entries) {
    group('When $change,', () {
      for (final MapEntry(key: kind, value: send) in kinds.entries) {
        final first = kind == 'account deletion' ? 'first DELETE' : 'first POST';

        test('$kind still being signed is not sent', () async {
          SharedPreferencesUtil().authToken = _token('first', life: const Duration(minutes: 2));
          accounts.duringRefresh = happen;
          await quietly(send(upload));
          expect(received, isEmpty);
        });

        test('$kind is not repeated after a 401', () async {
          statuses.add(401);
          beforeAnswer = happen;
          await quietly(send(upload));
          expect(received, [first]);
        });

        test('$kind is not repeated after a 401 while its new token is fetched', () async {
          statuses.add(401);
          accounts.duringRefresh = happen;
          await quietly(send(upload));
          expect(received, [first]);
        });
      }

      for (final kind in ['a plain request', 'account deletion']) {
        test('$kind is not tried again after a server error', () async {
          statuses.add(500);
          beforeAnswer = happen;
          await quietly(kinds[kind]!(upload));
          expect(received, hasLength(1));
        });

        test('$kind waiting for a free connection is not sent', () async {
          held = Completer<void>();
          final busy = [
            for (var i = 0; i < 10; i++)
              makeApiCall(url: '${local.apiBaseUrl}held?$i', headers: {}, body: '', method: 'POST', retries: 0),
          ];
          await Future<void>.delayed(const Duration(milliseconds: 100));
          final waiting = quietly(kinds[kind]!(upload));
          await Future<void>.delayed(const Duration(milliseconds: 100));
          happen();
          held!.complete();
          await busy.wait;
          await waiting;
          expect(received, isEmpty);
        });
      }

      for (final kind in ['an upload', 'an upload outside the pool']) {
        test('$kind still reading its file is not sent', () async {
          await quietly(kinds[kind]!(_WatchedFile(upload, happen)));
          expect(received, isEmpty);
        });
      }

      test('a running read hands nothing back', () async {
        beforeAnswer = happen;
        expect(await makeApiCall(url: url, headers: {}, body: '', method: 'GET'), isNull);
        expect(received, ['first GET']);
      });

      test('a finished write still says how it ended', () async {
        beforeAnswer = happen;
        expect((await makeApiCall(url: url, headers: {}, body: '{}', method: 'POST'))?.statusCode, 200);
      });

      test('the rest of a long voice note is not sent', () async {
        beforeAnswer = happen;
        await quietly(transcribeVoiceMessage([upload, upload, upload]));
        expect(received, ['first POST']);
      });
    });
  }

  // Firebase reports the account first; the sign-in that called it marks the account a moment later.
  test('a request started while the sign-in settles is still tried again', () async {
    statuses.add(500);
    beforeAnswer = () => AuthService.instance.markAuthenticatedUser('first');
    final response = await makeApiCall(url: url, headers: {}, body: '{}', method: 'POST');
    expect(received, ['first POST', 'first POST']);
    expect(response?.statusCode, 200);
  });

  // The plan read asks to be sent only while the phone's plan answer is current, and settling resets that answer.
  test('a plan read answered while the same account settles is kept', () async {
    SharedPreferencesUtil().uid = 'first';
    final usual = answer;
    addTearDown(() => answer = usual);
    answer = {
      'subscription': <String, Object?>{},
      for (final count in ['transcription_seconds', 'words_transcribed', 'insights_gained']) ...{
        '${count}_used': 7,
        '${count}_limit': 9,
      },
    };
    beforeAnswer = () => AuthService.instance.markAuthenticatedUser('first');
    expect((await getUserSubscription())?.transcriptionSecondsUsed, 7);
  });

  // The pool joins equal running reads, and the session check drops the answer of whoever left.
  for (final next in ['second', 'first']) {
    test('$next reading an address that the last sign-in is still reading gets an answer of its own', () async {
      final who = '${local.apiBaseUrl}who';
      held = Completer<void>();
      final left = makeApiCall(url: who, headers: {}, body: '', method: 'GET');
      while (received.isEmpty) {
        await Future<void>.delayed(const Duration(milliseconds: 5));
      }
      leave();
      arrive(next);
      final token = _token(next, life: const Duration(hours: 2));
      SharedPreferencesUtil().authToken = token;
      final reads = [for (var i = 0; i < 2; i++) makeApiCall(url: who, headers: {}, body: '', method: 'GET')];
      final own = [for (final read in reads) (await read)?.body];
      held!.complete();
      expect(own, List.filled(2, 'Bearer $token'));
      expect(received, hasLength(2), reason: 'reads of one sign-in still share');
      expect(await left, isNull);
    });
  }

  test('a voice note in several parts is sent whole while the account stays', () async {
    expect(await transcribeVoiceMessage([upload, upload]), 'words words');
    expect(received, ['first POST', 'first POST']);
  });

  test('signing out and an expired session both end the work of that sign-in', () async {
    var same = AuthService.instance.sameSession();
    expect(same(), isTrue);
    await AuthService.instance.signOut();
    arrive('first');
    expect(same(), isFalse);

    same = AuthService.instance.sameSession();
    await AuthService.instance
        .expireSession(const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.missingToken));
    arrive('first');
    expect(same(), isFalse);
    expect(AuthService.instance.sameSession()(), isTrue);
  });
}
