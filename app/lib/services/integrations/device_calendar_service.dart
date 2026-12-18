// Native device calendar sync service over com.omi/device_calendar (EventKit / CalendarContract).
// Owns local selection, content-hash dedupe and throttled foreground upserts to /v1/calendar/meetings.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'package:omi/backend/http/api/calendar_meetings.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/logger.dart';

/// A calendar on this device, as reported by EventKit (iOS) or CalendarContract (Android).
@immutable
class DeviceCalendar {
  const DeviceCalendar({
    required this.id,
    required this.title,
    this.accountName = '',
    this.sourceType = '',
    this.colorHex = '',
    this.isPrimary = false,
    this.kind = 'standard',
  });

  final String id;
  final String title;
  final String accountName;
  final String sourceType;
  final String colorHex;
  final bool isPrimary;

  /// `standard`, `holiday` or `birthday`.
  final String kind;

  /// Holiday and birthday calendars hold no meetings, so first connect leaves them off.
  bool get selectedByDefault => kind == 'standard';

  static DeviceCalendar? fromMap(Object? raw) {
    if (raw is! Map) return null;
    final id = raw['id'];
    if (id is! String || id.isEmpty) return null;
    return DeviceCalendar(
      id: id,
      title: (raw['title'] as Object?)?.toString() ?? '',
      accountName: (raw['accountName'] as Object?)?.toString() ?? '',
      sourceType: (raw['sourceType'] as Object?)?.toString() ?? '',
      colorHex: (raw['colorHex'] as Object?)?.toString() ?? '',
      isPrimary: raw['isPrimary'] == true,
      kind: (raw['kind'] as Object?)?.toString() ?? 'standard',
    );
  }
}

@immutable
class DeviceCalendarParticipant {
  const DeviceCalendarParticipant({this.name, this.email});

  final String? name;
  final String? email;

  Map<String, dynamic> toJson() => {if (name != null) 'name': name, if (email != null) 'email': email};
}

/// One timed occurrence read from a device calendar.
@immutable
class DeviceCalendarEvent {
  const DeviceCalendarEvent({
    required this.calendarEventId,
    required this.calendarId,
    required this.title,
    required this.startTime,
    required this.endTime,
    this.participants = const [],
    this.meetingLink,
    this.platform,
    this.notes,
  });

  /// Longest notes body sent to the server; calendar invites can carry pages of boilerplate.
  static const maxNotesLength = 2000;

  final String calendarEventId;
  final String calendarId;
  final String title;
  final DateTime startTime;
  final DateTime endTime;
  final List<DeviceCalendarParticipant> participants;
  final String? meetingLink;
  final String? platform;
  final String? notes;

  static DeviceCalendarEvent? fromMap(Object? raw) {
    if (raw is! Map) return null;
    final id = raw['calendarEventId'];
    final start = raw['startTime'];
    final end = raw['endTime'];
    if (id is! String || id.isEmpty || start is! num || end is! num || end <= start) return null;

    final participants = <DeviceCalendarParticipant>[];
    final rawParticipants = raw['participants'];
    if (rawParticipants is List) {
      for (final item in rawParticipants) {
        if (item is! Map) continue;
        final name = _nonEmpty(item['name']);
        final email = _nonEmpty(item['email']);
        if (name == null && email == null) continue;
        participants.add(DeviceCalendarParticipant(name: name, email: email));
      }
    }

    final notes = _nonEmpty(raw['notes']);
    final location = _nonEmpty(raw['location']);
    final link = MeetingLink.find([_nonEmpty(raw['meetingLink']), location, notes]);
    return DeviceCalendarEvent(
      calendarEventId: id,
      calendarId: (raw['calendarId'] as Object?)?.toString() ?? '',
      title: (raw['title'] as Object?)?.toString() ?? '',
      startTime: DateTime.fromMillisecondsSinceEpoch(start.toInt(), isUtc: true),
      endTime: DateTime.fromMillisecondsSinceEpoch(end.toInt(), isUtc: true),
      participants: participants,
      meetingLink: link?.url ?? _nonEmpty(raw['meetingLink']),
      platform: _nonEmpty(raw['platform']) ?? link?.platform,
      notes: notes == null || notes.length <= maxNotesLength ? notes : notes.substring(0, maxNotesLength),
    );
  }

  /// Body for `POST /v1/calendar/meetings`.
  Map<String, dynamic> toMeetingPayload(String calendarSource) => {
        'calendar_event_id': calendarEventId,
        'calendar_source': calendarSource,
        'title': title,
        'start_time': startTime.toUtc().toIso8601String(),
        'end_time': endTime.toUtc().toIso8601String(),
        'platform': platform,
        'meeting_link': meetingLink,
        'participants': participants.map((p) => p.toJson()).toList(),
        'notes': notes,
      };

