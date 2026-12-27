// When Home asks for notifications in context: the first open after a daily recap exists while
// notifications are off, once per account on this install. It replaces the returning-user
// permissions screen, which asked a reinstalling user up front before Omi had shown anything.

import 'package:flutter/foundation.dart';

import 'package:permission_handler/permission_handler.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/logger.dart';

class RecapNotificationAsk {
  RecapNotificationAsk({
    Future<OmiPermissionStatus> Function()? notificationStatus,
    Future<DailySummary?> Function()? latestRecap,
  })  : _notificationStatus = notificationStatus ?? _platformNotificationStatus,
        _latestRecap = latestRecap ?? _loadLatestRecap;

  /// The app-wide gate Home asks.
  static RecapNotificationAsk instance = RecapNotificationAsk();

  static String doneKey(String uid) => 'recapNotificationAsk/v1/done/$uid';

  final Future<OmiPermissionStatus> Function() _notificationStatus;
  final Future<DailySummary?> Function() _latestRecap;
  bool _checking = false;

  String get _uid => SharedPreferencesUtil().uid;

  bool get isDone {
    final uid = _uid;
    return uid.isEmpty || SharedPreferencesUtil().getBool(doneKey(uid));
  }

  /// Asked, or not needed: never ask this account again on this install.
  void markDone() {
    final uid = _uid;
    if (uid.isNotEmpty) SharedPreferencesUtil().saveBool(doneKey(uid), true);
  }

  /// The recap to show with the ask, or null when there is nothing to ask: already asked,
  /// notifications already on (then never again), or no recap yet. A failed check answers null and
  /// keeps the ask armed for the next open.
  Future<RecapNotificationCheck?> check() async {
    if (_checking || isDone) return null;
    _checking = true;
    try {
      final status = await _notificationStatus();
      if (status == OmiPermissionStatus.granted) {
        markDone();
        return null;
      }
      final recap = await _latestRecap();
      if (recap == null) return null;
      return RecapNotificationCheck(recap: recap, status: status);
    } catch (e) {
      Logger.debug('RecapNotificationAsk check failed: $e');
      return null;
    } finally {
      _checking = false;
    }
  }

  static Future<OmiPermissionStatus> _platformNotificationStatus() async =>
      OmiPermissionStatus.fromStatus(await Permission.notification.status);

  static Future<DailySummary?> _loadLatestRecap() async {
    final result = await getDailySummaries(limit: 1, offset: 0);
    if (!result.ok) throw Exception('daily recaps did not load');
    return result.items.firstOrNull;
  }

  @visibleForTesting
  static void resetInstance() => instance = RecapNotificationAsk();
}

/// What the ask shows: the latest recap, and whether the system can still prompt
/// ([OmiPermissionStatus.askable]) or only Settings can turn notifications on.
@immutable
class RecapNotificationCheck {
  const RecapNotificationCheck({required this.recap, required this.status});

  final DailySummary recap;
  final OmiPermissionStatus status;
}
