// What Your days reads: recaps and conversation counts from existing endpoints, and the on-demand
// recap write. It reports partial reads instead of passing an incomplete list off as the whole.
//
// A finished day's count comes from its recap. Conversations are listed only for today and for
// days with no recap, one bounded call per day, never a whole week or month. What was read is
// kept in memory across visits and, slimmed to recap previews and counts, on this phone, so the
// page draws the last answer at once and refreshes behind it.

import 'dart:async';
import 'dart:collection';
import 'dart:convert';

import 'package:clock/clock.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/daily_summary_creation.dart';
import 'package:omi/backend/http/api/users.dart' as users_api;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/your_days/your_days_model.dart';

typedef RecapPageLoader = Future<({List<DailySummary> items, bool ok})> Function({int limit, int offset});
typedef RangeConversationsLoader = Future<({List<ServerConversation> items, bool ok, bool truncated})> Function(
    DateTime start, DateTime end);
typedef RecapWriter = Future<ApiResult<DailySummary>> Function(String date);

/// Where Your days keeps its last answer on this phone: one string per signed-in account.
abstract class YourDaysCacheStore {
  String? read();
  void write(String value);
}

/// In memory only: tests, and a signed-out session.
class MemoryYourDaysCacheStore implements YourDaysCacheStore {
  MemoryYourDaysCacheStore([this.value]);

  String? value;

  @override
  String? read() => value;

  @override
  void write(String value) => this.value = value;
}

class _PreferencesCacheStore implements YourDaysCacheStore {
  _PreferencesCacheStore(this.ownerUid);

  final String ownerUid;

  @override
  String? read() {
    try {
      final value = SharedPreferencesUtil().yourDaysCache(ownerUid);
      return value.isEmpty ? null : value;
    } catch (_) {
      return null;
    }
  }

  @override
  void write(String value) {
    // A cache that fails to save only means the next visit waits for the network.
    unawaited(SharedPreferencesUtil().setYourDaysCache(ownerUid, value).catchError((Object _) => false));
  }
}

/// A day's count from listing its conversations, and when it was read.
class ListedCount {
  const ListedCount(this.count, {required this.readAt, this.truncated = false});

  final int count;
  final DateTime readAt;

  /// The day had more conversations than one list call returns.
  final bool truncated;

  /// Read after the day ended: it no longer changes as the day goes on, so opening the page again
  /// does not list it again (a pull to refresh still does).
  bool settledFor(DateTime day) => !readAt.isBefore(DateTime(day.year, day.month, day.day + 1));
}

/// What the page draws for a run of days, from what is held now.
class YourDaysSnapshot {
  const YourDaysSnapshot({required this.counts, required this.recaps});

  final Map<DateTime, int> counts;
  final Map<String, RecapPreview> recaps;

  /// Something is known about these days, so the page draws them instead of a spinner.
  bool get hasData => counts.isNotEmpty || recaps.isNotEmpty;
}

/// Runs at most [_slots] list calls at once; the page's visible days go before prefetched ones.
class _ListGate {
  _ListGate(this._slots);

  int _slots;
  final Queue<Completer<void>> _urgent = Queue();
  final Queue<Completer<void>> _later = Queue();

  Future<void> acquire({required bool urgent}) {
    if (_slots > 0) {
      _slots--;
      return Future.value();
    }
    final waiter = Completer<void>();
    (urgent ? _urgent : _later).add(waiter);
    return waiter.future;
  }

  void release() {
    if (_urgent.isNotEmpty) {
      _urgent.removeFirst().complete();
    } else if (_later.isNotEmpty) {
      _later.removeFirst().complete();
    } else {
      _slots++;
    }
  }
}