  static String? _nonEmpty(Object? value) {
    if (value == null) return null;
    final text = value.toString().trim();
    return text.isEmpty ? null : text;
  }
}

/// A video-call link found in an event's URL, location or notes.
@immutable
class MeetingLink {
  const MeetingLink(this.url, this.platform);

  final String url;
  final String platform;

  static final _patterns = <(RegExp, String)>[
    (RegExp(r'https://[\w.-]*zoom\.us/(?:j|my|w)/[^\s<>"]+', caseSensitive: false), 'Zoom'),
    (RegExp(r'https://meet\.google\.com/[a-z0-9-]+', caseSensitive: false), 'Google Meet'),
    (RegExp(r'https://teams\.(?:microsoft|live)\.com/[^\s<>"]+', caseSensitive: false), 'Microsoft Teams'),
    (RegExp(r'https://[\w.-]*webex\.com/[^\s<>"]+', caseSensitive: false), 'Webex'),
  ];

  static MeetingLink? find(Iterable<String?> texts) {
    for (final text in texts) {
      if (text == null) continue;
      for (final (pattern, platform) in _patterns) {
        final match = pattern.firstMatch(text);
        if (match != null) return MeetingLink(match.group(0)!, platform);
      }
    }
    return null;
  }
}

enum DeviceCalendarSyncResult { synced, partial, throttled, inFlight, notConnected, noPermission, unavailable, failed }

typedef DeviceCalendarReconciler = Future<bool> Function(Map<String, dynamic> body, {bool Function()? canSend});
typedef DeviceCalendarInvoke = Future<Object?> Function(String method, [Object? arguments]);
typedef DeviceCalendarMeetingPoster = Future<CalendarMeetingPostOutcome> Function(Map<String, dynamic> payload,
    {bool Function()? canSend});

/// Read-only device calendars (EventKit / CalendarContract) synced into `calendar_meetings`,
/// which meeting notes and Omi chat already read.
///
/// Sync never blocks capture: every failure is logged and returned as a result value.
/// Implicit state is keyed explicitly: sync fingerprints and the throttle clock are stored
/// with the owning uid and reset when a different account signs in.
class DeviceCalendarService {
  static const channelName = 'com.omi/device_calendar';
  static const integrationKey = 'device_calendar';
  static const selectedIdsKey = 'device_calendar_selected_ids';
  static const selectionInitializedKey = 'device_calendar_selection_initialized';
  static const syncStateKey = 'device_calendar_sync_state';
  static const syncInterval = Duration(minutes: 15);
  static const maxConcurrentPosts = 3;

  static final DeviceCalendarService _instance = DeviceCalendarService._(
    invoke: _invokeChannel,
    postMeeting: postCalendarMeeting,
    reconcile: reconcileDeviceCalendarMeetings,
    isAvailable: () => Platform.isIOS || Platform.isAndroid,
    calendarSource: () => Platform.isIOS ? 'ios_calendar' : 'android_calendar',
    now: DateTime.now,
  );

  factory DeviceCalendarService() => _instance;

  DeviceCalendarService._({
    required DeviceCalendarInvoke invoke,
    required DeviceCalendarMeetingPoster postMeeting,
    required DeviceCalendarReconciler reconcile,
    required bool Function() isAvailable,
    required String Function() calendarSource,
    required DateTime Function() now,
  })  : _invoke = invoke,
        _postMeeting = postMeeting,
        _reconcile = reconcile,
        _isAvailable = isAvailable,
        _calendarSource = calendarSource,
        _now = now;

  @visibleForTesting
  factory DeviceCalendarService.forTesting({
    required DeviceCalendarInvoke invoke,
    required DeviceCalendarMeetingPoster postMeeting,
    DeviceCalendarReconciler? reconcile,
    bool available = true,
    String calendarSource = 'ios_calendar',
    DateTime Function()? now,
  }) =>
      DeviceCalendarService._(
        invoke: invoke,
        postMeeting: postMeeting,
        reconcile: reconcile ?? (_, {canSend}) async => true,
        isAvailable: () => available,
        calendarSource: () => calendarSource,
        now: now ?? DateTime.now,
      );

  static const _channel = MethodChannel(channelName);
  static Future<Object?> _invokeChannel(String method, [Object? arguments]) =>
      _channel.invokeMethod<Object?>(method, arguments);

  final DeviceCalendarInvoke _invoke;
  final DeviceCalendarMeetingPoster _postMeeting;
  final DeviceCalendarReconciler _reconcile;
  final bool Function() _isAvailable;
  final String Function() _calendarSource;
  final DateTime Function() _now;
  Future<DeviceCalendarSyncResult>? _inFlight;

  bool get isAvailable => _isAvailable();

