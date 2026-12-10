import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/calendar_meetings.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/integrations/device_calendar_service.dart';

/// A fake native side: answers the four `com.omi/device_calendar` methods.
class _FakeNative {
  bool permission = true;
  bool grantOnRequest = true;
  List<Map<String, Object?>> calendars = [
    {'id': 'work', 'title': 'Work', 'accountName': 'alex@example.com', 'kind': 'standard', 'isPrimary': true},
    {'id': 'holidays', 'title': 'US Holidays', 'accountName': 'alex@example.com', 'kind': 'holiday'},
    {'id': 'personal', 'title': 'Personal', 'accountName': 'iCloud', 'kind': 'standard'},
  ];
  List<Map<String, Object?>> events = [];
  final List<Map<Object?, Object?>> eventQueries = [];

  Future<Object?> invoke(String method, [Object? arguments]) async {
    switch (method) {
      case 'hasPermission':
        return permission;
      case 'requestPermission':
        permission = permission || grantOnRequest;
        return permission;
      case 'listCalendars':
        return calendars;
      case 'getEvents':
        final args = arguments! as Map<Object?, Object?>;
        eventQueries.add(args);
        final ids = (args['calendarIds']! as List).cast<String>().toSet();
        return events.where((e) => ids.contains(e['calendarId'])).toList();
    }
    throw UnimplementedError(method);
  }
}

/// Records posts and how many ran at once.
class _FakeServer {
  final List<Map<String, dynamic>> posts = [];
  CalendarMeetingPostOutcome Function(Map<String, dynamic> payload) reply = (_) => CalendarMeetingPostOutcome.stored;
  int inFlight = 0;
  int maxInFlight = 0;

  Future<CalendarMeetingPostOutcome> post(Map<String, dynamic> payload, {bool Function()? canSend}) async {
    inFlight++;
    if (inFlight > maxInFlight) maxInFlight = inFlight;
    await Future<void>.delayed(const Duration(milliseconds: 5));
    inFlight--;
    posts.add(payload);
    return reply(payload);
  }

  final List<Map<String, dynamic>> reconciles = [];
  bool reconcileOk = true;

  Future<bool> reconcile(Map<String, dynamic> body, {bool Function()? canSend}) async {
    reconciles.add(body);
    if (!reconcileOk) throw StateError('offline');
    return true;
  }
}

Map<String, Object?> _event(String id, String calendarId, DateTime start, {String title = 'Sync', Object? extra}) => {
      'calendarEventId': id,
      'calendarId': calendarId,
      'title': title,
      'startTime': start.millisecondsSinceEpoch,
      'endTime': start.add(const Duration(minutes: 30)).millisecondsSinceEpoch,
      'participants': [
        {'name': 'Alex Example', 'email': 'alex@example.com'},
        {'name': ''},
      ],
      if (extra is Map<String, Object?>) ...extra,
    };

