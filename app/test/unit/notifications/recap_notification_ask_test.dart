// When Home asks for notifications in context: after a daily recap exists, while notifications are
// off, once per account; never when they are already on; a failed check stays armed.

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/services/notifications/recap_notification_ask.dart';
import 'package:omi/ui/ui.dart';

import '../../helpers/daily_summary_fixtures.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late OmiPermissionStatus status;
  late DailySummary? latest;
  late bool fail;

  RecapNotificationAsk ask() => RecapNotificationAsk(
        notificationStatus: () async {
          if (fail) throw Exception('offline');
          return status;
        },
        latestRecap: () async {
          if (fail) throw Exception('offline');
          return latest;
        },
      );

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'user-1';
    status = OmiPermissionStatus.askable;
    latest = sampleRecap();
    fail = false;
  });

  test('asks once a recap exists and notifications are off', () async {
    final check = await ask().check();
    expect(check?.recap.id, 's1');
    expect(check?.status, OmiPermissionStatus.askable);
  });

  test('no recap yet: nothing to show, and it stays armed', () async {
    latest = null;
    final gate = ask();
    expect(await gate.check(), isNull);
    expect(gate.isDone, isFalse);
    latest = sampleRecap();
    expect(await gate.check(), isNotNull);
  });

  test('notifications already on: never asks this account again', () async {
    status = OmiPermissionStatus.granted;
    final gate = ask();
    expect(await gate.check(), isNull);
    expect(gate.isDone, isTrue);
    status = OmiPermissionStatus.askable;
    expect(await gate.check(), isNull);
  });

  test('blocked notifications still get the ask, pointed at Settings', () async {
    status = OmiPermissionStatus.blocked;
    expect((await ask().check())?.status, OmiPermissionStatus.blocked);
  });

  test('a failed check stays armed', () async {
    fail = true;
    final gate = ask();
    expect(await gate.check(), isNull);
    expect(gate.isDone, isFalse);
    fail = false;
    expect(await gate.check(), isNotNull);
  });

  test('once asked, done for this account only', () async {
    final gate = ask()..markDone();
    expect(await gate.check(), isNull);
    SharedPreferencesUtil().uid = 'user-2';
    expect(await gate.check(), isNotNull);
  });
}
