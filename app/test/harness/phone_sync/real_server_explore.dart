// Sweeps upload trouble against the real API. Not a CI test:
// backend/testing/phone_upload_stack/run.sh --test test/harness/phone_sync/real_server_explore.dart
//
// Two invariants fail a case (invariants.dart). Once an injected answer or random trouble is over, every
// recording must arrive or ask for an action within [healingDays]. In every case, no audio may leave the
// phone without a stored receipt for the same bytes. "life" and "go" cases print what is stuck, because
// their trouble may never end. KNOWN lines are stuck states that main already had (knownStuck).
//
// PHONE_EXPLORE=<text> limits it to cases whose name contains the text. PHONE_EXPLORE_SEED and
// PHONE_EXPLORE_COUNT choose the random sequences; a seed alone runs just that one.
// ignore_for_file: avoid_print

import 'dart:io';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import 'invariants.dart';
import 'real_server.dart';

const _pending = '{"code":"record_capture_pending","retry_after_seconds":1800}';
const _json = {'content-type': 'application/json'};

Map<String, Object?> answer(int status, [String body = '{}', Map<String, String> headers = _json]) =>
    {'status': status, 'body': body, 'headers': headers};

/// Answers put in front of the real API while the trouble lasts.
final answers = <String, Map<String, Object?>>{
  '200 empty body': answer(200, ''),
  '200 partial': answer(200, '{"new_memories":[],"updated_memories":[],"failed_segments":1,"total_segments":2}'),
  '202 without job': answer(202, '{"job_id":"","status":"queued","total_files":1,"total_segments":1}'),
  '202 kept_on_device': answer(202, '{"status":"kept_on_device"}'),
  '302': answer(302, '', {'location': '/elsewhere'}),
  '400 generic': answer(400, '{"detail":"bad"}'),
  '400 html': answer(400, '<html>Bad Request</html>'),
  '400 invalid_capture_time': answer(400, '{"code":"invalid_capture_time","detail":"x"}'),
  '400 audio_decode_failed': answer(400, '{"code":"audio_decode_failed","detail":"x"}'),
  '401': answer(401),
  '403 html': answer(403, '<html>Forbidden</html>'),
  '404': answer(404),
  '408': answer(408),
  '409 generic': answer(409, '{"detail":"conflict"}'),
  '409 record_capture_conflict': answer(409, '{"code":"record_capture_conflict"}'),
  '409 record_capture_byok_conflict': answer(409, '{"code":"record_capture_byok_conflict"}'),
  '409 record privacy': answer(409, '{"code":"record_capture_privacy_blocked"}'),
  '409 record privacy account':
      answer(409, '{"code":"record_capture_privacy_blocked"}', {..._json, 'x-omi-sync-disabled': 'account'}),
  '409 in progress no job': answer(409, '{"code":"sync_content_in_progress"}', {..._json, 'retry-after': '60'}),
  '410': answer(410, '{"code":"sync_v1_retired"}'),
  '413 proxy': answer(413, '<html>Too Large</html>'),
  '422 generic': answer(422, '{"detail":[{"msg":"x"}]}'),
  '422 lookback': answer(422, '{"code":"backfill_lookback_exceeded","detail":{"code":"backfill_lookback_exceeded"}}'),
  '425': answer(425),
  '429 plain': answer(429, ''),
  '429 long': answer(429, '{}', {..._json, 'retry-after': '99999999'}),
  '429 fair use': answer(429, '{"detail":{"code":"fair_use_restricted"}}',
      {..._json, 'retry-after': '2592000', 'x-omi-rate-limit-reason': 'fair_use'}),
  '500': answer(500, 'oops'),
  '502 html': answer(502, '<html>Bad Gateway</html>'),
  '503 plain': answer(503, 'no healthy upstream'),
  '503 long retry-after': answer(503, '{}', {..._json, 'retry-after': '99999999'}),
  '503 pending': answer(503, _pending),
  '503 pending daily': answer(503, _pending, {..._json, 'x-omi-record-retry': 'missing-jobs-v1'}),
  '503 dispatch hold': answer(
      503, '{"code":"dispatch_hold"}', {..._json, 'retry-after': '60', 'x-omi-rate-limit-reason': 'dispatch_hold'}),
  '504': answer(504, ''),
};

String job(String status, [String extra = '']) =>
    '{"job_id":"JOB","status":"$status","total_files":1,"total_segments":1$extra}';

/// Answers to the job status read after a real 202.
final polls = <String, Map<String, Object?>>{
  'poll 401': answer(401),
  'poll 403': answer(403),
  'poll 404': answer(404),
  'poll 429': answer(429),
  'poll 500': answer(500, 'x'),
  'poll garbage': answer(200, '<html>'),
  'poll failed': answer(200, job('failed', ',"failed_segments":1,"error":"boom"')),
  'poll failed unknown reason': answer(200, job('failed', ',"failed_segments":1,"reason_code":"new_reason"')),
  'poll failed invalid audio': answer(200, job('failed', ',"failed_segments":1,"reason_code":"sync_invalid_audio"')),
  'poll partial': answer(200, job('partial_failure', ',"failed_segments":1,"successful_segments":0')),
  'poll allowance held': answer(200, job('processing', ',"reason_code":"allowance_held"')),
  'poll kept on device': answer(200, job('kept_on_device')),
  'poll new status': answer(200, job('some_new_status')),
};

