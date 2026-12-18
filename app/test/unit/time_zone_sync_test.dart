import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/time_zone_sync.dart';

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  TimeZoneSync sync(
      {required String zone, required List<String> sent, String uid = 'u1', bool ok = true, bool phone = true}) {
    return TimeZoneSync(
      readZone: () async => zone,
      readUid: () => uid,
      isPhone: () => phone,
      send: (z) async {
        sent.add(z);
        return ok;
      },
    );
  }

  test('sends a changed zone once, then again after travel', () async {
    final sent = <String>[];
    await sync(zone: 'Asia/Ho_Chi_Minh', sent: sent).syncIfChanged();
    await sync(zone: 'Asia/Ho_Chi_Minh', sent: sent).syncIfChanged();
    await sync(zone: 'America/New_York', sent: sent).syncIfChanged();
    expect(sent, ['Asia/Ho_Chi_Minh', 'America/New_York']);
  });

  test('a failed send is retried on the next resume', () async {
    final sent = <String>[];
    await sync(zone: 'America/New_York', sent: sent, ok: false).syncIfChanged();
    await sync(zone: 'America/New_York', sent: sent).syncIfChanged();
    expect(sent, ['America/New_York', 'America/New_York']);
  });

  test('a different account on the same phone syncs its own zone', () async {
    final sent = <String>[];
    await sync(zone: 'America/New_York', sent: sent, uid: 'a').syncIfChanged();
    await sync(zone: 'America/New_York', sent: sent, uid: 'b').syncIfChanged();
    expect(sent, ['America/New_York', 'America/New_York']);
  });

  test('signed out sends nothing', () async {
    final sent = <String>[];
    await sync(zone: 'America/New_York', sent: sent, uid: '').syncIfChanged();
    expect(sent, isEmpty);
  });

  test('a desktop build never writes the zone', () async {
    final sent = <String>[];
    await sync(zone: 'Asia/Ho_Chi_Minh', sent: sent, phone: false).syncIfChanged();
    expect(sent, isEmpty);
  });
}