/// What Your days reads: recaps by date and how many conversations each day had. Every call is one
/// of the app's existing endpoints; tests swap the loaders and the store.
class YourDaysSource {
  YourDaysSource({
    RecapPageLoader? loadRecaps,
    RangeConversationsLoader? loadConversations,
    RecapWriter? writeRecap,
    YourDaysCacheStore? store,
    int concurrentLists = 3,
  })  : _loadRecaps = loadRecaps ?? users_api.getDailySummaries,
        _loadConversations = loadConversations ?? _listConversations,
        writeRecap = writeRecap ?? const DailySummaryCreationApi().create,
        _store = store,
        _gate = _ListGate(concurrentLists) {
    _restore();
  }

  /// One source per signed-in account for the app's lifetime, so a second visit draws what the
  /// first one read without waiting on its cache.
  static YourDaysSource forSignedInUser() {
    final uid = SharedPreferencesUtil().uid;
    return _shared.putIfAbsent(uid, () => YourDaysSource(store: uid.isEmpty ? null : _PreferencesCacheStore(uid)));
  }

  static final Map<String, YourDaysSource> _shared = {};

  final RecapPageLoader _loadRecaps;
  final RangeConversationsLoader _loadConversations;
  final YourDaysCacheStore? _store;
  final _ListGate _gate;

  /// Writes (or returns) one day's recap: the shared date-based create endpoint.
  final RecapWriter writeRecap;

  static const int _recapPage = 30;

  /// One list call per day; the server caps a page at 1000.
  static const int conversationLimit = 1000;

  /// The cache keeps this many of the newest days of recap previews and of listed counts.
  static const int cachedDays = 186;

  static const int _cacheVersion = 1;

  /// Recaps are listed newest first (there is no date filter). Pages are read until one reaches back
  /// before [from], within a page budget sized from how far back [from] is.
  final Map<String, DailySummary> _recaps = {};
  int _recapOffset = 0;
  bool _recapsExhausted = false;
  String? _oldestRecapDate;

  /// What the day cards draw: previews of the recaps read this session, and of the ones the cache
  /// kept from earlier visits until a read replaces or drops them.
  final Map<String, RecapPreview> _previews = {};

  /// Days counted by listing their conversations.
  final Map<DateTime, ListedCount> _listed = {};
  // Only a newer success supersedes a count. A failed refresh leaves older reads eligible.
  int _listSequence = 0;
  final _lastSuccessfulList = <DateTime, int>{};
  final Map<DateTime, Future<({bool ok, bool truncated})>> _listing = {};

  /// The page walk in flight: walks run one after another, because each reads and advances the
  /// shared offset across its awaits, and two at once would skip a page.
  Future<void> _recapWalk = Future.value();

  // Walks are serialized, but a day card can finish writing while a page is in flight.
  final Set<String> _writtenDuringWalk = {};

  /// The full recap read this session, for opening it without another fetch. Null when the day
  /// card was drawn from the cache: the recap page then loads it by id.
  DailySummary? recapFor(String date) => _recaps[date];

  /// [fresh] (a pull to refresh) reads the pages again from the newest, so recaps written or
  /// rewritten since the last read replace the ones held here.
  Future<({Map<String, DailySummary> byDate, bool ok, bool complete})> recapsFrom(DateTime from,
      {DateTime? today, bool fresh = false}) {
    final walk = _recapWalk.then((_) => _walkRecaps(from, today: today, fresh: fresh));
    _recapWalk = walk.then((_) {}, onError: (Object _) {});
    return walk;
  }