/// Days of a healthy server, two passes a day, in which every recording must settle.
const healingDays = 16;

/// One step of a random sequence, then the hours until the next one.
class Trouble {
  Trouble(this.kind, this.arg, this.hours);
  final String kind;
  final Object? arg;
  final int hours;
  @override
  String toString() => '$kind${arg == null ? '' : ' $arg'} +${hours}h';
}

/// The whole sequence for [seed], drawn before anything runs so that a shorter one replays the rest exactly.
(List<Trouble>, bool) plan(int seed) {
  final rng = Random(seed), names = answers.keys.toList();
  final bind = rng.nextBool();
  final steps = [
    for (var i = 0; i < 6; i++)
      switch (rng.nextInt(12)) {
        < 6 => ('answer', names[rng.nextInt(names.length)]),
        6 => ('healthy', null),
        7 => ('clock', rng.nextBool() ? 400 : -400),
        8 => ('sign out and in', null),
        9 => ('device id', 'aaaaaaa${rng.nextInt(9)}'),
        10 => ('pin', rng.nextBool() ? 'go' : 'python'),
        _ => ('offline', null),
      },
  ];
  return (
    [
      for (final (kind, arg) in steps) Trouble(kind, arg, const [1, 6, 25, 73][rng.nextInt(4)])
    ],
    bind
  );
}