void main() {
  late _FakeNative native;
  late _FakeServer server;
  late DateTime now;

  DeviceCalendarService service({bool available = true, String source = 'ios_calendar'}) =>
      DeviceCalendarService.forTesting(
        invoke: native.invoke,
        postMeeting: server.post,
        reconcile: server.reconcile,
        available: available,
        calendarSource: source,
        now: () => now,
      );

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'uid-a';
    native = _FakeNative();
    server = _FakeServer();
    now = DateTime.utc(2026, 12, 9, 15);
  });

  group('parsing', () {
    test('calendar maps fall back to safe defaults and drop rows without an id', () {
      final calendar = DeviceCalendar.fromMap({'id': 'c1', 'title': 'Work', 'kind': 'birthday'})!;
      expect(calendar.accountName, '');
      expect(calendar.selectedByDefault, isFalse);
      expect(DeviceCalendar.fromMap({'title': 'No id'}), isNull);
      expect(DeviceCalendar.fromMap('junk'), isNull);
    });

    test('events find meeting links in notes and location, and reject bad times', () {
      final start = DateTime.utc(2026, 12, 10, 9);
      final zoom = DeviceCalendarEvent.fromMap(
        _event('e1', 'work', start, extra: {'notes': 'Join: https://example.zoom.us/j/123456789?pwd=abc thanks'}),
      )!;
      expect(zoom.meetingLink, 'https://example.zoom.us/j/123456789?pwd=abc');
      expect(zoom.platform, 'Zoom');
      expect(zoom.participants.single.email, 'alex@example.com');

      final meet = DeviceCalendarEvent.fromMap(
        _event('e2', 'work', start, extra: {'location': 'https://meet.google.com/abc-defg-hij'}),
      )!;
      expect(meet.platform, 'Google Meet');

      final plain = DeviceCalendarEvent.fromMap(
        _event('e3', 'work', start, extra: {'meetingLink': 'https://example.com/x'}),
      )!;
      expect(plain.meetingLink, 'https://example.com/x');
      expect(plain.platform, isNull);

      expect(
        DeviceCalendarEvent.fromMap({
          'calendarEventId': 'bad',
          'startTime': start.millisecondsSinceEpoch,
          'endTime': start.millisecondsSinceEpoch,
        }),
        isNull,
      );
    });

    test('payload matches the calendar meetings endpoint and caps notes', () {
      final start = DateTime.utc(2026, 12, 10, 9);
      final event = DeviceCalendarEvent.fromMap(_event('e1', 'work', start, extra: {'notes': 'x' * 5000}))!;
      final payload = event.toMeetingPayload('android_calendar');
      expect(payload['calendar_event_id'], 'e1');
      expect(payload['calendar_source'], 'android_calendar');
      expect(payload['start_time'], '2026-12-10T09:00:00.000Z');
      expect(payload['end_time'], '2026-12-10T09:30:00.000Z');
      expect(payload['participants'], [
        {'name': 'Alex Example', 'email': 'alex@example.com'},
      ]);
      expect((payload['notes'] as String).length, DeviceCalendarEvent.maxNotesLength);
    });
  });

  group('selection', () {
    test('first connect selects every calendar except holidays and birthdays', () async {
      final calendars = await service().listCalendars();
      expect(await service().ensureSelection(calendars), {'work', 'personal'});
      expect(SharedPreferencesUtil().getStringList(DeviceCalendarService.selectedIdsKey), ['personal', 'work']);

      // A later pass keeps what the user chose, even an empty choice.
      await service().saveSelectedCalendarIds({});
      expect(await service().ensureSelection(calendars), isEmpty);
    });

    test('falls back to every calendar when only holidays and birthdays exist', () {
      final only = [
        const DeviceCalendar(id: 'h', title: 'Holidays', kind: 'holiday'),
        const DeviceCalendar(id: 'b', title: 'Birthdays', kind: 'birthday'),
      ];
      expect(DeviceCalendarService.defaultSelection(only), {'h', 'b'});
    });
  });

  group('sync', () {
    setUp(() {
      native.events = [
        for (var i = 0; i < 7; i++) _event('w$i', 'work', now.add(Duration(hours: i + 1)), title: 'Work $i'),
        _event('h1', 'holidays', now.add(const Duration(hours: 2)), title: 'Holiday'),
        _event('p1', 'personal', now.add(const Duration(days: 1)), title: 'Dentist'),
      ];
    });

    test('posts selected calendars with bounded concurrency over the default window', () async {
      final result = await service().syncUpcomingMeetingsToBackend();

      expect(result, DeviceCalendarSyncResult.synced);
      expect(server.posts.map((p) => p['calendar_event_id']).toSet(), {'w0', 'w1', 'w2', 'w3', 'w4', 'w5', 'w6', 'p1'});
      expect(server.posts.every((p) => p['calendar_source'] == 'ios_calendar'), isTrue);
      expect(server.maxInFlight, lessThanOrEqualTo(DeviceCalendarService.maxConcurrentPosts));
      final query = native.eventQueries.single;
      expect(query['startMs'], now.subtract(const Duration(days: 1)).millisecondsSinceEpoch);
      expect(query['endMs'], now.add(const Duration(days: 14)).millisecondsSinceEpoch);
    });

    test('throttles foreground syncs and resends only changed events', () async {
      await service().syncUpcomingMeetingsToBackend();
      server.posts.clear();

      now = now.add(const Duration(minutes: 5));
      expect(await service().syncUpcomingMeetingsToBackend(), DeviceCalendarSyncResult.throttled);
      expect(server.posts, isEmpty);

      native.events[0] = _event('w0', 'work', DateTime.utc(2026, 12, 9, 16), title: 'Renamed');
      expect(await service().syncUpcomingMeetingsToBackend(force: true), DeviceCalendarSyncResult.synced);
      expect(server.posts.map((p) => p['title']), ['Renamed']);

      server.posts.clear();
      now = now.add(DeviceCalendarService.syncInterval);
      expect(await service().syncUpcomingMeetingsToBackend(), DeviceCalendarSyncResult.synced);
      expect(server.posts, isEmpty);
    });

    test('a failed post is retried on the next sync; a rejected one is not', () async {
      server.reply = (p) => switch (p['calendar_event_id']) {
            'w0' => CalendarMeetingPostOutcome.failed,
            'w1' => CalendarMeetingPostOutcome.rejected,
            _ => CalendarMeetingPostOutcome.stored,
          };
      expect(await service().syncUpcomingMeetingsToBackend(), DeviceCalendarSyncResult.partial);

      server.posts.clear();
      server.reply = (_) => CalendarMeetingPostOutcome.stored;
      expect(await service().syncUpcomingMeetingsToBackend(force: true), DeviceCalendarSyncResult.synced);
      expect(server.posts.map((p) => p['calendar_event_id']), ['w0']);
    });

    test('sends the complete future snapshot so removed events can be marked', () async {
      await service().syncUpcomingMeetingsToBackend();
      final body = server.reconciles.single;
      expect(body['calendar_source'], 'ios_calendar');
      expect(body['window_start'], now.toUtc().toIso8601String());
      expect(body['window_end'], now.add(const Duration(days: 14)).toUtc().toIso8601String());
      expect((body['live_event_ids'] as List).toSet(), {'w0', 'w1', 'w2', 'w3', 'w4', 'w5', 'w6', 'p1'});

      native.events.removeWhere((e) => e['calendarEventId'] == 'p1');
      server.reconcileOk = false;
      expect(await service().syncUpcomingMeetingsToBackend(force: true), DeviceCalendarSyncResult.synced);
      expect((server.reconciles.last['live_event_ids'] as List).contains('p1'), isFalse);
    });

    test('a different account starts with no fingerprints', () async {
      await service().syncUpcomingMeetingsToBackend();
      server.posts.clear();

      SharedPreferencesUtil().uid = 'uid-b';
      expect(await service().syncUpcomingMeetingsToBackend(), DeviceCalendarSyncResult.synced);
      expect(server.posts, hasLength(8));
    });

    test('fails soft without permission, platform or a signed-in user', () async {
      native.permission = false;
      expect(await service().syncUpcomingMeetingsToBackend(force: true), DeviceCalendarSyncResult.noPermission);
      expect(await service(available: false).syncUpcomingMeetingsToBackend(), DeviceCalendarSyncResult.unavailable);
      native.permission = true;
      SharedPreferencesUtil().uid = '';
      expect(await service().syncUpcomingMeetingsToBackend(force: true), DeviceCalendarSyncResult.notConnected);
      expect(server.posts, isEmpty);
    });

    test('a native failure is reported, never thrown', () async {
      final broken = DeviceCalendarService.forTesting(
        invoke: (method, [arguments]) async {
          if (method == 'getEvents') throw StateError('EventKit unavailable');
          return native.invoke(method, arguments);
        },
        postMeeting: server.post,
        now: () => now,
      );
      expect(await broken.syncUpcomingMeetingsToBackend(), DeviceCalendarSyncResult.failed);
    });

    test('syncIfDue does nothing until the integration is connected', () async {
      expect(await service().syncIfDue(), DeviceCalendarSyncResult.notConnected);
      await SharedPreferencesUtil().saveBool('device_calendar_connected', true);
      expect(await service().syncIfDue(), DeviceCalendarSyncResult.synced);
    });

    test('concurrent foreground calls share one run', () async {
      final svc = service();
      final first = svc.syncUpcomingMeetingsToBackend();
      expect(await svc.syncUpcomingMeetingsToBackend(), DeviceCalendarSyncResult.inFlight);
      expect(await first, DeviceCalendarSyncResult.synced);
      expect(server.posts, hasLength(8));
    });

    test('disconnect clears selection and sync history', () async {
      await service().syncUpcomingMeetingsToBackend();
      await service().clearLocalState();
      expect(service().selectedCalendarIds, isNull);
      server.posts.clear();
      expect(await service().syncUpcomingMeetingsToBackend(force: true), DeviceCalendarSyncResult.synced);
      expect(server.posts, hasLength(8));
    });
  });
}
