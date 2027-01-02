import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/audio_backlog.dart';
import 'package:omi/services/wals/custody_shadow.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart' show CustodyShadowReport;
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:shared_preferences/shared_preferences.dart';

CustodyShadowReport _report(int remaining) => (
      remaining: remaining,
      checked: 4,
      mismatched: 0,
      unsafeReleases: 0,
      pairs: const {},
      legacyPhoneSeconds: 120,
      backlog: AudioBacklog.project(seconds: const {}, ranges: const [], pairedDevices: const {'d'}, now: 0),
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late List<({bool? on, bool read, bool take})> passes;
  late List<RegisteredEvent> events;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    passes = [];
    events = [];
  });

  Future<void> run(List<CustodyShadowReport?> reports, {Object? flag, bool foreground = true, int day = 20000}) =>
      CustodyShadow.run(
        ({on, required read, required takeCounts}) async {
          passes.add((on: on, read: read, take: takeCounts));
          return reports.length > 1 ? reports.removeAt(0) : reports.single;
        },
        readFlag: (_) async => flag is Exception ? throw flag : flag as bool?,
        emit: events.add,
        foreground: () => foreground,
        now: () => DateTime.fromMillisecondsSinceEpoch(day * Duration.millisecondsPerDay, isUtc: true),
      );

  test('one foreground pass per launch even with more history, and one report per day', () async {
    await run([_report(39500)], flag: false);
    expect(passes.map((p) => p.read), [true, false]);
    expect(passes.map((p) => p.take), [false, true]);
    expect(passes.first.on, isTrue);
    expect(events.single.properties, containsPair('checked_count', 4));
    expect(events.single.properties.containsKey('pendant_unread_records'), isFalse, reason: 'unknown is absent, not 0');

    await run([_report(0)]);
    expect(events, hasLength(1));
    await run([_report(0)], day: 20001);
    expect(events, hasLength(2));
  });

  test('a background launch reads no history', () async {
    await run([_report(900)], foreground: false);
    expect(passes.where((p) => !p.take), hasLength(1));
    expect(passes.where((p) => p.read), isEmpty);
  });

  test('signed out, no account counts are taken or sent', () async {
    SharedPreferencesUtil().uid = '';
    await run([_report(0)]);
    expect(passes.single.take, isFalse);
    expect(events, isEmpty);
  });

  test('the kill switch is stored and reports nothing; an unreadable one changes nothing', () async {
    await run([null], flag: true);
    expect(passes.single.on, isFalse);
    expect(events, isEmpty);
    passes.clear();
    await run([_report(0)], flag: Exception('offline'));
    expect(passes.first.on, isNull);
  });

  test('the per-phone daily limit prevents taking counts for a second account', () async {
    await run([_report(0)]);
    SharedPreferencesUtil().uid = 'owner-b';
    passes.clear();
    await run([_report(0)]);
    expect(passes.single.take, isFalse);
    expect(events, hasLength(1));
    await run([_report(0)], day: 20001);
    expect(events, hasLength(2));
  });

  test('an account change during the run sends nothing', () async {
    await CustodyShadow.run(
      ({on, required read, required takeCounts}) async {
        if (!takeCounts) await SharedPreferencesUtil.init();
        return _report(0);
      },
      readFlag: (_) async => false,
      emit: events.add,
      foreground: () => true,
    );
    expect(events, isEmpty);
  });

  test('a failing pass is swallowed', () async {
    await CustodyShadow.run(({on, required read, required takeCounts}) => throw StateError('locked'),
        readFlag: (_) async => false);
  });
}
