// What Your days reads: recaps and conversation counts from existing endpoints, and the on-demand
// recap write. It reports partial reads instead of passing an incomplete list off as the whole.

import 'package:clock/clock.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/daily_summary_creation.dart';
import 'package:omi/backend/http/api/users.dart' as users_api;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/your_days/your_days_model.dart';

typedef RecapPageLoader = Future<({List<DailySummary> items, bool ok})> Function({int limit, int offset});
typedef RangeConversationsLoader = Future<({List<ServerConversation> items, bool ok, bool truncated})> Function(
    DateTime start, DateTime end);
typedef RecapWriter = Future<ApiResult<DailySummary>> Function(String date);

/// What Your days reads: recaps by date and how many conversations each day had. Every call is one
/// of the app's existing endpoints; tests swap the loaders.
class YourDaysSource {
  YourDaysSource({RecapPageLoader? loadRecaps, RangeConversationsLoader? loadConversations, RecapWriter? writeRecap})
      : _loadRecaps = loadRecaps ?? users_api.getDailySummaries,
        _loadConversations = loadConversations ?? _listConversations,
        writeRecap = writeRecap ?? const DailySummaryCreationApi().create;

  final RecapPageLoader _loadRecaps;
  final RangeConversationsLoader _loadConversations;

  /// Writes (or returns) one day's recap: the shared date-based create endpoint.
  final RecapWriter writeRecap;

  static const int _recapPage = 30;

  /// The month view reads one list call for the whole month; the server caps a page at 1000.
  static const int conversationLimit = 1000;

  /// Recaps are listed newest first (there is no date filter). Pages are read until one reaches back
  /// before [from], within a page budget sized from how far back [from] is.
  final Map<String, DailySummary> _recaps = {};
  int _recapOffset = 0;
  bool _recapsExhausted = false;
  String? _oldestRecapDate;

  /// The page walk in flight: walks run one after another, because each reads and advances the
  /// shared offset across its awaits, and two at once would skip a page.
  Future<void> _recapWalk = Future.value();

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
    final fromKey = recapDateKey(from);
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
        // A first read keeps a recap this page wrote ([remember]); a fresh read takes the server's.
        if (fresh) {
          _recaps[r.date] = r;
        } else {
          _recaps.putIfAbsent(r.date, () => r);
        }
        if (_oldestRecapDate == null || r.date.compareTo(_oldestRecapDate!) < 0) _oldestRecapDate = r.date;
      }
      if (page.items.length < _recapPage) _recapsExhausted = true;
    }
    final complete = _recapsExhausted || (_oldestRecapDate != null && _oldestRecapDate!.compareTo(fromKey) < 0);
    return (byDate: Map<String, DailySummary>.of(_recaps), ok: true, complete: complete);
  }

  /// A recap written or replaced on this page joins what the week shows.
  void remember(DailySummary recap) => _recaps[recap.date] = recap;

  /// A recap deleted elsewhere leaves.
  void forget(String summaryId) => _recaps.removeWhere((_, r) => r.id == summaryId);

  /// Conversations per local day in [range].
  Future<({Map<DateTime, int> counts, bool ok, bool truncated})> countsIn(DayRange range) async {
    final result = await _loadConversations(range.start, range.endInclusive);
    return (counts: conversationCountsByDay(result.items), ok: result.ok, truncated: result.truncated);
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
