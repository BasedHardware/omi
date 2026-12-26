import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/pendant_journal/runtime.dart';
import 'package:omi/services/pendant_journal/store.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_frame_encoder.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../support/capture/capture_replay_world.dart' show ScriptedUploads;
import '../../support/capture/virtual_capture_time.dart' show VirtualClock;
import '../../support/pendant_journal/journal_fixture.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

/// Real loopback connections; the test binding answers every other client with 400.
class _Loopback extends HttpOverrides {
  int clients = 0;
  @override
  HttpClient createHttpClient(SecurityContext? context) {
    clients++;
    return super.createHttpClient(context);
  }
}

void main() {
  late Directory dir;
  late FakeJournalHost host;
  late PendantJournal journal;
  late _Loopback http;
  final controller = Object();

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    dir = Directory.systemTemp.createTempSync('omi-journal-sender-');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => dir.path);
    host = FakeJournalHost(dir.path);
    journal = PendantJournal(host: host);
    http = _Loopback();
  });
  tearDown(() {
    journal.disconnect(controller);
    dir.deleteSync(recursive: true);
  });

  bool keep(int frame, {String owner = 'owner-a', String recording = 'recording', int fragment = 0}) =>
      journal.admits(controller, recording, () => true) &&
      journal.keep(journalSource(owner: owner, recording: recording), frame, journalPacket(frame),
          fragment: fragment, live: true);

  Future<void> record(int first, int end) async {
    await journal.prepare();
    for (var frame = first; frame < end; frame++) {
      expect(keep(frame), isTrue);
      host.clock += 20;
    }
  }

  /// [frames] lost ones between two confirmed seconds, old enough to be sent.
  Future<void> recordGap(int frames) async {
    await record(0, frames + 100);
    journal.receipt(journalEvent([(0, 50)]), 'owner-a');
    journal.receipt(journalEvent([(frames + 50, frames + 100)]), 'owner-a');
    host.clock += 120000;
  }

  Future<T> serve<T>(FutureOr<(int, Object?)> Function(Map<String, dynamic> gap, HttpRequest request) answer,
          Future<T> Function() run) =>
      HttpOverrides.runWithHttpOverrides(() async {
        final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
        host.url = Uri.parse('http://127.0.0.1:${server.port}/v1/sync/audio/journal-gaps');
        server.listen((request) async {
          final gap = jsonDecode(await utf8.decodeStream(request)) as Map<String, dynamic>;
          final (status, body) = await answer(gap, request);
          request.response.statusCode = status;
          request.response.write(jsonEncode(body));
          await request.response.close();
        });
        try {
          return await run();
        } finally {
          await server.close(force: true);
        }
      }, http);

  (int, Object?) stored(Map<String, dynamic> gap, HttpRequest _) {
    final first = gap['first_frame'] as int;
    return (200, journalReceipt([(first, first + (gap['frames'] as List).length)], generation: '${first + 1}'));
  }

  // The cadence starts with the recording, so its endpoint must already be the server's.
  Future<void> sending(FutureOr<(int, Object?)> Function(Map<String, dynamic>, HttpRequest) answer, int frames,
          Future<void> Function() check) =>
      serve(answer, () async {
        await recordGap(frames);
        await journal.drain(); // A round of the running cadence.
        await journal.drain();
        await check();
      });

  test('the pieces of one gap go out once each over one connection', () async {
    final pieces = <(int, int)>[];
    final ports = <int>{};
    final bearers = <String?>{};
    await sending(
        (gap, request) {
          pieces.add((gap['first_frame'], (gap['frames'] as List).length));
          ports.add(request.connectionInfo!.remotePort);
          bearers.add(request.headers.value(HttpHeaders.authorizationHeader));
          return stored(gap, request);
        },
        6500,
        () async {
          expect(pieces, [(50, 3000), (3050, 3000), (6050, 500)]);
          expect(ports, hasLength(1));
          expect(http.clients, 1);
          expect(bearers, {'Bearer token-of-owner-a'});
          expect(await journal.hasReplayWork('owner-a'), isFalse);
          await journal.drain();
          expect(pieces, hasLength(3));
          expect(http.clients, lessThanOrEqualTo(2));
        });
  });

  for (final (name, status, body) in [
    ('busy', 429, {'detail': 'rate_limited'}),
    ('failing', 503, null),
    ('answering with something else', 200, {'type': 'unexpected'}),
  ]) {
    test('a server that is $name leaves the audio and the cut for a later round', () async {
      final attempts = <Object?>[];
      var refuse = true;
      await sending(
          (gap, request) {
            attempts.add((gap['first_frame'], gap['attempt'], (gap['frames'] as List).length));
            return refuse ? (status, body) : stored(gap, request);
          },
          200,
          () async {
            expect(attempts, [(50, 0, 200)], reason: 'one request, then a pause');
            expect(journal.pendingRanges('owner-a'), 1);
            expect(host.wal, isNull);
            refuse = false;
            host.clock += 61000;
            await journal.drain();
            expect(attempts, [(50, 0, 200), (50, 1, 200)]);
            expect(await journal.hasReplayWork('owner-a'), isFalse);
          });
    });
  }

  test('409 partial: only the frames the server lacks are sent again, at the same attempt', () async {
    final asked = <(Object?, Object?, int)>[];
    final neighbours = <String>{};
    await sending(
        (gap, request) async {
          final frames = gap['frames'] as List;
          asked.add((gap['first_frame'], gap['attempt'], frames.length));
          neighbours.add(jsonEncode([gap['before_receipt'], gap['after_receipt']]));
          if (asked.length > 1) return stored(gap, request);
          return (
            409,
            {
              'detail': {
                'status': 'partial',
                'events': [
                  journalReceipt([(100, 200)], generation: '21'),
                  journalReceipt([(500, 600)], generation: '22', wrongShaAt: '550'),
                ],
              },
            },
          );
        },
        1000,
        () async {
          // Frame 550 was named with other bytes, so it counts as missing.
          expect(asked, [(50, 0, 1000), (50, 0, 50), (200, 0, 300), (550, 0, 1), (600, 0, 450)]);
          expect(neighbours, hasLength(1), reason: 'the server derives the time of every piece from the same receipt');
          expect(journal.evidence('owner-a', journalRoot, 0, 0, 1100), isNotNull, reason: 'nothing left the phone');
          expect(await journal.hasReplayWork('owner-a'), isFalse);
        });
  });

  for (final (name, body, offers) in [
    (
      'partial that proves nothing',
      {
        'status': 'partial',
        'events': [
          {'type': 'audio_custody'}
        ]
      },
      2
    ),
    ('pending', {'status': 'pending'}, 2),
    (
      'pending under detail',
      {
        'detail': {'status': 'pending'}
      },
      2
    ),
    ('route_conflict, when two repairs race', {'detail': 'route_conflict'}, 2),
    ('with a word this version does not know', {'detail': 'unverified_neighbour'}, 2),
    (
      'with a status this version does not know',
      {
        'detail': {'status': 'something_new', 'events': []}
      },
      2
    ),
    ('without an object', 'gateway', 2),
    ('frame_conflict', {'detail': 'frame_conflict'}, 1),
    (
      'frame_conflict as an object',
      {
        'detail': {'status': 'frame_conflict'}
      },
      1
    ),
    ('closed', {'status': 'closed'}, 1),
    (
      'closed under detail',
      {
        'detail': {'status': 'closed'}
      },
      1
    ),
  ]) {
    test('409 $name keeps every frame unconfirmed and burns no attempt', () async {
      final attempts = <Object?>[];
      await sending(
          (gap, _) {
            attempts.add(gap['attempt']);
            return (409, body);
          },
          1000,
          () async {
            expect(attempts, [0]);
            host.clock += 61000;
            await journal.drain();
            expect(attempts, List.filled(offers, 0));
            final kept = journal.evidence('owner-a', journalRoot, 0, 50, 1000);
            expect(kept, isNotNull);
            // A receipt that proves them later still counts, so none was marked before.
            final attempted = attempts.length;
            journal.receipt(journalEvent([(50, 1050)]), 'owner-a');
            host.clock += 3600000;
            await journal.drain();
            expect(attempts, hasLength(attempted));
            expect(journal.evidence('owner-a', journalRoot, 0, 50, 1000), kept);
          });
    });
  }

  group('with the phone\'s recordings', () {
    late LocalWalSyncImpl phone;
    late Directory copies;
    late List<List<int>> uploaded;

    setUp(() async {
      uploaded = [];
      final uploads = ScriptedUploads(VirtualClock(DateTime.now()))
        ..onUploadFiles = (files) async => uploaded.addAll([for (final file in files) file.readAsBytesSync()]);
      await WalFileManager.init();
      copies = Directory('${dir.path}/copies')..createSync();
      phone = host.wal = LocalWalSyncImpl(
        _Listener(),
        uploadGate: uploads.buildGate(),
        freeDiskBytes: () async => 50 * 1024 * 1024 * 1024,
        playbackCopyEnabled: () => true,
        playbackCopyPath: (path) async => '${copies.path}/${path!.split('/').last}',
        playbackCopyWrite: (path, bytes) async => File(path).writeAsBytesSync(bytes, mode: FileMode.append),
      );
      phone.start();
      await phone.walReady;
      await phone.onAudioCodecChanged(BleAudioCodec.opusFS320);
      phone.setDeviceInfo('pendant', 'Omi');
    });
    tearDown(() => phone.stop());

    List<Wal> offline() => phone.testWals.where((wal) => !wal.playbackCopy).toList();
    List<Wal> kept() => phone.testWals.where((wal) => wal.playbackCopy).toList();

    /// Every uploaded frame by position, repeats included. The queue sends its newest file first.
    List<List<int>> sentFrames() => framesReceived(uploaded);

    /// Rounds until every answer and hand-over has settled.
    Future<void> settleRounds() async {
      for (var i = 0; i < 3; i++) {
        host.clock += 61000;
        await journal.drain();
      }
    }

    test('409 closed: goes to the ordinary upload once the recording ends, without a receipted frame', () async {
      final offered = <Object?>[];
      await sending(
          (gap, _) {
            offered.add(gap['first_frame']);
            return (409, {'status': 'closed'});
          },
          6000,
          () async {
            await settleRounds();
            expect(offline(), isEmpty, reason: 'the recording still runs');
            journal.disconnect(controller, keepSending: true);
            await settleRounds();
            expect(offered, [50, 3050], reason: 'a closed piece is not offered again');
            expect(
                offline().map((wal) => (
                      wal.ownerUid,
                      wal.recordingSessionId,
                      wal.status,
                      wal.storage,
                      wal.sourceFrameStart,
                      wal.totalFrames,
                    )),
                [
                  ('owner-a', 'recording', WalStatus.miss, WalStorage.disk, 50, 3000),
                  ('owner-a', 'recording', WalStatus.miss, WalStorage.disk, 3050, 3000),
                ]);

            // The queue's own uploader, which posts to /v2/sync-local-files in the app.
            await phone.syncAll();
            expect(sentFrames(), journalAudio(50, 6050));

            // The journal let go of exactly those. The receipted seconds around them never left it.
            expect(journal.evidence('owner-a', journalRoot, 0, 50, 1), isNull);
            expect(journal.evidence('owner-a', journalRoot, 0, 6049, 1), isNull);
            expect(journal.evidence('owner-a', journalRoot, 0, 0, 50), isNotNull);
            expect(journal.evidence('owner-a', journalRoot, 0, 6050, 50), isNotNull);
          });
    });

    test('409 frame_conflict: kept as not stored, then uploaded the ordinary way once the recording ends', () async {
      final attempts = <Object?>[];
      await sending(
          (gap, _) {
            attempts.add(gap['attempt']);
            return (409, {'detail': 'frame_conflict'});
          },
          6000,
          () async {
            await settleRounds();
            await phone.syncAll();
            expect(attempts, [0, 0], reason: 'each piece is offered once');
            expect(uploaded, isEmpty);
            expect(journal.evidence('owner-a', journalRoot, 0, 0, 6100), isNotNull);

            journal.disconnect(controller, keepSending: true);
            await settleRounds();
            await phone.syncAll();
            expect(attempts, [0, 0]);
            expect(sentFrames(), journalAudio(50, 6050));
          });
    });

    test('without gap repair nothing is offered, and the audio goes to the ordinary queue', () async {
      var offers = 0;
      host.repairs = false;
      await sending(
          (_, __) {
            offers++;
            return (503, null);
          },
          6000,
          () async {
            await settleRounds();
            expect(offline(), isEmpty, reason: 'the recording still runs');
            expect(journal.evidence('owner-a', journalRoot, 0, 0, 6100), isNotNull);
            journal.disconnect(controller, keepSending: true);
            await settleRounds();
            expect(offline().map((wal) => (wal.status, wal.storage, wal.sourceFrameStart, wal.totalFrames)),
                [(WalStatus.miss, WalStorage.disk, 50, 3000), (WalStatus.miss, WalStorage.disk, 3050, 3000)]);
            expect(uploaded, isEmpty, reason: 'the queue itself decides when, or waits for a manual sync');
            await phone.syncAll();
            expect(sentFrames(), journalAudio(50, 6050));
            expect(offers, 0);
            expect(await journal.hasReplayWork('owner-a'), isFalse);
          });
    });

    test('audio that was handed over is still proven to the pendant once the journal made room for newer audio',
        () async {
      host.repairs = false;
      await sending((_, __) => (503, null), 200, () async {
        final proof = journal.evidence('owner-a', journalRoot, 0, 50, 200);
        journal.disconnect(controller, keepSending: true);
        await settleRounds();
        final path = '${dir.path}/omi-pendant-v1.sqlite';
        final newer = PendantJournalStore.open(path);
        newer.append(newer.start(journalSource(recording: 'newer', epoch: 1)), 0, 0, journalPacket(0), live: true);
        newer.dispose();
        final full = PendantJournalStore.open(path, maxPages: 1);
        expect(full.makeRoom(), isFalse, reason: 'all that may go is gone, and it is still full');
        expect(full.unsettled('owner-a'), hasLength(1));
        full.dispose();

        expect(journal.evidence('owner-a', journalRoot, 0, 0, 1), isNull, reason: 'the receipted frames went');
        final name = PendantJournal.evidenceName(journalRoot, 0, 50);
        Future<List<List<int>>?> packets(String file) async =>
            framesReceived([File('${dir.path}/$file').readAsBytesSync()]);
        expect(proof, isNotNull);
        expect(await journal.evidenceNamed('owner-a', name, 200, packets), proof);
      });
    });

    test('a gap that was already cut stops being offered when repair is turned off, and is not lost', () async {
      final attempts = <Object?>[];
      await sending(
          (gap, _) {
            attempts.add(gap['attempt']);
            host.repairs = false; // Turned off while the request is on its way.
            return (503, null);
          },
          200,
          () async {
            expect(attempts, [0]);
            journal.disconnect(controller, keepSending: true);
            await settleRounds();
            expect(attempts, [0]);
            expect(journal.pendingRanges('owner-a'), 0);
            expect(offline().map((wal) => (wal.sourceFrameStart, wal.totalFrames)), [(50, 200)]);
          });
    });

    test('while the flag is not known a cut gap waits, then goes out once it is on', () async {
      final offered = <Object?>[];
      await sending(
          (gap, request) {
            offered.add((gap['first_frame'], gap['attempt']));
            if (offered.length > 1) return stored(gap, request);
            host.repairs = null; // As after a cold start.
            return (503, null);
          },
          200,
          () async {
            journal.disconnect(controller, keepSending: true);
            await settleRounds();
            expect(offered, [(50, 0)]);
            expect(offline(), isEmpty);
            expect(await journal.hasReplayWork('owner-a'), isTrue);
            host.repairs = true;
            await journal.drain();
            expect(offered, [(50, 0), (50, 0)]);
            expect(offline(), isEmpty);
            expect(await journal.hasReplayWork('owner-a'), isFalse);
          });
    });

    test('a flag that stays unknown does not hold the audio for good', () async {
      var offers = 0;
      host.repairs = null;
      await sending(
          (_, __) {
            offers++;
            return (503, null);
          },
          200,
          () async {
            journal.disconnect(controller, keepSending: true);
            host.clock += 600000;
            await settleRounds();
            expect(offline().map((wal) => (wal.sourceFrameStart, wal.totalFrames)), [(50, 200)]);
            expect(offers, 0);
          });
    });

    test('a stretch at either end is never offered as a gap, and even one frame reaches the ordinary upload', () async {
      var offers = 0;
      await serve((_, __) {
        offers++;
        return (503, null);
      }, () async {
        await record(0, 300);
        journal.receipt(journalEvent([(100, 299)]), 'owner-a');
        host.clock += 120000;
        await settleRounds();
        expect(offline(), isEmpty, reason: 'the recording still runs');
        journal.disconnect(controller, keepSending: true);
        await settleRounds();
        await phone.syncAll();
        expect(offers, 0);
        expect(sentFrames(), [...journalAudio(0, 100), ...journalAudio(299, 300)]);
        expect(await journal.hasReplayWork('owner-a'), isFalse);
      });
    });

    test('an ended recording does not wait for the one after it', () async {
      await record(0, 100);
      journal.receipt(journalEvent([(50, 100)]), 'owner-a');
      for (var frame = 100; frame < 200; frame++) {
        expect(keep(frame, recording: 'next'), isTrue);
        host.clock += 20;
      }
      journal.receipt(journalEvent([(150, 200)]), 'owner-a');
      host.clock += 120000;
      await settleRounds();
      expect(offline().map((wal) => (wal.recordingSessionId, wal.sourceFrameStart, wal.totalFrames)),
          [('recording', 0, 50)]);
      expect(journal.evidence('owner-a', journalRoot, 0, 50, 150), isNotNull,
          reason: 'one proof may span both recordings');
    });

    test('a gap confirmed late gets its own playback file instead of following later speech', () async {
      await record(0, 1000);
      for (final range in [(0, 50), (60, 150), (50, 60), (150, 1000)]) {
        journal.receipt(journalEvent([range]), 'owner-a');
      }
      await phone.playbackCopyIdle;
      final files = [for (final wal in kept()) File('${copies.path}/${wal.fileBasename}').readAsBytesSync()];
      expect({for (final wal in kept()) wal.fileBasename}, hasLength(files.length));
      for (final file in files) {
        expect(file, encodeWalFrames(framesReceived([file])), reason: 'every file is in the order it was spoken');
      }
      expect(framesReceived(files), journalAudio(0, 1000));
    });

    test('confirmed audio becomes the playback copy of the account that recorded it', () async {
      await record(0, 200);
      journal.receipt(journalEvent([(0, 150)]), 'owner-a');
      await phone.playbackCopyIdle;
      expect((kept().single.ownerUid, kept().single.totalFrames), ('owner-a', 150));
      journal.receipt(journalEvent([(0, 150)]), 'owner-a');
      await phone.playbackCopyIdle;
      expect(kept().single.totalFrames, 150);

      await SharedPreferencesUtil().saveString('uid', 'owner-b');
      journal.receipt(journalEvent([(150, 200)]), 'owner-a');
      await phone.playbackCopyIdle;
      expect(kept().single.totalFrames, 150, reason: 'another account is signed in now');
    });
  });

  test('Auto Sync off means no gap repair, and an unread flag is not an answer', () {
    expect(const PendantJournalHost().repairsGaps(), isNull);
    SharedPreferencesUtil().autoSyncOfflineRecordings = false;
    expect(const PendantJournalHost().repairsGaps(), isFalse);
  });

  test('another account neither reads nor sends what waits here', () async {
    final sent = <String>[];
    await sending(
        (gap, request) {
          sent.add(request.headers.value(HttpHeaders.authorizationHeader)!);
          return (503, null);
        },
        200,
        () async {
          expect(sent, ['Bearer token-of-owner-a']);
          host.signedIn = 'owner-b';
          host.clock += 3600000;
          await journal.drain();
          await journal.recover('owner-b', () => true);
          await journal.recover('owner-a', () => true);
          expect(sent, hasLength(1));
          expect(await journal.hasReplayWork('owner-b'), isFalse);
          expect(journal.evidence('owner-b', journalRoot, 0, 0, 10), isNull);

          await journal.erase('owner-b', accountDeleted: false, authorized: () => true);
          expect(await journal.hasReplayWork('owner-a'), isTrue);
          await journal.erase('owner-a', accountDeleted: false, authorized: () => true);
          expect(await journal.hasReplayWork('owner-a'), isFalse);
        });
  });

  test('a pause during a request sends nothing after it', () async {
    final answer = Completer<void>(), asked = Completer<void>();
    var requests = 0;
    await serve((gap, request) async {
      requests++;
      asked.complete();
      await answer.future;
      return stored(gap, request);
    }, () async {
      await recordGap(6500);
      unawaited(journal.drain());
      await asked.future;
      host.sending = false;
      journal.disconnect(controller);
      answer.complete();
      await journal.drain();
      expect(requests, 1);
      expect(journal.pendingRanges('owner-a'), 3);
    });
  });

  test('a pendant that leaves does not stop what is still to be sent', () async {
    final sent = <Object?>[];
    await serve((gap, request) {
      sent.add(gap['first_frame']);
      return stored(gap, request);
    }, () async {
      await recordGap(200);
      journal.disconnect(controller, keepSending: true);
      await journal.drain();
      await journal.drain();
      expect(sent, [50]);
      expect(await journal.hasReplayWork('owner-a'), isFalse);
    });
  });

  group('a recording', () {
    test('that nothing could send stays with the ordinary copy', () async {
      host.url = null;
      await journal.prepare();
      expect(keep(0), isFalse);
      host.url = Uri.parse('http://127.0.0.1:1/');
      expect(keep(1), isFalse);
      expect(keep(2, recording: 'next'), isTrue);
    });

    test('is enrolled at its first frame and never after it', () async {
      host.flag = false;
      await journal.prepare();
      expect(keep(0), isFalse);
      host.flag = true;
      await journal.prepare();
      expect(keep(1), isFalse);
      expect(keep(2, recording: 'next'), isTrue);
      host.flag = false;
      expect(keep(3, recording: 'next'), isTrue);
      expect(keep(4, recording: 'last'), isFalse);
    });

    test('waits for the cloud setting without losing its enrollment', () async {
      await journal.prepare();
      expect(journal.admits(controller, 'recording', () => null), isFalse);
      expect(keep(0), isTrue);
      expect(journal.admits(controller, 'recording', () => false), isFalse);
      expect(keep(1), isFalse, reason: 'the rest of the recording stays with the ordinary copy');
    });

    test('leaves the journal at the first fragment it cannot prove whole', () async {
      await journal.prepare();
      expect(keep(0), isTrue);
      expect(keep(1, fragment: 1), isFalse);
      expect(keep(2), isFalse);
    });

    test('of a deleted account is refused', () async {
      await record(0, 1);
      await journal.erase('owner-a', accountDeleted: true, authorized: () => true);
      expect(keep(1), isFalse);
    });
  });

  testWidgets('no timer runs while the app is behind', (tester) async {
    await tester.runAsync(journal.prepare);
    expect(keep(0), isTrue);
    for (final state in [AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pumpAndSettle();
    // The binding fails a test that ends with a pending timer, and the recording is still open here.
    addTearDown(() {
      for (final state in [AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]) {
        tester.binding.handleAppLifecycleStateChanged(state);
      }
    });
  });
}
