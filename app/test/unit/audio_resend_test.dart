// Kept copies of transcribed recordings, sent again only where the server asks, and only when nothing else would notice.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/audio_resend.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/wals/audio_resend.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_cold_history.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_sqlite_index.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/services/wals/wal_syncs.dart';
import 'package:omi/utils/audio_resend_match.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../helpers/home_fixture_env.dart';
import '../support/wal_audio_proof.dart';

const _owner = 'owner-a';
const _t0 = 1700000000;

/// A server that asks for [pages] and writes down everything it is told.
class _Server {
  _Server(this.pages);
  final List<List<(String, num, num)>> pages;
  final requests = <String>[];
  final uploads = <(String, String)>[]; // The stretch, and the names of its files.
  http.Response Function(String window) answer = (_) => http.Response('{"result": "stored"}', 200);
  int listStatus = 200;
  Map<String, String> headers = const {};
  void Function()? onList;

  AudioResendApi get api => AudioResendApi(
        send: (request) async {
          final path = request.url.split('/v2/sync-local-files/').last;
          requests.add('${request.method} $path${request.body.isEmpty ? '' : ' ${request.body}'}');
          if (request.method == 'POST') return http.Response('', 204);
          onList?.call();
          final page = int.parse(path.split('=').last);
          return http.Response(
              jsonEncode({
                'windows': [
                  for (final (id, start, end) in pages.isEmpty ? const <(String, num, num)>[] : pages[page])
                    {'id': id, 'start': start, 'end': end}
                ],
                'next_page': page + 1 < pages.length ? page + 1 : null,
              }),
              listStatus,
              headers: headers);
        },
        upload: (url, files, current) async {
          final window = url.split('/').last;
          uploads.add((window, [for (final file in files) file.path.split('/').last].join(' ')));
          return answer(window);
        },
      );
}

class _Ledger implements ResendLedger {
  _Ledger(this.files);
  final List<ResendFile> files;
  final leased = <String>[];
  int reads = 0;

  @override
  Future<List<ResendFile>> copies(String owner, List<({int start, int end})> spans) async {
    reads++;
    expect(owner, _owner);
    return files;
  }

  @override
  void lease(Iterable<String> walIds) => leased.addAll(walIds);
  @override
  void release(Iterable<String> walIds) => walIds.toList().forEach(leased.remove);
}

class _Listener implements IWalSyncListener {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _NoTimer implements Timer {
  @override
  void cancel() {}
  @override
  bool get isActive => true;
  @override
  int get tick => 0;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  late DateTime now;
  var enabled = true, ready = true, foreground = true;

  AudioResend phone(_Server server) => AudioResend(
        api: server.api,
        enabled: () => enabled,
        phoneReady: () async => ready,
        foreground: () => foreground,
        now: () => now,
      );

  /// A copy that starts [at] seconds after the first one.
  ResendFile copy(int at, {int seconds = 60, bool exists = true, int bytes = 3, String? name}) {
    final path = '${dir.path}/${name ?? 'audio_omi_opus_16000_1_fs160_${_t0 + at}.bin'}';
    if (exists) File(path).writeAsBytesSync(List.filled(bytes, 1));
    return (walId: 'wal$at', path: path, start: _t0 + at, seconds: seconds);
  }

  (String, num, num) window(int page, int at, [num seconds = 60]) =>
      ('$page.w${at.toString().padLeft(15, '0')}', _t0 + at, _t0 + at + seconds);