  /// `calendar_source` for stored meetings.
  String get calendarSource => _calendarSource();

  /// Mirrors the connection flag [IntegrationProvider] persists for this key.
  bool get isConnected => SharedPreferencesUtil().getBool('${integrationKey}_connected');

  Future<bool> hasPermission() async {
    if (!isAvailable) return false;
    try {
      return await _invoke('hasPermission') == true;
    } catch (e) {
      Logger.debug('Device calendar permission check failed: $e');
      return false;
    }
  }

  Future<bool> requestPermission() async {
    if (!isAvailable) return false;
    try {
      return await _invoke('requestPermission') == true;
    } catch (e) {
      Logger.debug('Device calendar permission request failed: $e');
      return false;
    }
  }

  Future<List<DeviceCalendar>> listCalendars() async {
    if (!isAvailable) return const [];
    try {
      final raw = await _invoke('listCalendars');
      if (raw is! List) return const [];
      return raw.map(DeviceCalendar.fromMap).whereType<DeviceCalendar>().toList(growable: false);
    } catch (e) {
      Logger.debug('Device calendar list failed: $e');
      return const [];
    }
  }

  /// Timed, non-cancelled events overlapping [start, end) in [calendarIds].
  Future<List<DeviceCalendarEvent>> getEvents({
    required DateTime start,
    required DateTime end,
    required Iterable<String> calendarIds,
  }) async {
    final ids = calendarIds.toList(growable: false);
    if (!isAvailable || ids.isEmpty || !end.isAfter(start)) return const [];
    final raw = await _invoke('getEvents', {
      'startMs': start.millisecondsSinceEpoch,
      'endMs': end.millisecondsSinceEpoch,
      'calendarIds': ids,
    });
    if (raw is! List) return const [];
    return raw.map(DeviceCalendarEvent.fromMap).whereType<DeviceCalendarEvent>().toList(growable: false);
  }

  /// The saved selection, or null before the first connect chose one.
  Set<String>? get selectedCalendarIds {
    final prefs = SharedPreferencesUtil();
    if (!prefs.getBool(selectionInitializedKey)) return null;
    return prefs.getStringList(selectedIdsKey).toSet();
  }

  Future<void> saveSelectedCalendarIds(Set<String> ids) async {
    final prefs = SharedPreferencesUtil();
    await prefs.saveStringList(selectedIdsKey, ids.toList()..sort());
    await prefs.saveBool(selectionInitializedKey, true);
  }

  /// Every non-holiday, non-birthday calendar; all of them when that filter leaves none.
  static Set<String> defaultSelection(List<DeviceCalendar> calendars) {
    final preferred = calendars.where((c) => c.selectedByDefault).map((c) => c.id).toSet();
    return preferred.isNotEmpty ? preferred : calendars.map((c) => c.id).toSet();
  }

  /// Returns the saved selection, saving [defaultSelection] the first time.
  Future<Set<String>> ensureSelection(List<DeviceCalendar> calendars) async {
    final saved = selectedCalendarIds;
    if (saved != null) return saved;
    final initial = defaultSelection(calendars);
    await saveSelectedCalendarIds(initial);
    return initial;
  }

  /// Forgets the selection and sync history (on disconnect).
  Future<void> clearLocalState() async {
    final prefs = SharedPreferencesUtil();
    await prefs.remove(selectedIdsKey);
    await prefs.remove(selectionInitializedKey);
    await prefs.remove(syncStateKey);
  }

  /// Foreground hook: syncs when connected and the last attempt is older than [syncInterval].
  Future<DeviceCalendarSyncResult> syncIfDue() async {
    if (!isAvailable) return DeviceCalendarSyncResult.unavailable;
    if (!isConnected) return DeviceCalendarSyncResult.notConnected;
    return syncUpcomingMeetingsToBackend();
  }

  /// Upserts events from [pastDays] ago to [futureDays] ahead into `POST /v1/calendar/meetings`.
  ///
  /// Only events whose payload changed since the last successful post are sent, at most
  /// [maxConcurrentPosts] at a time, and at most once per [syncInterval] unless [force].
  Future<DeviceCalendarSyncResult> syncUpcomingMeetingsToBackend({
    int pastDays = 1,
    int futureDays = 14,
    bool force = false,
  }) {
    final running = _inFlight;
    if (running != null) return force ? running : Future.value(DeviceCalendarSyncResult.inFlight);
    final started = _sync(pastDays: pastDays, futureDays: futureDays, force: force);
    _inFlight = started;
    return started.whenComplete(() {
      if (identical(_inFlight, started)) _inFlight = null;
    });
  }