  Future<({Map<String, DailySummary> byDate, bool ok, bool complete})> _walkRecaps(DateTime from,
      {DateTime? today, bool fresh = false}) async {
    _writtenDuringWalk.clear();
    final fromKey = recapDateKey(from);
    // A walk from the newest page sees every recap down to where it stops: the ones it does not
    // see there were deleted elsewhere.
    final fromNewest = fresh || _recapOffset == 0;
    final seen = <String>{};
    if (fresh) {
      _recapOffset = 0;
      _recapsExhausted = false;
      _oldestRecapDate = null;
    }
    // About one recap a day: enough pages to reach [from], plus one, read at most this call.
    final daysBack = dayOnly(today ?? clock.now()).difference(dayOnly(from)).inDays;
    final budget = (daysBack ~/ _recapPage) + 2;
    var pages = 0;
    while (!_recapsExhausted &&
        pages < budget &&
        (_oldestRecapDate == null || _oldestRecapDate!.compareTo(fromKey) >= 0)) {
      final page = await _loadRecaps(limit: _recapPage, offset: _recapOffset);
      if (!page.ok) return (byDate: Map<String, DailySummary>.of(_recaps), ok: false, complete: false);
      pages++;
      _recapOffset += page.items.length;
      for (final r in page.items) {
        seen.add(r.date);
        // A first read keeps a recap this page wrote ([remember]); a fresh read takes the server's.
        if (fresh && !_writtenDuringWalk.contains(r.date)) {
          _recaps[r.date] = r;
        } else {
          _recaps.putIfAbsent(r.date, () => r);
        }
        _previews[r.date] = RecapPreview.of(_recaps[r.date]!);
        if (_oldestRecapDate == null || r.date.compareTo(_oldestRecapDate!) < 0) _oldestRecapDate = r.date;
      }
      if (page.items.length < _recapPage) _recapsExhausted = true;
    }
    if (fromNewest && pages > 0) {
      seen.addAll(_writtenDuringWalk);
      bool covered(String date) =>
          _recapsExhausted || (_oldestRecapDate != null && date.compareTo(_oldestRecapDate!) >= 0);
      _recaps.removeWhere((date, _) => covered(date) && !seen.contains(date));
      _previews.removeWhere((date, _) => covered(date) && !seen.contains(date));
    }
    final complete = _recapsExhausted || (_oldestRecapDate != null && _oldestRecapDate!.compareTo(fromKey) < 0);
    return (byDate: Map<String, DailySummary>.of(_recaps), ok: true, complete: complete);
  }

  /// A recap written or replaced on this page joins what the week shows.
  void remember(DailySummary recap) {
    _writtenDuringWalk.add(recap.date);
    _recaps[recap.date] = recap;
    _previews[recap.date] = RecapPreview.of(recap);
    _persist();
  }

  /// A recap deleted elsewhere leaves.
  void forget(String summaryId) {
    _recaps.removeWhere((_, r) => r.id == summaryId);
    _previews.removeWhere((_, r) => r.id == summaryId);
    _persist();
  }

  /// What is held for [range] now: a finished day with a recap counts what the recap counted;
  /// today and days without one count what listing them found.
  YourDaysSnapshot snapshot(DayRange range, {DateTime? today}) {
    final now = dayOnly(today ?? clock.now());
    final counts = <DateTime, int>{};
    final recaps = <String, RecapPreview>{};
    for (final day in daysUpTo(range, now)) {
      final key = recapDateKey(day);
      final preview = _previews[key];
      if (preview != null) recaps[key] = preview;
      final listed = _listed[day];
      if (preview != null && (day != now || listed == null)) {
        counts[day] = preview.conversations;
      } else if (listed != null) {
        counts[day] = listed.count;
      }
    }
    return YourDaysSnapshot(counts: counts, recaps: recaps);
  }

  /// Reads [range] again: its recaps, then a list call for today and for each finished day with no
  /// recap, newest first. A settled day already counted is not listed again unless [fresh] (a pull
  /// to refresh). [prefetch] reads go after the visible days' list calls. Failed reads keep what was
  /// held.
  Future<({bool ok, bool partial})> refresh(DayRange range,
      {DateTime? today, bool fresh = false, bool prefetch = false}) async {
    final now = dayOnly(today ?? clock.now());
    final recaps = await recapsFrom(range.start, today: now, fresh: fresh);
    final toList = <DateTime>[];
    for (final day in daysUpTo(range, now)) {
      if (day == now) {
        toList.add(day);
        continue;
      }
      if (_previews.containsKey(recapDateKey(day))) continue;
      // Without the recaps, every day would look recap-less: list none of them rather than a month.
      if (!recaps.ok) continue;
      final held = _listed[day];
      if (!fresh && held != null && held.settledFor(day)) continue;
      toList.add(day);
    }
    final reads = await Future.wait([for (final day in toList) _listDay(day, urgent: !prefetch, fresh: fresh)]);
    _persist();
    var truncated = !recaps.complete;
    for (final day in daysUpTo(range, now)) {
      if (_listed[day]?.truncated == true && (day == now || !_previews.containsKey(recapDateKey(day)))) {
        truncated = true;
      }
    }
    return (ok: recaps.ok && reads.every((r) => r.ok), partial: truncated);
  }

