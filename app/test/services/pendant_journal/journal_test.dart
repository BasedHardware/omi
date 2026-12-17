import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:sqlite3/sqlite3.dart';
import 'package:omi/services/pendant_journal/leaf.dart';
import 'package:omi/services/pendant_journal/store.dart';
import 'package:omi/services/pendant_journal/transport.dart';

final key = (owner: 'synthetic-owner', device: 'ab' * 32, epoch: 'cd' * 16, generation: 1);
const packet = [0xf8, 0xff, 0xfe];

Map<String, dynamic> reply(Map request, List<String> states) => {
      ...request,
      'leaves': [
        for (final (i, row) in (request['leaves'] as List).indexed) {...row as Map, 'state': states[i]}
      ],
    };

void main() {
  late Directory dir;
  late PendantJournalStore store;
  setUp(() {
    dir = Directory.systemTemp.createTempSync('omi-journal-');
    store = PendantJournalStore.open('${dir.path}/audio.sqlite');
  });
  tearDown(() {
    store.dispose();
    dir.deleteSync(recursive: true);
  });
  test('BLE wrap and fragmented originals survive restart with exactly one unproven tail', () {
    final source = store.start(key);
    expect(store.append(source, 65534, 0, [0xf8, ...List.filled(16, 0xff)]), isTrue);
    expect(store.append(source, 65535, 1, [0xfe]), isTrue);
    expect(store.append(source, 0, 0, [0xf8, ...List.filled(17, 0)]), isTrue);
    store.dispose();
    store = PendantJournalStore.open('${dir.path}/audio.sqlite');
    final leaf = store.nextPage(key.owner, 1, live: false).single;
    expect(leaf.count, 1);
    expect(leaf.body.last, 0xfe);
    expect(store.pendingFrames(key.owner), 2);
    expect(() => store.start(key), throwsA(anything));
    expect(store.append(source, 1, 0, packet), isFalse);
    store.markStored([leaf]);
    expect(store.pendingFrames(key.owner), 1);
    expect(store.nextPage(key.owner, 1, live: true), isEmpty);
  });
  test('one invalid receipt cannot store a prefix, sparse repair only sends missing leaves', () async {
    final source = store.start(key);
    for (var i = 0; i < 100; i++) {
      expect(store.append(source, i, 0, packet), isTrue);
    }
    store.endAt(source, 99);
    final leaves = store.nextPage(key.owner, 1, live: false);
    expect(leaves.map((l) => l.count), [50, 50]);
    final req = envelope(leaves);
    final wrong = reply(req, ['stored', 'stored']);
    wrong['leaves'][1]['sha256'] = '00' * 32;
    await expectLater(
        sendJournalPage(store, leaves, send: (_, __) async => wrong, authorized: () => true, socket: true),
        throwsFormatException);
    expect(store.pendingFrames(key.owner), 100);
    final operations = <String>[];
    await sendJournalPage(store, leaves,
        send: (request, stream) async {
          operations.add(request['operation']);
          if (request['operation'] == 'offer') return reply(request, ['stored', 'missing']);
          expect(request['leaves'].length, 1);
          expect(request['leaves'].first['start'], 50);
          return reply(request, ['stored']);
        },
        authorized: () => true,
        socket: false);
    expect(operations, ['offer', 'put']);
    expect(store.pendingFrames(key.owner), 0);
  });
  test('owner switch between offer and commit parks original, explicit erase is isolated', () async {
    final a = store.start(key);
    final other = (owner: 'other', device: key.device, epoch: key.epoch, generation: 1);
    final b = store.start(other);
    store.append(a, 0, 0, packet);
    store.append(b, 0, 0, packet);
    store.endAt(a, 0);
    final leaves = store.nextPage(key.owner, 1, live: false);
    var current = true;
    await sendJournalPage(store, leaves,
        send: (r, _) async {
          current = false;
          return reply(r, ['stored']);
        },
        authorized: () => current,
        socket: true);
    expect(store.pendingFrames(key.owner), 1);
    store.erase(key.owner, pendingOnly: false);
    expect(store.pendingFrames(key.owner), 0);
    expect(store.pendingFrames(other.owner), 1);
    expect(() => store.start(key), throwsStateError);
  });
  test('restart discovers an End even when every data receipt was committed', () {
    final source = store.start(key);
    store.append(source, 4, 0, packet);
    store.endAt(source, 4);
    store.markStored(store.nextPage(key.owner, 1, live: false));
    store.dispose();
    store = PendantJournalStore.open('${dir.path}/audio.sqlite');
    expect(store.pendingFrames(key.owner), 0);
    expect(store.hasReplayWork('other'), isFalse);
    expect(store.hasReplayWork(key.owner), isTrue);
    final end = store.nextEnd(key.owner, 1)!;
    store.endStored(key.owner, end, {...end});
    expect(store.hasReplayWork(key.owner), isFalse);
  });
  test('End waits for a short Opus fragment and the next epoch starts at ordinal zero', () {
    final source = store.start(key, fragmentFloor: 94);
    expect(store.append(source, 9, 0, [0xf8, ...List.filled(93, 0xff)]), isTrue);
    expect(store.nextEnd(key.owner, key.generation), isNull);
    expect(store.append(source, 10, 1, List.filled(66, 0xfe)), isTrue);
    expect(store.endAt(source, 10), isTrue);
    final firstEnd = store.nextEnd(key.owner, key.generation)!;
    expect(firstEnd, containsPair('end', 1));
    expect(store.nextPage(key.owner, key.generation, live: false).single.count, 1);
    expect(store.append(source, 11, 0, packet), isFalse);

    final nextKey = (owner: key.owner, device: key.device, epoch: 'ef' * 16, generation: key.generation);
    final nextSource = store.start(nextKey, fragmentFloor: 94);
    expect(store.append(nextSource, 11, 0, packet), isTrue);
    expect(store.endAt(nextSource, 11), isTrue);
    store.endStored(key.owner, firstEnd, {...firstEnd});
    final nextEnd = store.nextEnd(key.owner, key.generation)!;
    expect(nextEnd, containsPair('epoch', nextKey.epoch));
    expect(nextEnd, containsPair('end', 1));
  });
  // Fix check on f44dfc49 (F2): at MTU 512 a 120-byte frame is one notification
  // at or above the 94-byte floor, so only the pendant marker proves its end.
  test('the End marker records the End of a large single-notification frame', () {
    final source = store.start(key, fragmentFloor: 94);
    final frame = [0xf8, ...List.filled(119, 1)];
    expect(store.append(source, 6, 0, frame), isTrue);
    expect(store.append(source, 7, 0, frame), isTrue);
    expect(store.endAt(source, 7), isTrue);
    expect(store.nextEnd(key.owner, key.generation), containsPair('end', 2));
    expect(store.nextPage(key.owner, key.generation, live: false).single.count, 2);
  });
  test('gaps keep ambiguous original without promising a completed frame', () {
    final source = store.start(key);
    expect(store.append(source, 1, 0, [0xf8, ...List.filled(17, 0)]), isTrue);
    expect(store.append(source, 3, 0, packet), isFalse);
    expect(store.nextPage(key.owner, 1, live: true), isEmpty);
    expect(store.pendingFrames(key.owner), 1);
  });
  test('full database rolls back failing packet and preserves committed packets', () {
    final tiny = PendantJournalStore.open('${dir.path}/tiny', maxPages: 12);
    try {
      final source = tiny.start(key);
      final large = [0xf8, ...List.filled(1200, 1)];
      var n = 0;
      expect(() {
        for (; n < 100; n++) {
          tiny.append(source, n, 0, large);
        }
      }, throwsA(anything));
      expect(n, greaterThan(0));
      expect(tiny.pendingFrames(key.owner), n);
    } finally {
      tiny.dispose();
    }
  });
  test('at capacity a new epoch declines while STORED originals stay on disk', () {
    final path = '${dir.path}/retention.sqlite';
    final limited = PendantJournalStore.open(path, maxPages: 32);
    final src = limited.start(key);
    final payload = [0xf8, ...List.filled(1200, 1)];
    var n = 0;
    while (limited.hasWriterCapacity) {
      expect(limited.append(src, n++, 0, payload), isTrue);
    }
    limited.closeSource(src);
    limited.markStored(limited.nextPage(key.owner, 1, live: false));
    expect(limited.pendingFrames(key.owner), 1); // The last long packet has no witnessed boundary.
    expect(
        () => limited.start((owner: key.owner, device: key.device, epoch: '12' * 16, generation: 1)), throwsStateError);
    limited.dispose();
    final db = sqlite3.open(path);
    try {
      final rows = db.select('SELECT packet FROM frames WHERE stored=1');
      expect(rows.length, n - 1);
      expect(rows.first['packet'], payload);
    } finally {
      db.dispose();
    }
  });
  test(
      'the receiver can withdraw enrollment independently of a transient transport outage',
      () => HttpOverrides.runWithHttpOverrides(() async {
            final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
            var status = HttpStatus.serviceUnavailable;
            server.listen((request) async {
              await request.drain<void>();
              request.response.statusCode = status;
              await request.response.close();
            });
            try {
              final transport =
                  JournalTransport(Uri.parse('http://127.0.0.1:${server.port}/intake'), () async => 'test', () => true);
              await expectLater(transport.call({}, false), throwsA(isA<HttpException>()));
              status = HttpStatus.notFound;
              await expectLater(transport.call({}, false), throwsA(isA<JournalAdmissionRefused>()));
            } finally {
              await server.close(force: true);
            }
          }, _LoopbackHttp()));
  final url = Platform.environment['OMI_JOURNAL_REHEARSAL'];
  test('server branch receives socket Put then replays HTTP Offer after lost reply', () async {
    final endpoint = Uri.parse(url!);
    expect(endpoint.host, '127.0.0.1');
    final adapter = JournalTransport(endpoint, () async => 'synthetic', () => true);
    final source = store.start(key);
    for (var i = 0; i < 50; i++) {
      store.append(source, i, 0, packet);
    }
    store.endAt(source, 49);
    final leaves = store.nextPage(key.owner, 1, live: true);
    final put = envelope(leaves, put: true);
    expect(receiptStates(leaves, put, await adapter.call(put, true)), ['stored']);
    final sent = <String>[];
    await sendJournalPage(store, leaves,
        send: (r, s) {
          sent.add(r['operation']);
          return adapter.call(r, s);
        },
        authorized: () => true,
        socket: false);
    expect(sent, ['offer']);
    expect(store.pendingFrames(key.owner), 0);
    final end = store.nextEnd(key.owner, 1)!;
    store.endStored(key.owner, end, await adapter.call(end, false));
    expect(store.nextEnd(key.owner, 1), isNull);
    // The receipt contains coordinates and hashes only.
    expect(jsonEncode(envelope(leaves)), isNot(contains('body')));
  }, skip: url == null);
}

// The test binding answers every HttpClient with 400; this case needs a real loopback client.
class _LoopbackHttp extends HttpOverrides {}
