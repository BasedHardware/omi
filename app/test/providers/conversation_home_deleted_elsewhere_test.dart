// A conversation deleted on another device (or on the server) leaves Home once a complete read of the range
// it belongs to no longer lists it and the server answers 404 for it: on pull-to-refresh and on the next app
// start. One the server only leaves out of the list, because it cannot read it, stays.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:clock/clock.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversations/home/home_model.dart';
import 'package:omi/providers/conversation_provider.dart';

final newest = DateTime.utc(2026, 11, 18, 12);

ServerConversation row(int i, {String? id, String? admission, ConversationStatus? status}) {
  final start = newest.subtract(Duration(hours: i * 3));
  return ServerConversation(
      id: id ?? 'c$i',
      createdAt: start,
      startedAt: start,
      finishedAt: start.add(const Duration(minutes: 2)),
      structured: Structured('Fixture $i', 'Summary'),
      status: status ?? ConversationStatus.completed,
      transcriptionAdmission: admission);
}

/// The list answer carries the admission, which [ServerConversation.toJson] leaves out.
Map<String, dynamic> wire(ServerConversation c) =>
    {...c.toJson(), if (c.transcriptionAdmission != null) 'transcription_admission': c.transcriptionAdmission};

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  /// The server's conversations, newest first; pages of 50 with the headers production sends.
  late List<ServerConversation> server;

  /// Rows the list leaves out without saying so, with the status a read by id gets.
  late Map<String, int> unlisted;

  /// Reads by id: the rows asked for, how many more get an answer, and the body of a 404.
  late List<String> asked;
  late int answersLeft;
  late Object notFound;

  /// Holds the answers to reads by id back until it completes.
  Completer<void>? held;
  late DateTime now;
  late bool truncated;
  late bool pageHeaders;
  late bool cursors;
  late bool unreadableRow;
  late int status;
  late List<String> requests;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'fixture-home'});
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    truncated = false;
    pageHeaders = true;
    cursors = true;
    unreadableRow = false;
    status = 200;
    requests = [];
    unlisted = {};
    asked = [];
    answersLeft = 1 << 30;
    held = null;
    notFound = {'detail': 'Conversation not found'};
    now = DateTime.utc(2026, 11, 19);
    // The cache is written behind the read; keep that work on this isolate so a pumped queue settles it.
    final encodeThreshold = SharedPreferencesUtil.cachedConversationsBackgroundEncodeThreshold;
    final decodeThreshold = SharedPreferencesUtil.cachedConversationsBackgroundDecodeThreshold;
    SharedPreferencesUtil.cachedConversationsBackgroundEncodeThreshold = 1 << 30;
    SharedPreferencesUtil.cachedConversationsBackgroundDecodeThreshold = 1 << 30;
    addTearDown(() {
      SharedPreferencesUtil.cachedConversationsBackgroundEncodeThreshold = encodeThreshold;
      SharedPreferencesUtil.cachedConversationsBackgroundDecodeThreshold = decodeThreshold;
    });
  });

  ConversationProvider open() {
    final api = ConversationApi(
        baseUrl: 'http://127.0.0.1:1/',
        send: (request) async {
          final uri = Uri.parse(request.url);
          requests.add('${uri.path}?${uri.query}');
          if (uri.pathSegments.last != 'conversations') {
            final id = uri.pathSegments.last;
            asked.add(id);
            expect(uri.queryParameters, {'status_poll': '1'}, reason: 'the read must not start work on the row');
            expect(request.headers, isEmpty, reason: 'the reader did not open it');
            if (answersLeft-- <= 0) throw const SocketException('offline');
            final found = server.where((c) => c.id == id).firstOrNull;
            await held?.future;
            final code = found == null ? 404 : unlisted[id] ?? 200;
            return http.Response(jsonEncode(found == null ? notFound : (code == 200 ? wire(found) : {})), code);
          }
          final query = uri.queryParameters;
          // A cursor names the last row read, so a deletion never moves it; an offset does move.
          final cursor = int.tryParse(query['cursor'] ?? '');
          final listed = server.where((c) => !unlisted.containsKey(c.id));
          final rest = cursor == null
              ? listed.skip(int.parse(query['offset'] ?? '0'))
              : listed.where((c) => c.createdAt.isBefore(row(cursor).createdAt));
          final page = rest.take(50).toList();
          final more = truncated || rest.length > page.length;
          return http.Response(jsonEncode([for (final c in page) wire(c), if (unreadableRow) 'unreadable']), status,
              headers: {
                'x-omi-conversation-page-size': '${page.length}',
                if (pageHeaders) 'x-omi-has-more': '$more',
                if (cursors && more && page.isNotEmpty) 'x-omi-next-cursor': page.last.id.substring(1),
                if (truncated) 'x-omi-list-truncated': 'true',
              });
        });
    final provider = ConversationProvider(
        conversationApi: api, isSignedIn: () => true, dailySummariesChecker: () async => false, foreground: () => true);
    addTearDown(provider.dispose);
    return provider;
  }

  /// What Home does on pull-to-refresh and, after [start], on a cold start.
  Future<void> pull(ConversationProvider p) async {
    await withClock(Clock(() => now), () => p.getInitialConversations(checkDailySummaries: false));
    await pumpEventQueue();
  }

  Future<ConversationProvider> start() async {
    final p = open();
    await p.showCachedConversations();
    await pull(p);
    return p;
  }

  List<String> shown(ConversationProvider p) => [for (final c in p.displayedConversations) c.id];
  void delete(List<int> rows) => server = server.where((c) => !rows.contains(int.parse(c.id.substring(1)))).toList();

  test('between two listed conversations: gone on refresh', () async {
    server = [for (var i = 0; i < 6; i++) row(i)];
    final p = await start();
    delete([1]);
    await pull(p);
    expect(shown(p), ['c0', 'c2', 'c3', 'c4', 'c5']);
    expect(shown(await start()), ['c0', 'c2', 'c3', 'c4', 'c5']);
  });

  test('the oldest ones, on an account with one page: gone on refresh', () async {
    server = [for (var i = 0; i < 6; i++) row(i)];
    final p = await start();
    delete([1, 3, 4, 5]);
    await pull(p);
    expect(shown(p), ['c0', 'c2']);
  });

  test('the oldest ones, on an account with one page: gone on the next start', () async {
    server = [for (var i = 0; i < 6; i++) row(i)];
    await start();
    delete([1, 3, 4, 5]);
    expect(shown(await start()), ['c0', 'c2']);
  });

  test('gone after a return to the app stays gone on the next start', () async {
    server = [for (var i = 0; i < 6; i++) row(i)];
    final p = await start();
    delete([3, 4, 5]);
    await p.forceRefreshConversations();
    await pumpEventQueue();
    expect(shown(p), ['c0', 'c1', 'c2']);
    expect(shown(await start()), ['c0', 'c1', 'c2']);
  });

  test('every conversation: Home is empty', () async {
    server = [for (var i = 0; i < 3; i++) row(i)];
    final p = await start();
    delete([0, 1, 2]);
    await pull(p);
    expect(shown(p), isEmpty);
    expect(shown(await start()), isEmpty);
  });

  test('on a later page: gone once that page is read again, and on the next start', () async {
    server = [for (var i = 0; i < 120; i++) row(i)];
    final p = await start();
    await p.getMoreConversationsFromServer();
    await p.getMoreConversationsFromServer();
    await pull(p);
    expect(shown(p), hasLength(120));

    delete([50, 60, 99, 119]);
    final next = await start();
    expect(shown(next), hasLength(120), reason: 'the first page says nothing about older rows');
    await next.getMoreConversationsFromServer();
    await next.getMoreConversationsFromServer();
    await pumpEventQueue();
    final left = [for (final c in server) c.id];
    expect(shown(next), left);
    expect(shown(await start()), left);
  });

  test('the whole of the last page: gone once its place is read', () async {
    server = [for (var i = 0; i < 53; i++) row(i)];
    final p = await start();
    await p.getMoreConversationsFromServer();
    await pull(p);
    final next = open();
    await next.showCachedConversations();
    await pull(next);
    delete([50, 51, 52]);
    await next.getMoreConversationsFromServer();
    await pumpEventQueue();
    expect(shown(next), [for (var i = 0; i < 50; i++) 'c$i']);
  });

  test('a page read by offset removes nothing: a deletion above it hides a live row', () async {
    cursors = false;
    server = [for (var i = 0; i < 80; i++) row(i)];
    final p = await start();
    await p.getMoreConversationsFromServer();
    await pull(p);
    final next = await start();
    delete([10]);
    asked.clear();
    await next.getMoreConversationsFromServer();
    await pumpEventQueue();
    expect(shown(next), contains('c50'));
    expect(asked, isEmpty);
  });

  group('a read that is not complete removes nothing:', () {
    final all = [for (var i = 0; i < 6; i++) 'c$i'];
    Future<void> check(void Function() answer) async {
      server = [for (var i = 0; i < 6; i++) row(i)];
      final p = await start();
      delete([3, 4, 5]);
      answer();
      await pull(p);
      expect(shown(p), all);
      expect(shown(await start()), all);
      expect(asked, isEmpty);
    }

    test('cut short', () => check(() => truncated = true));
    test('refused', () => check(() => status = 503));
    test('from a server that does not say where the list ends', () => check(() => pageHeaders = false));
  });

  test('an answer with a row this app cannot read still takes the deleted ones off', () async {
    server = [for (var i = 0; i < 6; i++) row(i)];
    final p = await start();
    delete([4, 5]);
    unreadableRow = true;
    await pull(p);
    expect(shown(p), ['c0', 'c1', 'c2', 'c3']);
  });

  group('a conversation the list only leaves out stays, also on the next start:', () {
    for (final code in [200, 402, 403, 500, 503]) {
      test('read by id with $code', () async {
        server = [for (var i = 0; i < 6; i++) row(i)];
        final p = await start();
        unlisted = {'c4': code};
        delete([3, 5]);
        await pull(p);
        expect(shown(p), ['c0', 'c1', 'c2', 'c4']);
        expect(asked, ['c3', 'c4', 'c5']);
        expect(shown(await start()), ['c0', 'c1', 'c2', 'c4']);
      });
    }

    test('on a later page', () async {
      server = [for (var i = 0; i < 80; i++) row(i)];
      final p = await start();
      await p.getMoreConversationsFromServer();
      await pull(p);
      unlisted = {'c60': 503};
      delete([61]);
      final next = await start();
      await next.getMoreConversationsFromServer();
      await pumpEventQueue();
      expect(shown(next), [for (final c in server) c.id]);
      expect(asked, ['c60', 'c61']);
    });

    test('when the list is empty', () async {
      server = [for (var i = 0; i < 4; i++) row(i)];
      final p = await start();
      unlisted = {for (var i = 0; i < 4; i++) 'c$i': 503};
      delete([2]);
      await pull(p);
      expect(shown(p), ['c0', 'c1', 'c3']);
      expect(shown(await start()), ['c0', 'c1', 'c3']);
    });

    test('and is asked for once in ten minutes', () async {
      server = [for (var i = 0; i < 3; i++) row(i)];
      final p = await start();
      unlisted = {'c2': 503};
      await pull(p);
      now = now.add(const Duration(minutes: 9));
      await pull(p);
      expect(asked, ['c2']);
      now = now.add(const Duration(minutes: 1));
      await pull(p);
      expect(asked, ['c2', 'c2']);
      expect(shown(p), ['c0', 'c1', 'c2']);
    });

    test('and does not keep an older deleted one waiting', () async {
      server = [for (var i = 0; i < 14; i++) row(i)];
      final p = await start();
      unlisted = {for (var i = 1; i < 13; i++) 'c$i': 503};
      delete([13]);
      await pull(p);
      expect(shown(p), contains('c13'));
      now = now.add(const Duration(minutes: 11));
      await pull(p);
      expect(shown(p), [for (var i = 0; i < 13; i++) 'c$i']);
      expect(asked.sublist(10), ['c11', 'c12', 'c13', for (var i = 1; i < 8; i++) 'c$i']);
    });
  });

  test('a 404 that is not about the conversation removes nothing', () async {
    server = [for (var i = 0; i < 4; i++) row(i)];
    final p = await start();
    delete([2, 3]);
    for (final body in [
      {'detail': 'Not Found'},
      'no such page'
    ]) {
      notFound = body;
      now = now.add(const Duration(minutes: 10));
      await pull(p);
      expect(shown(p), ['c0', 'c1', 'c2', 'c3']);
    }
    expect(asked, ['c2', 'c3', 'c2', 'c3']);
  });

  group('twelve deleted: the ten newest go at once, the last two on the next refresh', () {
    test('on an account with one page', () async {
      server = [for (var i = 0; i < 20; i++) row(i)];
      final p = await start();
      delete([for (var i = 8; i < 20; i++) i]);
      await pull(p);
      expect(shown(p), [for (var i = 0; i < 8; i++) 'c$i', 'c18', 'c19']);
      expect(asked, [for (var i = 8; i < 18; i++) 'c$i']);
      await pull(p);
      expect(shown(p), [for (var i = 0; i < 8; i++) 'c$i']);
      expect(asked, [for (var i = 8; i < 20; i++) 'c$i']);
      expect(shown(await start()), [for (var i = 0; i < 8; i++) 'c$i']);
    });

    test('on a later page', () async {
      server = [for (var i = 0; i < 80; i++) row(i)];
      final p = await start();
      await p.getMoreConversationsFromServer();
      await pull(p);
      delete([for (var i = 60; i < 72; i++) i]);
      final next = await start();
      await next.getMoreConversationsFromServer();
      await pumpEventQueue();
      expect(shown(next), [for (var i = 0; i < 60; i++) 'c$i', for (var i = 70; i < 80; i++) 'c$i']);
      await pull(next);
      expect(shown(next), [for (final c in server) c.id]);
      expect(asked, [for (var i = 60; i < 72; i++) 'c$i']);
    });

    test('when the list is empty', () async {
      server = [for (var i = 0; i < 12; i++) row(i)];
      final p = await start();
      server = [];
      await pull(p);
      expect(shown(p), ['c10', 'c11']);
      await pull(p);
      expect(shown(p), isEmpty);
      expect(shown(await start()), isEmpty);
    });
  });

  test('the network goes away midway: the confirmed ones go, the rest stay until it is back', () async {
    server = [for (var i = 0; i < 8; i++) row(i)];
    final p = await start();
    delete([2, 3, 4, 5, 6, 7]);
    answersLeft = 3;
    await pull(p);
    expect(shown(p), ['c0', 'c1', 'c5', 'c6', 'c7']);
    expect(asked, ['c2', 'c3', 'c4', 'c5'], reason: 'the first read without an answer ends it');

    answersLeft = 1 << 30;
    await pull(p);
    expect(shown(p), ['c0', 'c1']);
    expect(shown(await start()), ['c0', 'c1']);
  });

  test('the account changes while the server is asked: its answers remove nothing from the next one', () async {
    server = [for (var i = 0; i < 4; i++) row(i)];
    final p = await start();
    delete([2, 3]);
    held = Completer();
    await pull(p);
    expect(asked, ['c2'], reason: 'the first account is waiting for its answer');

    p.clearUserData();
    await SharedPreferencesUtil().saveString('uid', 'fixture-other');
    server = [for (var i = 0; i < 4; i++) row(i)];
    await pull(p);
    expect(shown(p), ['c0', 'c1', 'c2', 'c3']);
    held!.complete();
    await pumpEventQueue();
    expect(shown(p), ['c0', 'c1', 'c2', 'c3']);
    expect(asked, ['c2'], reason: 'nothing more is asked for the first account');
    status = 503;
    expect(shown(await start()), ['c0', 'c1', 'c2', 'c3'], reason: 'the saved list of the second one is untouched');
  });

  group('an empty list removes no conversation that has not answered 404 itself:', () {
    final all = [for (var i = 0; i < 4; i++) 'c$i'];
    Future<void> check(void Function() answer, List<String> asks) async {
      server = [for (var i = 0; i < 4; i++) row(i)];
      final p = await start();
      answer();
      await pull(p);
      expect(shown(p), all);
      expect(asked, asks);
      expect(shown(await start()), all);
    }

    test('the list failed', () => check(() => status = 500, []));
    test('the list was cut short before the first row', () {
      return check(() {
        unlisted = {for (final id in all) id: 200};
        truncated = true;
      }, []);
    });
    test('it left every row out, none can be read', () {
      return check(() => unlisted = {for (final id in all) id: 503}, all);
    });
    test('it is wrong, every row is there', () => check(() => unlisted = {for (final id in all) id: 200}, all));
    test('the rows were read after the last save', () async {
      server = [for (var i = 0; i < 53; i++) row(i)];
      final p = await start();
      await p.getMoreConversationsFromServer();
      unlisted = {for (final c in server) c.id: 503};
      await pull(p);
      expect(shown(p), hasLength(53));
    });
  });

  for (final (view, select) in <(String, void Function(ConversationProvider))>[
    ('folder', (p) => p.selectedFolderId = 'work'),
    ('starred', (p) => p.showStarredOnly = true),
    ('date', (p) => p.selectedStartDate = DateTime(2020)),
  ]) {
    test('an empty $view view never clears the whole list', () async {
      server = [for (var i = 0; i < 6; i++) row(i)];
      final p = await start();
      select(p);
      server = [];
      await pull(p);
      status = 503;
      expect(shown(await start()), [for (var i = 0; i < 6; i++) 'c$i'], reason: 'the saved list is untouched');
    });
  }

  test('restored under a new id: shown once', () async {
    server = [for (var i = 0; i < 6; i++) row(i)];
    final p = await start();
    delete([3, 4, 5]);
    await pull(p);
    server = [...server, row(3, id: 'new3'), row(4, id: 'new4'), row(5, id: 'new5')];
    await pull(p);
    const once = ['c0', 'c1', 'c2', 'new3', 'new4', 'new5'];
    expect(shown(p), once);
    expect(shown(await start()), once);
  });

  test('deleted and restored between two reads: shown once', () async {
    server = [for (var i = 0; i < 3; i++) row(i)];
    await start();
    server = [row(0), row(1), row(2, id: 'new2')];
    expect(shown(await start()), ['c0', 'c1', 'new2']);
  });

  group('a recording only this phone has, not uploaded yet, stays on Home', () {
    final phoneOnly = row(4, id: 'ondevice-4');
    final sending = LocalRecording(
        fileName: 'sending',
        filePath: '/tmp/sending.bin',
        timerStart: newest.millisecondsSinceEpoch ~/ 1000,
        codec: BleAudioCodec.opus,
        frameSize: 160,
        sizeBytes: 4096,
        seconds: 60,
        state: LocalRecordingState.uploading);
    List<String> home(ConversationProvider p) => [
          for (final r in buildHome(HomeInputs(now: newest, listed: p.displayedConversations, saved: [sending])).rows)
            r.key
        ];

    Future<ConversationProvider> withPhoneRow() async {
      final p = await start();
      p.upsertConversation(phoneOnly);
      await pull(p);
      expect(home(p), containsAll(['ondevice-4', 'saved_sending']));
      return p;
    }

    test('after a refresh, and after a restart', () async {
      server = [for (var i = 0; i < 4; i++) row(i)];
      final p = await withPhoneRow();
      delete([2, 3]);
      await pull(p);
      expect(home(p), unorderedEquals(['c0', 'c1', 'ondevice-4', 'saved_sending']));
      expect(home(await start()), unorderedEquals(['c0', 'c1', 'ondevice-4', 'saved_sending']));
      expect(asked, ['c2', 'c3'], reason: 'the server knows nothing about it');
    });

    test('when the server lists nothing', () async {
      server = [for (var i = 0; i < 4; i++) row(i)];
      final p = await withPhoneRow();
      server = [];
      await pull(p);
      expect(home(p), unorderedEquals(['ondevice-4', 'saved_sending']));
      expect(home(await start()), unorderedEquals(['ondevice-4', 'saved_sending']));
      expect(home(await start()), unorderedEquals(['ondevice-4', 'saved_sending']));
      expect(asked, ['c0', 'c1', 'c2', 'c3']);
    });

    test('on the last page', () async {
      server = [for (var i = 0; i < 60; i++) row(i)];
      final p = await start();
      await p.getMoreConversationsFromServer();
      p.upsertConversation(row(55, id: 'ondevice-55'));
      await pull(p);
      delete([54, 55, 56, 59]);
      final next = await start();
      await next.getMoreConversationsFromServer();
      await pumpEventQueue();
      expect(home(next), containsAll(['ondevice-55', 'saved_sending']));
      expect(shown(next), unorderedEquals([for (final c in server) c.id, 'ondevice-55']));
      expect(home(await start()), containsAll(['ondevice-55', 'saved_sending']));
      expect(asked, ['c54', 'c55', 'c56', 'c59']);
    });
  });

  for (final left in ['some rows', 'nothing']) {
    test('held rows and rows being processed stay when the server lists $left', () async {
      server = [
        row(0),
        row(3, id: 'held', admission: 'allowance_held'),
        row(4, id: 'held-pending', admission: 'allowance_held', status: ConversationStatus.processing),
        row(5, id: 'admitted', admission: 'processing'),
        row(6),
      ];
      final p = await start();
      final before = [for (final c in p.conversations) c.id];
      expect(before, containsAll(['held', 'held-pending', 'c6']));
      final kept = [if (left != 'nothing') 'c0', ...before.where((id) => !id.startsWith('c'))];
      server = [if (left != 'nothing') row(0)];
      await pull(p);
      expect([for (final c in p.conversations) c.id], kept);
      expect(asked, isNot(anyElement(anyOf(startsWith('held'), 'admitted'))));
      expect([for (final c in (await start()).conversations) c.id], contains('held'));
    });
  }

  test('a conversation that arrives or changes while the list is read stays', () async {
    server = [for (var i = 0; i < 3; i++) row(i)];
    final p = await start();
    server = [row(2), row(7, id: 'arrived')];
    unlisted = {'c2': 200, 'arrived': 200};
    final reading = pull(p);
    p.upsertConversation(row(7, id: 'arrived'));
    p.upsertConversation(row(2));
    await reading;
    expect(shown(p), ['c2', 'arrived']);
  });

  group('a conversation opened from Home', () {
    Future<ConversationProvider> openRow({required bool inaccessible, int? answer}) async {
      server = [for (var i = 0; i < 80; i++) row(i)];
      final p = await start();
      await p.getMoreConversationsFromServer();
      await pull(p);
      answer == null ? delete([60]) : unlisted = {'c60': answer};
      asked.clear();
      final opened = p.conversations.firstWhere((c) => c.id == 'c60');
      final detail = ConversationDetailProvider(
          fetchConversationResult: (id) async => (item: null, ok: inaccessible, inaccessible: inaccessible))
        ..conversationProvider = p
        ..selectedDate = conversationLocalDayKey(opened.startedAt!)
        ..setCachedConversation(opened);
      addTearDown(detail.dispose);
      await detail.refreshConversation(trackLoad: true);
      await pumpEventQueue();
      expect(asked, [if (inaccessible) 'c60']);
      expect(detail.conversationOrNull?.id, 'c60', reason: 'the open page keeps what it shows');
      return p;
    }

    test('leaves Home when the server says it does not exist, also on the next start', () async {
      final p = await openRow(inaccessible: true);
      expect(shown(p), isNot(contains('c60')));
      expect(shown(p), hasLength(79));
      final next = await start();
      expect(shown(next), isNot(contains('c60')));
      expect(shown(next), hasLength(79));
    });

    test('stays when it is locked by the plan', () async {
      expect(shown(await openRow(inaccessible: true, answer: 402)), contains('c60'));
    });

    test('stays when it could not be read', () async {
      expect(shown(await openRow(inaccessible: false, answer: 503)), contains('c60'));
      expect(shown(await openRow(inaccessible: true, answer: 503)), contains('c60'));
    });
  });
}