  Future<({bool ok, bool truncated})> _listDay(DateTime day, {required bool urgent, required bool fresh}) {
    final running = _listing[day];
    if (running != null && !fresh) return running;
    final sequence = ++_listSequence;
    final read = () async {
      await _gate.acquire(urgent: urgent);
      try {
        final range = DayRange.single(day);
        final result = await _loadConversations(range.start, range.endInclusive);
        if (result.ok && sequence > (_lastSuccessfulList[day] ?? 0)) {
          _lastSuccessfulList[day] = sequence;
          _listed[day] =
              ListedCount(countConversations(result.items), readAt: clock.now(), truncated: result.truncated);
        }
        return (ok: result.ok, truncated: result.truncated);
      } catch (_) {
        return (ok: false, truncated: false);
      } finally {
        _gate.release();
      }
    }();
    _listing[day] = read;
    unawaited(read.whenComplete(() {
      if (identical(_listing[day], read)) _listing.remove(day);
    }));
    return read;
  }

  void _restore() {
    final raw = _store?.read();
    if (raw == null) return;
    try {
      final json = jsonDecode(raw);
      if (json is! Map || json['v'] != _cacheVersion) return;
      final recaps = json['recaps'];
      if (recaps is Map) {
        for (final MapEntry(:key, :value) in recaps.entries) {
          if (key is! String) continue;
          final preview = RecapPreview.fromJson(key, value);
          if (preview != null) _previews[key] = preview;
        }
      }
      final counts = json['counts'];
      if (counts is Map) {
        for (final MapEntry(:key, :value) in counts.entries) {
          final day = key is String ? DateTime.tryParse(key) : null;
          if (day == null || value is! Map) continue;
          final n = value['n'];
          final at = value['at'] is String ? DateTime.tryParse(value['at'] as String) : null;
          if (n is! int || n < 0 || at == null) continue;
          _listed[dayOnly(day)] = ListedCount(n, readAt: at, truncated: value['tr'] == true);
        }
      }
    } catch (_) {
      // A cache this version cannot read is ignored; the next read rewrites it.
      _previews.clear();
      _listed.clear();
    }
  }

  void _persist() {
    final store = _store;
    if (store == null) return;
    final recapDates = _previews.keys.toList()..sort((a, b) => b.compareTo(a));
    final countDays = _listed.keys.toList()..sort((a, b) => b.compareTo(a));
    store.write(jsonEncode({
      'v': _cacheVersion,
      'recaps': {
        for (final date in recapDates.take(cachedDays)) date: _previews[date]!.toJson(),
      },
      'counts': {
        for (final day in countDays.take(cachedDays))
          recapDateKey(day): {
            'n': _listed[day]!.count,
            'at': _listed[day]!.readAt.toUtc().toIso8601String(),
            if (_listed[day]!.truncated) 'tr': true,
          },
      },
    }));
  }

  static Future<({List<ServerConversation> items, bool ok, bool truncated})> _listConversations(
      DateTime start, DateTime end) async {
    final result = await ConversationApi(baseUrl: Env.apiBaseUrl ?? '')
        .list(limit: conversationLimit, startDate: start, endDate: end);
    return switch (result) {
      ApiSuccess(:final data, :final truncated, :final rejectedRows) => (
          items: data,
          ok: true,
          truncated: truncated || rejectedRows > 0 || data.length >= conversationLimit,
        ),
      ApiFailure() => (items: <ServerConversation>[], ok: false, truncated: false),
    };
  }
}