  setUpAll(() => Env.init(HomeFixtureEnv()));
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': _owner, 'unlimitedLocalStorageEnabled': true});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
    dir = await Directory.systemTemp.createTemp('audio-resend-');
    addTearDown(() => dir.delete(recursive: true));
    now = DateTime.utc(2026, 12, 29, 12);
    enabled = ready = foreground = true;
  });

  test('every page is listed and counted, then each stretch goes with every copy that touches it', () async {
    final server = _Server([
      [window(0, 30), window(0, 600)],
      [window(1, 1200, 61.5)],
    ]);
    final ledger = _Ledger([copy(0), copy(60), copy(1190), copy(1250, exists: false)]);
    server.answer = (_) {
      expect(ledger.leased, isNotEmpty, reason: 'retention leaves the files alone while they are read');
      return http.Response('{"result": "stored"}', 200);
    };
    final app = phone(server);
    await app.run(ledger);
    expect(server.requests, [
      'GET audio-resend?page=0',
      'POST audio-resend/0/held {"windows":1,"seconds":60}',
      'GET audio-resend?page=1',
      'POST audio-resend/1/held {"windows":1,"seconds":50}',
    ]);
    expect(server.uploads, [
      (window(0, 30).$1, 'audio_omi_opus_16000_1_fs160_$_t0.bin audio_omi_opus_16000_1_fs160_${_t0 + 60}.bin'),
      (window(1, 1200).$1, 'audio_omi_opus_16000_1_fs160_${_t0 + 1190}.bin'),
    ]);
    expect(ledger.leased, isEmpty);
    expect(dir.listSync(), hasLength(3), reason: 'no answer deletes a copy');

    await app.run(ledger);
    await phone(server).run(ledger);
    expect((server.requests.length, server.uploads.length), (4, 2), reason: 'once a day, also after a restart');
    now = now.add(const Duration(days: 1));
    await app.run(ledger);
    expect(server.requests, hasLength(8));
  });

  test(
      'nothing is asked for with the switch off, signed out, on a phone that is not ready or while uploads are limited',
      () async {
    final server = _Server([
      [window(0, 0)]
    ]);
    final ledger = _Ledger([copy(0)]);
    final app = phone(server);
    enabled = false;
    await app.run(ledger);
    enabled = true;
    ready = false;
    await app.run(ledger);
    ready = true;
    foreground = false;
    await app.run(ledger);
    foreground = true;
    SyncRateLimiter.instance.markLimited(retryAfterSeconds: 600);
    await app.run(ledger);
    SyncRateLimiter.instance.clear();
    SharedPreferencesUtil().uid = '';
    await app.run(ledger);
    expect([...server.requests, ...server.uploads, if (ledger.reads > 0) 'history'], isEmpty);
    SharedPreferencesUtil().uid = _owner;
    await app.run(ledger);
    expect(server.uploads, hasLength(1));
  });

  test('switched off while it sends, it stops, and a phone that never heard of the switch does nothing', () async {
    final server = _Server([
      [window(0, 0), window(0, 60)]
    ]);
    server.answer = (_) {
      enabled = false;
      return http.Response('{"result": "stored"}', 200);
    };
    final ledger = _Ledger([copy(0), copy(60)]);
    await phone(server).run(ledger);
    expect(server.uploads, hasLength(1));

    final silent = _Server([]);
    await AudioResend(api: silent.api, phoneReady: () async => true, foreground: () => true).run(ledger);
    expect(silent.requests, isEmpty);
  });

  test('a list made in front is finished behind a locked screen, and stops when the phone is no longer ready',
      () async {
    final server = _Server([
      [window(0, 0), window(0, 60), window(0, 120)]
    ]);
    final ledger = _Ledger([copy(0), copy(60), copy(120)]);
    server.answer = (_) {
      ready = false;
      return http.Response('{"result": "later"}', 200);
    };
    final app = phone(server);
    await app.run(ledger);
    expect(server.uploads, hasLength(1));
    (foreground, ready) = (false, true);
    await app.run(ledger);
    ready = true;
    await app.run(ledger);
    expect([for (final (id, _) in server.uploads) id], [window(0, 0).$1, window(0, 60).$1, window(0, 120).$1],
        reason: '`later` is another day');
    expect(ledger.reads, 1);
  });

  test('a copy deleted since the list was made is skipped, and the rest still goes', () async {
    final server = _Server([
      [window(0, 0), window(0, 60), window(0, 120)]
    ]);
    final ledger = _Ledger([copy(0), copy(70, seconds: 40), copy(130)]);
    server.answer = (_) {
      final next = File(ledger.files[1].path);
      if (next.existsSync()) next.deleteSync();
      return http.Response('{"result": "stored"}', 200);
    };
    await phone(server).run(ledger);
    expect([for (final (id, _) in server.uploads) id], [window(0, 0).$1, window(0, 120).$1]);
    expect(ledger.leased, isEmpty);
  });

  test('a stretch is written down before it leaves, so a crash cannot send it twice in a day', () async {
    final server = _Server([
      [window(0, 0)]
    ]);
    server.answer = (_) => throw StateError('the app is gone');
    final ledger = _Ledger([copy(0)]);
    await phone(server).run(ledger);
    expect(ledger.leased, isEmpty);
    server.answer = (_) => http.Response('{"result": "stored"}', 200);
    await phone(server).run(ledger);
    expect(server.uploads, hasLength(1));
    now = now.add(const Duration(days: 1));
    await phone(server).run(ledger);
    expect(server.uploads, hasLength(2));
  });

  test('at most four hours of sound leave the phone in a day', () async {
    const quarter = 15 * 60;
    final server = _Server([
      [for (var i = 0; i < 20; i++) window(0, i * 2 * quarter, 300)]
    ]);
    final ledger = _Ledger([for (var i = 0; i < 20; i++) copy(i * 2 * quarter, seconds: quarter)]);
    await phone(server).run(ledger);
    expect(server.uploads, hasLength(AudioResend.maxSecondsPerDay ~/ quarter));
    await phone(server).run(ledger);
    expect(server.uploads, hasLength(16));
  });

  test('an upload the server would refuse for its size is not made', () async {
    final server = _Server([
      [window(0, 0, 300), window(0, 600, 300), window(0, 1200, 300), window(0, 2400, 300)]
    ]);
    final ledger = _Ledger([
      for (var i = 0; i <= AudioResend.maxFiles; i++) copy(i * 3, seconds: 3),
      copy(600, seconds: 300, bytes: 3),
      copy(1200, seconds: 300, bytes: 3),
      copy(2400, seconds: AudioResend.maxSeconds + 1),
    ]);
    // Sparse, so the test writes nothing.
    final big = File(ledger.files[ledger.files.length - 2].path).openSync(mode: FileMode.write);
    big.truncateSync(AudioResend.maxBytes + 1);
    big.closeSync();
    await phone(server).run(ledger);
    expect([for (final (id, _) in server.uploads) id], [window(0, 600).$1]);
  });

  group('refusals', () {
    for (final status in [400, 413, 422]) {
      test('$status is about one stretch', () async {
        final server = _Server([
          [window(0, 0), window(0, 60)]
        ]);
        server.answer =
            (id) => id == window(0, 0).$1 ? http.Response('', status) : http.Response('{"result":"x"}', 200);
        await phone(server).run(_Ledger([copy(0), copy(60)]));
        expect(server.uploads, hasLength(2));
      });
    }

    test('404 ends the day', () async {
      final server = _Server([
        [window(0, 0), window(0, 60)]
      ]);
      server.answer = (_) => http.Response('', 404);
      await phone(server).run(_Ledger([copy(0), copy(60)]));
      final off = _Server([])..listStatus = 404;
      now = now.add(const Duration(days: 1));
      await phone(off).run(_Ledger([copy(0)]));
      await phone(off).run(_Ledger([copy(0)]));
      expect((server.uploads.length, off.requests.length), (1, 1));
    });

    test('a busy server or a lost connection gets a rest, then the next stretch', () async {
      final server = _Server([
        [window(0, 0), window(0, 60), window(0, 120)]
      ]);
      final app = phone(server);
      final ledger = _Ledger([copy(0), copy(60), copy(120)]);
      server.answer = (_) => http.Response('', 503, headers: {'retry-after': '1800'});
      await app.run(ledger);
      now = now.add(const Duration(minutes: 29));
      await app.run(ledger);
      expect(server.uploads, hasLength(1));
      now = now.add(const Duration(minutes: 2));
      server.answer = (_) => throw const SocketException('offline');
      await app.run(ledger);
      await app.run(ledger);
      expect(server.uploads, hasLength(2));
      now = now.add(const Duration(minutes: 16));
      server.answer = (_) => http.Response('{"result": "unproven"}', 200);
      await app.run(ledger);
      expect([for (final (id, _) in server.uploads) id], [window(0, 0).$1, window(0, 60).$1, window(0, 120).$1]);
    });

    test('an answer nobody knows is not taken for a list', () async {
      for (final body in ['[]', '{"windows": [{"id": 1}]}', 'nothing']) {
        final sent = <String>[];
        final api = AudioResendApi(send: (request) async {
          sent.add(request.method);
          return http.Response(body, 200);
        });
        final app = AudioResend(
            api: api, enabled: () => true, phoneReady: () async => true, foreground: () => true, now: () => now);
        await app.run(_Ledger([copy(0)]));
        await app.run(_Ledger([copy(0)]));
        expect(sent, ['GET']);
      }
    });
  });

  test('another account signing in stops the turn, and its own turn starts from nothing', () async {
    final server = _Server([
      [window(0, 0), window(0, 60)]
    ]);
    final ledger = _Ledger([copy(0), copy(60)]);
    server.answer = (_) {
      SharedPreferencesUtil().uid = 'owner-b';
      return http.Response('{"result": "stored"}', 200);
    };
    final app = phone(server);
    await app.run(ledger);
    expect(server.uploads, hasLength(1));
    final other = _Server([]);
    await phone(other).run(_OthersLedger());
    expect(other.requests, ['GET audio-resend?page=0']);

    // Switched while the list was on its way: nothing is counted or sent for either account.
    SharedPreferencesUtil().uid = _owner;
    now = now.add(const Duration(days: 1));
    final late = _Server([
      [window(0, 0)]
    ])
      ..onList = () => SharedPreferencesUtil().uid = 'owner-b';
    await phone(late).run(_Ledger([copy(0)]));
    expect([...late.requests, ...late.uploads], ['GET audio-resend?page=0']);
  });

  test('over HTTP the files keep their names and bytes, and none leave once another account signed in', () async {
    PlatformManager.initializeForLocalHarness();
    final previous = HttpOverrides.current;
    HttpOverrides.global = null;
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
    addTearDown(() async {
      Env.overrideApiBaseUrl('http://127.0.0.1:1/');
      HttpOverrides.global = previous;
      await server.close(force: true);
    });
    final posts = <(String, String)>[];
    server.listen((request) async {
      final body = await request.fold<List<int>>([], (all, bytes) => all..addAll(bytes));
      posts.add((request.uri.path, latin1.decode(body)));
      request.response.write('{"result": "not_needed"}');
      await request.response.close();
    });
    final id = window(0, 0).$1;
    final files = [File(copy(0).path), File(copy(60, bytes: 7).path)];
    final sent = await const AudioResendApi().send(id, files, () => true);
    expect((sent as ApiSuccess<AudioResendAnswer>).data, AudioResendAnswer.done);
    final (path, body) = posts.single;
    expect(path, '/v2/sync-local-files/audio-resend/$id');
    expect(RegExp('name="files"; filename="([^"]+)"').allMatches(body).map((match) => match.group(1)),
        [for (final file in files) file.path.split('/').last]);
    expect(body, contains('\x01' * 7));

    var checks = 0;
    final switched = await const AudioResendApi().send(id, files, () => checks++ == 0);
    expect((switched as ApiFailure<AudioResendAnswer>).problem.kind, ApiProblemKind.transport);
    expect(posts, hasLength(1));
  });

  group('matching', () {
    AudioResendWindow asked(num start, num end) =>
        (id: '0.w', start: _t0 + start.toDouble(), end: _t0 + end.toDouble());

    test('a neighbour goes along, a sliver alone does not, and two pendants or two rows count once', () {
      final files = [
        copy(-61), // Ends a second before.
        copy(-5, seconds: 5), // Ends where the stretch starts.
        copy(0),
        copy(0, name: 'audio_other_opus_16000_1_fs160_$_t0.bin'),
        copy(0),
        copy(60),
        copy(103),
      ];
      final match = matchResend(([asked(0.4, 100.2)], files)).single;
      expect([
        for (final file in match.files) file.path.split('/').last
      ], [
        for (final (device, at) in [('omi', -61), ('omi', -5), ('omi', 0), ('other', 0), ('omi', 60)])
          'audio_${device}_opus_16000_1_fs160_${_t0 + at}.bin'
      ]);
      expect((match.heldSeconds, match.bytes), (101, 15));
      expect(matchResend(([asked(160, 460)], files)), isEmpty);
      expect(matchResend(([asked(0, 100)], [copy(0, bytes: 0)])), isEmpty);
    });

    test('a long file is found by a stretch deep inside it', () {
      final files = [copy(0, seconds: 900), for (var i = 0; i < 80; i++) copy(900 + i * 10, seconds: 10)];
      expect(matchResend(([asked(700, 1000)], files)).single.files, hasLength(12));
    });

    test('neighbouring stretches share one read of the history', () {
      expect(resendSpans([asked(3900, 4200), asked(0, 300), asked(9000, 9300)]), [
        (start: _t0 - 2, end: _t0 + 4202),
        (start: _t0 + 8998, end: _t0 + 9302),
      ]);
      final day = resendSpans([for (var i = 0; i < 288; i++) asked(i * 300, i * 300 + 300)]);
      expect(day.length, 3);
      expect(day.every((span) => span.end - span.start <= 12 * 3600), isTrue);
    });
  });

  group('the phone itself', () {
    late List<String> networks;
    late Object? battery;
    setUp(() {
      networks = ['wifi'];
      battery = {'battery_level': 60, 'battery_charging': false, 'os_battery_saver': false, 'thermal_state': 'fair'};
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      const wires = MethodChannel('dev.fluttercommunity.plus/connectivity'),
          power = MethodChannel('com.omi/phone_battery');
      messenger.setMockMethodCallHandler(wires, (_) async => networks);
      messenger.setMockMethodCallHandler(power, (_) async => battery);
      addTearDown(() {
        messenger.setMockMethodCallHandler(wires, null);
        messenger.setMockMethodCallHandler(power, null);
      });
    });

    test('is ready on Wi-Fi, half full or charging, and never while hot, saving power or unreadable', () async {
      Map<String, Object?> state(Map<String, Object?> change) => {...battery as Map<String, Object?>, ...change};
      expect(await AudioResend.wifiAndBattery(), isTrue);
      final full = battery;
      for (final (change, expected) in [
        ({'battery_level': 49}, false),
        ({'battery_level': 5, 'battery_charging': true}, true),
        ({'os_battery_saver': true, 'battery_charging': true}, false),
        ({'thermal_state': 'serious', 'battery_charging': true}, false),
        ({'thermal_state': null}, true),
      ]) {
        battery = state(change);
        expect(await AudioResend.wifiAndBattery(), expected, reason: '$change');
        battery = full;
      }
      battery = null;
      expect(await AudioResend.wifiAndBattery(), isFalse);
      battery = full;
      networks = ['mobile'];
      expect(await AudioResend.wifiAndBattery(), isFalse);
    });
  });

  group('the real ledger', () {
    Wal row(int n, {String owner = _owner, WalStatus status = WalStatus.synced, bool onDeviceOnly = false}) => Wal(
          timerStart: _t0 + n * 60,
          codec: BleAudioCodec.opus,
          seconds: 60,
          totalFrames: 3000,
          status: status,
          storage: WalStorage.disk,
          device: 'omi-1',
          ownerUid: owner,
          filePath: 'audio_omi1_opus_16000_1_fs160_${_t0 + n * 60}.bin',
          capturedOnDeviceOnly: false,
          onDeviceOnly: onDeviceOnly,
          custodyDigest: confirmedDigest(),
          audioEvidence: status == WalStatus.synced ? WalAudioEvidence.serverAudio : null,
          syncedAt: status == WalStatus.synced ? _t0 + n * 60 + 120 : 0,
        );

    test('only this account\'s released copies are offered, from the working set and from older history', () async {
      const channel = MethodChannel('plugins.flutter.io/path_provider');
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (_) async => dir.path);
      WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
      WalFileManager.warmTerminalRows = 5;
      walSqliteStoreOverride = true;
      await WalFileManager.resetIndexStoreForTesting();
      await WalFileManager.init();
      final rows = [
        row(0),
        row(1, owner: 'owner-b'),
        for (var i = 2; i < 30; i++) row(i),
        row(30, status: WalStatus.miss),
        row(31, status: WalStatus.miss, onDeviceOnly: true),
        row(32)..holdForUser = true,
      ];
      withWalSqliteStore(walSqlitePath(dir.path), (s) => s.replaceAll([for (final wal in rows) wal.toJson()]));
      for (final wal in rows) {
        File('${dir.path}/${wal.filePath}').writeAsBytesSync([1, 2, 3]);
      }
      final ledger =
          LocalWalSyncImpl(_Listener(), freeDiskBytes: () async => 64 << 30, periodic: (_, __) => _NoTimer());
      addTearDown(() async {
        await ledger.stop();
        walSqliteStoreOverride = false;
        WalFileManager.warmTerminalRows = walWarmTerminalRows;
        WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
        await WalFileManager.resetIndexStoreForTesting();
        messenger.setMockMethodCallHandler(channel, null);
      });
      ledger.start();
      await ledger.walReady;
      await pumpEventQueue(times: 20);
      expect(ledger.hasColdHistory, isTrue);
      final rowsBefore = jsonEncode([for (final wal in await ledger.getAllWals()) wal.toJson()]);

      final server = _Server([
        [window(0, 0, 180), window(0, 26 * 60, 420)]
      ]);
      final done = Completer<void>(), before = AudioResend.instance;
      addTearDown(() => AudioResend.instance = before);
      AudioResend.instance = _Watched(phone(server), done);
      await WalSyncs(_Listener(), phoneSync: ledger).syncAll();
      await done.future;
      String names(Iterable<int> minutes) => [for (final n in minutes) rows[n].filePath!].join(' ');
      expect(server.uploads, [
        (window(0, 0).$1, names([0, 2, 3])),
        (window(0, 26 * 60).$1, names([25, 26, 27, 28, 29])),
      ]);
      expect(server.requests.last, 'POST audio-resend/0/held {"windows":2,"seconds":360}');
      expect(jsonEncode([for (final wal in await ledger.getAllWals()) wal.toJson()]), rowsBefore);
      expect(rows.every((wal) => File('${dir.path}/${wal.filePath}').existsSync()), isTrue);
    });

    test('audio kept, held or made on the phone is never resendable', () {
      expect(PhoneResendLedger.resendable(row(0), _owner), isTrue);
      expect(PhoneResendLedger.resendable(row(0, status: WalStatus.uploaded), _owner), isTrue);
      for (final wal in [
        row(0, owner: 'owner-b'),
        row(0, status: WalStatus.miss),
        row(0, status: WalStatus.corrupted),
        row(0, onDeviceOnly: true),
        row(0)..holdForUser = true,
        row(0)..capturedOnDeviceOnly = true,
        row(0)..onDeviceConversation = {'id': 'x'},
        row(0)..isSyncing = true,
        row(0)..storage = WalStorage.mem,
        Wal.fromJson({...row(0).toJson(), 'playback_copy': true}),
        row(0)..filePath = null,
        row(0)..filePath = 'audio.m4a',
      ]) {
        expect(PhoneResendLedger.resendable(wal, _owner), isFalse, reason: jsonEncode(wal.toJson()));
      }
    });
  });
}

/// The turn an ordinary upload pass starts, with a way to wait for it.
class _Watched extends Fake implements AudioResend {
  _Watched(this._real, this._done);
  final AudioResend _real;
  final Completer<void> _done;

  @override
  Future<void> run(ResendLedger ledger) => _real.run(ledger).whenComplete(_done.complete);
}

class _OthersLedger implements ResendLedger {
  @override
  Future<List<ResendFile>> copies(String owner, List<({int start, int end})> spans) async =>
      fail('nothing was asked for');
  @override
  void lease(Iterable<String> walIds) => fail('nothing to read');
  @override
  void release(Iterable<String> walIds) => fail('nothing to read');
}