  Future<DeviceCalendarSyncResult> _sync({required int pastDays, required int futureDays, required bool force}) async {
    try {
      if (!isAvailable) return DeviceCalendarSyncResult.unavailable;
      final uid = SharedPreferencesUtil().uid;
      if (uid.isEmpty) return DeviceCalendarSyncResult.notConnected;
      final state = _SyncState.load(uid);
      final now = _now();
      if (!force &&
          state.lastAttemptMs > 0 &&
          now.millisecondsSinceEpoch - state.lastAttemptMs < syncInterval.inMilliseconds) {
        return DeviceCalendarSyncResult.throttled;
      }
      if (!await hasPermission()) return DeviceCalendarSyncResult.noPermission;

      // The throttle clock moves before any network work, so a failing server is not retried on every resume.
      state.lastAttemptMs = now.millisecondsSinceEpoch;
      await state.save();

      final selected = selectedCalendarIds ?? await ensureSelection(await listCalendars());
      final events = await getEvents(
        start: now.subtract(Duration(days: pastDays)),
        end: now.add(Duration(days: futureDays)),
        calendarIds: selected,
      );

      final source = calendarSource;
      final pending = <(String, String, Map<String, dynamic>)>[];
      final liveIds = <String>{};
      for (final event in events) {
        liveIds.add(event.calendarEventId);
        final payload = event.toMeetingPayload(source);
        final fingerprint = sha1.convert(utf8.encode(jsonEncode(payload))).toString();
        if (state.fingerprints[event.calendarEventId] == fingerprint) continue;
        pending.add((event.calendarEventId, fingerprint, payload));
      }
      // Events that left the window no longer need a fingerprint; this keeps the map bounded.
      state.fingerprints.removeWhere((id, _) => !liveIds.contains(id));

      bool isCurrent() => SharedPreferencesUtil().uid == uid;
      var failed = 0;
      var next = 0;
      Future<void> worker() async {
        while (next < pending.length && isCurrent()) {
          final (id, fingerprint, payload) = pending[next++];
          CalendarMeetingPostOutcome outcome;
          try {
            outcome = await _postMeeting(payload, canSend: isCurrent);
          } catch (e) {
            Logger.debug('Device calendar meeting post failed: $e');
            outcome = CalendarMeetingPostOutcome.failed;
          }
          if (outcome == CalendarMeetingPostOutcome.failed) {
            failed++;
          } else {
            state.fingerprints[id] = fingerprint;
          }
        }
      }

      await Future.wait(
        List.generate(
          pending.isEmpty ? 0 : (pending.length < maxConcurrentPosts ? pending.length : maxConcurrentPosts),
          (_) => worker(),
        ),
      );
      if (!isCurrent()) return DeviceCalendarSyncResult.failed;
      // The snapshot is complete for the window, so the server can mark future meetings the
      // device no longer has. Best effort: a failure leaves them until the next sync.
      try {
        await _reconcile({
          'calendar_source': source,
          'window_start': now.toUtc().toIso8601String(),
          'window_end': now.add(Duration(days: futureDays)).toUtc().toIso8601String(),
          'live_event_ids': liveIds.toList(),
        }, canSend: isCurrent);
      } catch (e) {
        Logger.debug('Device calendar reconcile failed: ${e.runtimeType}');
      }
      await state.save();
      if (failed == 0) return DeviceCalendarSyncResult.synced;
      return failed == pending.length ? DeviceCalendarSyncResult.failed : DeviceCalendarSyncResult.partial;
    } catch (e) {
      Logger.debug('Device calendar sync failed: ${e.runtimeType}');
      return DeviceCalendarSyncResult.failed;
    }
  }
}

/// Per-account sync bookkeeping: the throttle clock and a payload fingerprint per event.
class _SyncState {
  _SyncState(this.uid, this.lastAttemptMs, this.fingerprints);

  final String uid;
  int lastAttemptMs;
  final Map<String, String> fingerprints;

  static _SyncState load(String uid) {
    final raw = SharedPreferencesUtil().getString(DeviceCalendarService.syncStateKey);
    if (raw.isNotEmpty) {
      try {
        final decoded = jsonDecode(raw);
        if (decoded is Map && decoded['uid'] == uid) {
          final prints = decoded['fingerprints'];
          return _SyncState(
            uid,
            (decoded['lastAttemptMs'] as num?)?.toInt() ?? 0,
            prints is Map ? prints.map((k, v) => MapEntry(k.toString(), v.toString())) : <String, String>{},
          );
        }
      } catch (_) {
        // A corrupt record only costs one full resend.
      }
    }
    return _SyncState(uid, 0, <String, String>{});
  }

  Future<void> save() => SharedPreferencesUtil().saveString(
        DeviceCalendarService.syncStateKey,
        jsonEncode({'uid': uid, 'lastAttemptMs': lastAttemptMs, 'fingerprints': fingerprints}),
      );
}