void main() {
  final server = RealServer.fromEnvironment();
  final only = Platform.environment['PHONE_EXPLORE'] ?? '';
  final withGo = Platform.environment['OMI_PHONE_STACK_GO'] == '1';
  final rows = <String>[];
  late Directory dir;
  late Phone phone;
  var owner = 0;
  var fuzzed = <Wal>[];

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    dir = await Directory.systemTemp.createTemp('phone_explore_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => call.method == 'getApplicationDocumentsDirectory' ? dir.path : null,
    );
    server!.audit = CustodyAudit();
    phone = Phone(server, dir, 'phone-explore-${owner++}');
    // With --go every case starts as production runs: Go intake open, every owner in its percent.
    if (withGo) {
      await server.control('go_intake', {'open': true, 'percent': 100});
    }
    await phone.install();
  });

  tearDown(() async {
    await server!.edge(null);
    await server.control('settings', {'SYNC_LEDGER_FENCE_MODE': 'active', 'GO_BATCH_SESSION_UID_ALLOWLIST': null});
    expect(await phone.lostAudio(), isEmpty);
    await phone.sync.stop();
    if (dir.existsSync()) dir.deleteSync(recursive: true);
  });

  bool gone(Wal w) => w.status == WalStatus.uploaded || w.status == WalStatus.synced;

  String describe(Wal wal) {
    final w = phone.row(wal);
    return 'status=${w.status.name} retries=${w.retryCount} reason=${w.uploadRejectionReason} job=${w.jobId != null}'
        ' phoneOnly=${w.onDeviceOnly} audio=${phone.hasAudio(wal)}'
        ' parked=${phone.parked(wal)} shown=${w.syncDisplayState.name} can=${w.processing.name}';
  }

  /// Opens the app twice a day for [days] with a healthy server. Null when nothing arrives.
  Future<double?> heal(List<Wal> wals, {int days = healingDays}) async {
    for (var half = 0; half < days * 2; half++) {
      if (half.isEven) await phone.boot();
      await phone.pass();
      if (wals.every((w) => gone(phone.row(w)))) return half / 2;
      server!.advance(const Duration(hours: 12, minutes: 7));
    }
    return null;
  }

  /// What is left for a person to try: Retry on the recording, then "use this month's minutes".
  Future<String> byHand(List<Wal> wals) async {
    final tried = <String>[];
    for (final wal in wals) {
      if (gone(phone.row(wal))) continue;
      SyncRateLimiter.instance.clear();
      await server!.log();
      final row = phone.row(wal)..prepareManualRetry();
      try {
        await phone.sync.syncWal(wal: row);
      } catch (_) {}
      final sent = (await server.log()).where((s) => s.isUpload).toList();
      if (!gone(phone.row(wal))) await phone.sync.releaseKeptAudioForUpload();
      if (!gone(phone.row(wal))) await phone.pass();
      tried.add('${gone(phone.row(wal)) ? 'recovered' : 'NOT recovered'} by hand (${sent.length} sent)');
    }
    return tried.join(' ; ');
  }

  /// Prints a stuck state that main already has.
  bool known(String why, Iterable<Object?> replies) {
    final cause = knownStuck(why, replies: replies);
    if (cause != null) print('KNOWN $cause');
    return cause != null;
  }

  void report(String name, double? days, Iterable<Wal> wals, List<Seen> last) {
    final verdict = days == null ? 'STUCK' : 'ok after ${days}d';
    rows.add('$name | $verdict | ${wals.map(describe).join(' ; ')} | ${last.where((s) => s.isUpload).join(', ')}');
    print('ROW ${rows.last}');
  }

  void probe(String name, Future<void> Function() body) =>
      test(name, body, skip: server == null || !name.contains(only), timeout: const Timeout(Duration(minutes: 30)));

  for (final MapEntry(key: name, value: reply) in answers.entries) {
    for (final hours in [1, 73]) {
      probe('$name for ${hours}h', () async {
        final wals = [await phone.record(), await phone.record(conversationId: 'c-1', session: 's-1')];
        await server!.edge(reply);
        var seen = <Seen>[];
        // Four passes near the start, then one at the end of the trouble.
        for (final gap in [0, 10, 20, 30]) {
          server.advance(Duration(minutes: gap));
          seen = await phone.pass();
        }
        server.advance(Duration(hours: hours));
        await phone.boot();
        seen += await phone.pass();
        await server.edge(null);
        final fresh = await phone.record();
        final all = [...wals, fresh];
        final days = await heal(all);
        report('$name for ${hours}h', days, all, seen);
        final stuck = [for (final wal in all) phone.stuck(wal)].nonNulls.toList();
        if (days == null) print('ROW   $name for ${hours}h: ${await byHand(all)}');
        expect(stuck.where((why) => !known(why, [name])), isEmpty);
      });
    }
  }

  for (final MapEntry(key: name, value: reply) in polls.entries) {
    probe(name, () async {
      final wal = await phone.record();
      await phone.pass();
      var seen = <Seen>[];
      for (var i = 0; i < 8; i++) {
        final job = phone.row(wal).jobId;
        await server!.edge({
          ...reply,
          'on': 'poll',
          'body': (reply['body'] as String).replaceAll('JOB', job ?? 'none'),
        });
        server.advance(const Duration(hours: 7));
        seen = await phone.pass();
      }
      await server!.edge(null);
      final before = describe(wal);
      final fresh = await phone.record();
      final days = await heal([wal, fresh]);
      report('$name (left $before)', days, [wal, fresh], seen);
      final stuck = [phone.stuck(wal), phone.stuck(fresh)].nonNulls.toList();
      if (days == null) print('ROW   $name: ${await byHand([wal, fresh])}');
      expect(stuck.where((why) => !known(why, [name])), isEmpty);
    });
  }

  Map<String, Object?> live(String session, [Map<String, Object?> more = const {}]) => {
        'record_lane_owner': 'batch_live_v1',
        'recording_session_id': session,
        'client_device_id': 'macos_01234567',
        'client_platform': 'macos',
        ...more,
      };

  /// A phone copy of audio that the server's live recording [id] already has a row for.
  Future<Wal> copyOf(String id, String session,
      {Duration endedAgo = const Duration(hours: 2), bool bind = true, Map<String, Object?> fields = const {}}) async {
    final end = nowSeconds - endedAgo.inSeconds;
    await server!.conversation(phone.uid, id, end - 60, end, live(session, fields));
    if (bind) {
      await server.control('bind_session', {'uid': phone.uid, 'recording_session_id': session, 'conversation_id': id});
    }
    return phone.record(endedAgo: endedAgo, conversationId: id, session: session);
  }

  /// One cold start and one pass a day, then the verdict with the last real answers.
  Future<void> settle(String name, List<Wal> wals, {int days = 70}) async {
    var last = <Seen>[];
    double? arrived;
    var uploads = 0;
    for (var day = 0; day < days; day++) {
      await phone.boot();
      final seen = (await phone.pass()).where((s) => s.isUpload).toList();
      uploads += seen.length;
      if (seen.isNotEmpty) last = seen;
      if (wals.every((w) => gone(phone.row(w)))) {
        arrived = day.toDouble();
        break;
      }
      server!.advance(const Duration(hours: 24, minutes: 7));
    }
    report('$name (uploads $uploads)', arrived, wals, last);
    if (arrived == null) print('ROW   $name: ${await byHand(wals)}');
  }

  void life(String name, Future<void> Function() body) => probe('life $name', body);
  Future<void> pin(String engine, int epoch) async {
    // A pinned owner waits only while intake is paused.
    if (withGo) {
      await server!.control('go_intake', {'open': false, 'percent': 100});
    }
    await server!.control('owner_pin', {
      'uid': phone.uid,
      'fields': {'batch_engine': engine, 'batch_engine_epoch': epoch}
    });
  }

  Future<void> account(Map<String, Object?> fields) =>
      server!.control('doc_update', {'path': 'users/${phone.uid}', 'fields': fields});

  /// The trouble [reply] is seen while the phone's clock reads [skew] away from the truth.
  Future<void> skewed(String reply, Duration skew, {bool before = false}) async {
    final wal = await phone.record();
    await server!.edge(answers[reply]!);
    if (before) await phone.pass();
    server.advance(skew);
    await phone.pass();
    server.advance(-skew);
    await server.edge(null);
    await settle('clock off by ${skew.inDays}d at $reply${before ? ' after an earlier one' : ''}', [wal]);
  }

  life('copy, record never got jobs', () async => settle('live copy, record has no jobs', [await copyOf('c', 's')]));
  life('copy, no binding',
      () async => settle('live copy, session binding missing', [await copyOf('c', 's', bind: false)]));
  life('copy after rollover', () async {
    await copyOf('first', 's', endedAgo: const Duration(hours: 5));
    await settle('live copy after a rollover', [
      await copyOf('second', 's', bind: false, fields: {
        'external_data': {'recording_origin_id': 's'}
      })
    ]);
  });
  life('device id changed', () async {
    final wal = await copyOf('c', 's');
    PlatformManager.initializeForLocalHarness(deviceIdHash: 'ffffffff');
    await settle('device id changed', [wal]);
  });
  life(
      'conversation never created',
      () async => settle('conversation never created',
          [await phone.record(endedAgo: const Duration(hours: 2), conversationId: 'nowhere', session: 's')]));
  life('copy, conversation deleted', () async {
    await settle('live conversation deleted', [
      await copyOf('c', 's', fields: {'deleted': true})
    ]);
  });
  life('copy, conversation merged', () async {
    await server!.conversation(phone.uid, 'target', nowSeconds - 9000, nowSeconds - 7000, live('t'));
    await settle('live conversation merged', [
      await copyOf('c', 's', fields: {'deleted': true, 'sync_merged_into': 'target'})
    ]);
  });
  life('ordinary conversation deleted', () async {
    await server!.conversation(phone.uid, 'c', nowSeconds - 9000, nowSeconds - 7000, {'deleted': true});
    await settle('ordinary conversation deleted',
        [await phone.record(endedAgo: const Duration(hours: 2), conversationId: 'c', session: 's')]);
  });
  life('ordinary conversation exists', () async {
    await server!.conversation(phone.uid, 'c', nowSeconds - 9000, nowSeconds - 7000);
    await settle('ordinary conversation exists',
        [await phone.record(endedAgo: const Duration(hours: 2), conversationId: 'c', session: 's')]);
  });
  life('conversation cloud sync off', () async {
    await settle('conversation has cloud sync off', [
      await copyOf('c', 's', fields: {'private_cloud_sync_enabled': false})
    ]);
  });
  life('account cloud sync off then on', () async {
    final copy = await copyOf('c', 's', fields: {
      'uid': phone.uid,
      'record_audio_closed': true,
      'external_data': {'recording_origin_id': 's', 'recording_session_id': 's'}
    });
    await server!.control('doc_update', {
      'path': 'users/${phone.uid}/recording_sessions/s',
      'fields': {'lifecycle_phase': 'completed'}
    });
    await server.conversation(phone.uid, 'd', nowSeconds - 3000, nowSeconds - 60);
    final plain = await phone.record(conversationId: 'd', session: 'd');
    await account({'private_cloud_sync_enabled': false});
    final off = await phone.pass();
    await account({'private_cloud_sync_enabled': true});
    report('  answers while sync was off', null, [copy, plain], off);
    await phone.boot();
    print('ROW   first pass with sync back on: ${await phone.pass()}');
    await settle('account cloud sync off then on', [copy, plain]);
  });
  life('good file beside a refused one', () async {
    final bad = await copyOf('c', 's', bind: false);
    final good = await phone.record(endedAgo: const Duration(hours: 3), conversationId: 'c2', session: 's2');
    await settle('good file beside a refused one', [good]);
    report('  the refused one', null, [bad], const []);
  });
  life('58 days old behind a wait', () async {
    final wal = await phone.record(endedAgo: const Duration(days: 58));
    await server!.edge(answers['503 pending']!);
    for (var i = 0; i < 3; i++) {
      await phone.pass();
      server.advance(const Duration(hours: 25));
    }
    await server.edge(null);
    await settle('58 days old, then three days of waits', [wal]);
  });
  life('go paused', () async {
    await pin('go', 1);
    await settle('owner in Go custody, intake paused', [await phone.record()]);
  });
  life('go paused 40 h then python', () async {
    await pin('go', 1);
    final wal = await phone.record();
    await phone.pass();
    server!.advance(const Duration(hours: 40));
    await phone.pass();
    await pin('python', 2);
    await settle('Go paused 40 h, then Python', [wal]);
  });
  life('handback cannot finish', () async {
    await pin('to_python', 1);
    await settle('owner parked to_python', [await phone.record()]);
  });
  life('go owner, workerd down', () async {
    await server!.control('settings', {'GO_BATCH_SESSION_UID_ALLOWLIST': phone.uid});
    await pin('go', 1);
    await settle('Go owner, Go service unreachable', [await phone.record()]);
  });
  life('python to go mid recording', () async {
    final one = await copyOf('c', 's');
    await phone.pass();
    await pin('go', 1);
    final two = await phone.record(endedAgo: const Duration(minutes: 90), conversationId: 'c', session: 's');
    await settle('copies across a Python to Go switch', [one, two]);
  });
  life('ledger fence 80 h', () async {
    await server!.control('settings', {'SYNC_LEDGER_FENCE_MODE': 'standby'});
    final wal = await phone.record();
    await phone.pass();
    server.advance(const Duration(hours: 80));
    await phone.pass();
    await server.control('settings', {'SYNC_LEDGER_FENCE_MODE': 'active'});
    await settle('ledger fence for 80 h', [wal]);
  });
  life('offline 5 days', () async {
    final wal = await phone.record();
    for (var i = 0; i < 10; i++) {
      phone.offline();
      await phone.pass();
      server!.advance(const Duration(hours: 12));
    }
    await settle('offline 5 days', [wal]);
  });
  for (final reply in [
    '503 pending',
    '409 record_capture_conflict',
    '429 fair use',
    '400 generic',
    '400 invalid_capture_time',
    '422 lookback',
  ]) {
    life('clock ahead $reply', () => skewed(reply, const Duration(days: 365)));
    life('clock behind $reply', () => skewed(reply, const Duration(days: -365)));
    life('clock ahead later $reply', () => skewed(reply, const Duration(days: 365), before: true));
  }
  life('real answer to a clock a year ahead', () async {
    // The phone alone is wrong here: the file name carries the phone's time.
    final wal = await phone.record(endedAgo: const Duration(days: -365));
    await settle('recorded with the clock a year ahead', [wal]);
  });
  life('recorded in 1970', () async {
    final wal = await phone.record(endedAgo: Duration(seconds: nowSeconds - 5000));
    await settle('recorded with the clock in 1970', [wal]);
  });
  life('sign out and back in', () async {
    final uid = phone.uid;
    final wal = await phone.record();
    await phone.signOut();
    await server!.control('user', {'uid': '$uid-other'});
    await phone.boot(as: '$uid-other');
    await phone.pass();
    await phone.signOut();
    await phone.boot(as: uid);
    await settle('sign out, another account, back', [wal]);
  });
  life('sign out after a conflict', () async {
    final uid = phone.uid;
    final wal = await phone.record();
    await server!.edge(answers['409 record privacy']!);
    await phone.pass();
    await phone.signOut();
    await server.edge(null);
    await phone.boot(as: uid);
    await settle('privacy stop, then sign out and in', [wal]);
  });
  life('file missing', () async {
    final wal = await phone.record();
    phone.loseFile(wal);
    await settle('audio file missing', [wal], days: 3);
  });
  life('garbage audio', () async {
    final wal = await phone.record();
    File('${dir.path}/${wal.filePath}').writeAsBytesSync(List.filled(4000, 255));
    await settle('undecodable audio', [wal], days: 20);
  });
  life('empty file', () async {
    final wal = await phone.record();
    File('${dir.path}/${wal.filePath}').writeAsBytesSync(const []);
    await settle('empty file', [wal], days: 20);
  });
  life('truncated file', () async {
    final wal = await phone.record();
    final file = File('${dir.path}/${wal.filePath}');
    file.writeAsBytesSync(file.readAsBytesSync().sublist(0, 50001));
    await settle('file cut mid frame', [wal], days: 20);
  });
  life('custom stt', () async {
    await account({
      'transcription_preferences': {'uses_custom_stt': true}
    });
    await settle('account uses its own transcription', [await phone.record(), await copyOf('c', 's')], days: 10);
  });
  life('fair use restricted', () async {
    await server!.control('doc_update', {
      'path': 'users/${phone.uid}/fair_use_state/current',
      'fields': {
        'stage': 'restrict',
        'restrict_until': {r'$ts': nowSeconds + 40 * 86400}
      }
    });
    await settle('fair use restriction for 40 days', [await phone.record()]);
  });
  life('backlog of conflicts', () async {
    for (var i = 0; i < 40; i++) {
      await copyOf('c$i', 's$i', bind: false, endedAgo: Duration(days: 5, minutes: i));
    }
    final old = await phone.record(endedAgo: const Duration(days: 4));
    double? arrived;
    for (var day = 0; day < 10 && arrived == null; day++) {
      await phone.pass(maxRequests: 10);
      if (gone(phone.row(old))) arrived = day.toDouble();
      server!.advance(const Duration(hours: 25));
      await phone.boot();
    }
    report('40 refused files, 10 uploads a day', arrived, [old], const []);
  });

  for (final reply in ['413 proxy', '400 audio_decode_failed', '400 generic', '200 partial']) {
    life('batch of three, one $reply', () async {
      final wals = [for (var i = 0; i < 3; i++) await phone.record(conversationId: 'c', session: 's')];
      await server!.edge(answers[reply]!);
      final seen = await phone.pass(maxRequests: 1);
      await server.edge(null);
      print('ROW   first request carried ${seen.where((s) => s.isUpload).map((s) => s.files.length).toList()} files');
      await settle('batch of three, $reply once', wals, days: 20);
    });
  }
  life('batch of three, one undecodable', () async {
    final wals = [for (var i = 0; i < 3; i++) await phone.record(conversationId: 'c', session: 's')];
    File('${dir.path}/${wals[1].filePath}').writeAsBytesSync(List.filled(4000, 255));
    await settle('batch of three, one undecodable', wals, days: 20);
  });
  for (final fields in [
    {'deleted': true},
    {'deleted': true, 'sync_merged_into': 'target'},
  ]) {
    life('changed between two files ${fields.length}', () async {
      await server!.conversation(phone.uid, 'target', nowSeconds - 9000, nowSeconds - 7000);
      await server.conversation(phone.uid, 'c', nowSeconds - 3000, nowSeconds - 60);
      final one = await phone.record(conversationId: 'c', session: 's');
      await phone.pass();
      await server.control('doc_update', {'path': 'users/${phone.uid}/conversations/c', 'fields': fields});
      final two = await phone.record(conversationId: 'c', session: 's');
      await settle('ordinary recording ${fields.length == 1 ? 'deleted' : 'merged'} between two files', [one, two]);
    });
  }

  for (final kind in ['plain', 'live copy', 'plain that once waited for its record']) {
    life('phone knows it is out of minutes, $kind', () async {
      // The app's own check, before any request: a fresh subscription read said 0 cloud seconds left.
      PhoneFirst.update(active: true, capable: true);
      addTearDown(PhoneFirst.debugReset);
      final wal = kind == 'live copy'
          ? await phone.record(endedAgo: const Duration(minutes: 5), conversationId: 'c', session: 's')
          : await phone.record();
      if (kind == 'live copy') {
        await server!.conversation(phone.uid, 'c', nowSeconds - 3000, nowSeconds - 60);
      } else if (kind != 'plain') {
        await server!.edge(answers['503 pending']!);
        await phone.pass();
        await server.edge(null);
        server.advance(const Duration(hours: 2));
      }
      await PhoneFirst.recordAllowance(
          owner: PhoneFirst.captureAllowanceOwner()!, freeOutOfMinutes: true, at: DateTime.now());
      await phone.pass();
      print('ROW   kept: ${describe(wal)}');
      await settle('phone knows it is out of minutes, $kind', [wal]);
    });
  }

  life('answer lost', () async {
    final wal = await phone.record();
    await phone.pass();
    phone.row(wal)
      ..status = WalStatus.miss
      ..jobId = null;
    await settle('the 202 was lost and the file is sent again', [wal]);
  });
  life('job lost on the server', () async {
    final wal = await phone.record();
    await phone.pass();
    for (final table in ['jobs', 'intakes']) {
      final path = 'batch_pipeline_dev_$table';
      for (final id in await server!.control('docs', {'path': path}) as List) {
        await server.control('doc_delete', {'path': '$path/$id'});
      }
    }
    for (var i = 0; i < 4; i++) {
      server!.advance(const Duration(hours: 1));
      await phone.pass();
    }
    final after = describe(wal);
    await phone.boot();
    await settle('job rows gone, content receipt left ($after)', [wal]);
    print('ROW   polls ${await phone.pass()}');
  });
  for (final earlier in ['job failed for good', 'old engine left it unfinished']) {
    life('sent again, $earlier', () async {
      // Start on Python: this is audio from before the owner moved to Go.
      if (withGo) {
        await server!.control('go_intake', {'open': false, 'percent': 0});
      }
      final wal = await phone.record();
      await phone.pass();
      final changed = earlier == 'job failed for good'
          ? await server!.control('jobs', {
              'uid': phone.uid,
              'fields': {'state': 'quarantined'}
            })
          : await server!.control('content', {
              'uid': phone.uid,
              'fields': {'status': 'retryable'},
              'drop': ['dispatch_protocol', 'engine']
            });
      if (withGo) {
        await server.control('go_intake', {'open': true, 'percent': 100});
      }
      if (earlier != 'job failed for good') {
        // The phone hears that the job failed, so it sends the file again.
        await server.edge({
          ...answer(200, job('failed', ',"failed_segments":1').replaceAll('JOB', phone.row(wal).jobId!)),
          'on': 'poll',
        });
        server.advance(const Duration(hours: 1));
        print('ROW   heard it failed: ${await phone.pass()} ${describe(wal)}');
        await server.edge(null);
      }
      final log = <String>[];
      for (var day = 0; day < 30; day++) {
        await phone.boot();
        final seen = await phone.pass();
        if (day < 3 || day == 29) log.add('day $day ${seen.join(', ')} -> ${describe(wal)}');
        server.advance(const Duration(hours: 24, minutes: 7));
      }
      print('ROW   $changed rows changed; ${log.join('; ')}');
      await settle('sent again after $earlier', [wal], days: 5);
    });
  }
  life('job rows stay gone', () async {
    final wal = await phone.record();
    await phone.pass();
    final path = '${withGo ? 'batch_pipeline_prod' : 'batch_pipeline_dev'}_jobs';
    if (!withGo) {
      for (final table in [path, 'batch_pipeline_dev_intakes']) {
        for (final id in await server!.control('docs', {'path': table}) as List) {
          await server.control('doc_delete', {'path': '$table/$id'});
        }
      }
    }
    var sent = 0;
    for (var day = 0; day < 30; day++) {
      await phone.boot();
      sent += (await phone.pass()).where((s) => s.isUpload).length;
      server!.advance(const Duration(hours: 24, minutes: 7));
    }
    report('job rows gone for 30 days ($sent uploads)', null, [wal], const []);
  });
  life('signed out while the server has it', () async {
    final uid = phone.uid;
    final wal = await phone.record();
    await phone.pass();
    await phone.signOut();
    await phone.boot(as: uid);
    await settle('signed out while the server has it', [wal]);
  });
  life('long waits then out of minutes', () async {
    final wal = await phone.record();
    await server!.edge(answers['503 pending daily']!);
    for (var i = 0; i < 8; i++) {
      await phone.pass();
      server.advance(const Duration(hours: 25));
      await phone.boot();
    }
    await server.edge(answers['202 kept_on_device']!);
    await phone.pass();
    await server.edge(null);
    await settle('a week of record waits, then out of minutes', [wal]);
  });
  life('job answer then out of minutes', () async {
    final wal = await copyOf('c', 's', endedAgo: const Duration(minutes: 5));
    await server!.edge(answers['202 kept_on_device']!);
    await phone.pass();
    await server.edge(null);
    await settle('live copy, then out of minutes', [wal]);
  });

  // Random trouble, one seed per sequence. Every step ends with one pass, a wait and a restart.
  Future<void> play(String uid, List<Trouble> steps, {required bool bind}) async {
    await server!.edge(null);
    await server.control('user', {'uid': uid});
    server.audit = CustodyAudit();
    phone = Phone(server, dir, uid);
    PlatformManager.initializeForLocalHarness(deviceIdHash: '01234567');
    await phone.boot(as: uid);
    fuzzed = [await phone.record(), await copyOf('c', 's', bind: bind)];
    for (final (i, step) in steps.indexed) {
      switch (step.kind) {
        case 'answer':
          await server.edge(answers[step.arg]!);
        case 'healthy':
          await server.edge(null);
        case 'clock':
          final skew = Duration(days: step.arg as int);
          server.advance(skew);
          await phone.pass();
          server.advance(-skew);
        case 'sign out and in':
          await phone.signOut();
          await phone.boot(as: uid);
        case 'device id':
          PlatformManager.initializeForLocalHarness(deviceIdHash: step.arg as String);
        case 'pin':
          await pin(step.arg as String, i + 1);
        case 'offline':
          phone.offline();
      }
      await phone.pass();
      server.advance(Duration(hours: step.hours));
      await phone.boot();
    }
    await server.edge(null);
    await pin('python', 99);
    await heal(fuzzed, days: healingDays);
  }

  /// What is wrong now, without anything that differs between two runs of one cause.
  Future<Set<String>> broken() async => {
        for (final wal in fuzzed)
          if (phone.stuck(wal) case final why?) '${wal == fuzzed.first ? 'plain' : 'live copy'} $why',
        if ((await phone.lostAudio()).isNotEmpty) 'audio deleted without a stored receipt',
      };

  probe('fuzz', () async {
    final env = Platform.environment;
    final seed = int.tryParse(env['PHONE_EXPLORE_SEED'] ?? '');
    final first = seed ?? 1, count = int.tryParse(env['PHONE_EXPLORE_COUNT'] ?? '') ?? (seed == null ? 200 : 1);
    final failures = <String, List<int>>{}, causes = <String, String>{}, excused = <String, Set<int>>{};
    var replay = 0;
    for (var seed = first; seed < first + count; seed++) {
      final (steps, bind) = plan(seed);
      await play('phone-fuzz-$seed', steps, bind: bind);
      for (final why in await broken()) {
        final cause = knownStuck(why, replies: steps.map((s) => s.arg));
        if (cause != null) {
          (excused[cause] ??= {}).add(seed);
          continue;
        }
        final seeds = failures.putIfAbsent(why, () => [])..add(seed);
        if (seeds.length > 1) continue;
        final least = await shrink(steps, (fewer) async {
          await play('phone-fuzz-$seed-${replay++}', fewer, bind: bind);
          return (await broken()).contains(why);
        });
        causes[why] = least.isEmpty ? 'no trouble at all' : least.join(', ');
        print('FAIL seed=$seed bind=$bind $why <- ${causes[why]}');
      }
    }
    final summary = [
      for (final MapEntry(key: why, value: seeds) in failures.entries)
        '$why | seeds ${seeds.join(',')} | least: ${causes[why]}',
    ];
    excused.forEach((cause, seeds) => print('KNOWN $cause | seeds ${seeds.join(',')}'));
    print('FUZZ $count sequences from seed $first, ${failures.length} broken invariants');
    expect(summary, isEmpty, reason: 'rerun one with PHONE_EXPLORE=fuzz PHONE_EXPLORE_SEED=<seed>');
  });

  // ---- With --go: the real Go session service behind the API.
  Future<void> intake(bool open, num percent) => server!.control('go_intake', {'open': open, 'percent': percent});
  void go(String name, Future<void> Function() body) {
    if (withGo) probe('go $name', body);
  }

  Future<String> custody(Wal wal) async => '${await server!.control('owner', {'uid': phone.uid})}'
      ' job=${phone.row(wal).jobId?.substring(0, 6)} intake=${await server.control('intake_counts')}';

  go('first upload enrolls the owner', () async {
    await intake(true, 100);
    final wal = await phone.record();
    await settle('Go: first upload', [wal], days: 3);
    print('ROW   custody ${await custody(wal)}');
    server!.advance(const Duration(hours: 1));
    print('ROW   polls ${await phone.pass()} ${describe(wal)}');
  });
  go('same audio again', () async {
    await intake(true, 100);
    final wal = await phone.record();
    await phone.pass();
    final row = phone.row(wal);
    row.status = WalStatus.miss; // The phone never saw the 202.
    row.jobId = null;
    await settle('Go: the answer was lost and the file is sent again', [wal], days: 5);
  });
  go('switch between two files', () async {
    await intake(false, 0);
    final one = await copyOf('c', 's', endedAgo: const Duration(minutes: 20));
    await phone.pass();
    print('ROW   before ${await custody(one)}');
    await intake(true, 100);
    final plain = await phone.record();
    await phone.pass();
    final two = await phone.record(endedAgo: const Duration(minutes: 15), conversationId: 'c', session: 's');
    await settle('Go: Python to Go between two files of a recording', [one, two, plain]);
    print('ROW   after ${await custody(two)}');
  });
  go('ordinary switch between two files', () async {
    await intake(false, 0);
    await server!.conversation(phone.uid, 'c', nowSeconds - 3000, nowSeconds - 60);
    final one = await phone.record(conversationId: 'c', session: 's');
    await phone.pass();
    await intake(true, 100);
    final two = await phone.record(conversationId: 'c', session: 's');
    await settle('Go: ordinary recording, Python to Go between files', [one, two]);
    print('ROW   after ${await custody(one)} ${await custody(two)}');
  });
  go('paused 73 h then opened', () async {
    await intake(true, 100);
    await phone.record();
    await phone.pass();
    await intake(false, 100);
    final wal = await phone.record();
    await phone.pass();
    server!.advance(const Duration(hours: 73));
    await phone.boot();
    await phone.pass();
    await intake(true, 100);
    await settle('Go: intake paused 73 h, then opened', [wal]);
  });
  go('percent to zero', () async {
    await intake(true, 100);
    await phone.record();
    await phone.pass();
    await intake(true, 0);
    final wal = await phone.record();
    await settle('Go: percent set to 0 for an enrolled owner', [wal]);
  });
  go('handback with work unfinished', () async {
    await intake(true, 100);
    await phone.record();
    await phone.pass();
    await server!.control('owner_pin', {
      'uid': phone.uid,
      'fields': {'batch_engine': 'to_python'}
    });
    final wal = await phone.record();
    await settle('Go: handed back while Go still has unfinished work', [wal]);
    print('ROW   custody ${await custody(wal)}');
  });
  go('live copy, no jobs', () async {
    await intake(true, 100);
    await phone.record();
    await phone.pass();
    await settle('Go: live copy, record has no jobs', [await copyOf('c', 's')]);
  });
  go('conversation deleted', () async {
    await intake(true, 100);
    await server!.conversation(phone.uid, 'c', nowSeconds - 9000, nowSeconds - 7000, {'deleted': true});
    await settle('Go: ordinary conversation deleted',
        [await phone.record(endedAgo: const Duration(hours: 2), conversationId: 'c', session: 's')]);
  });
  go('58 days old', () async {
    await intake(true, 100);
    await settle('Go: 58 days old', [await phone.record(endedAgo: const Duration(days: 58))]);
  });

  tearDownAll(() {
    final out = Platform.environment['PHONE_EXPLORE_OUT'];
    if (out != null) File(out).writeAsStringSync('${rows.join('\n')}\n');
  });
}
