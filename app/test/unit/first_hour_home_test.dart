import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/pages/home/widgets/first_hour_home.dart';
import 'package:omi/services/experiments/first_hour_session.dart';

import '../helpers/render_shells.dart';

void main() {
  setUpAll(loadFonts);
  const device = 'qa-omi';
  final now = DateTime.now().toUtc();
  final calls = <String>[];
  final published = <int?>[];
  var state = <String, dynamic>{};
  var fail = false;
  var progress = 12;
  setUp(() {
    calls.clear();
    published.clear();
    fail = false;
    progress = 12;
    state = {
      'assigned_at': now.subtract(const Duration(hours: 1)).toIso8601String(),
      'first_paired_at': now.subtract(const Duration(hours: 2)).toIso8601String(),
      'device_hash': sha256.convert(utf8.encode(device)).toString().substring(0, 16),
      'arm': 'invitation',
      'decision': 'pending',
      'baseline': false
    };
  });
  Future<void> pump(WidgetTester tester, {bool connected = true, bool free = true, String uid = 'owner'}) async {
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await pumpRenderApp(
        tester,
        Scaffold(
            body: SafeArea(
                child: ListView(children: [
          FirstHourSlot(
              key: ValueKey(uid),
              uid: uid,
              deviceId: device,
              connected: connected,
              available: free,
              fallback: const Text('usual Home'),
              phone: () async => true,
              request: (uid, action, id, {returnedAt}) async {
                calls.add(action);
                if (uid != 'owner' || fail) return null;
                if (action == 'start') {
                  state['decision'] = 'started';
                  state['started_at'] = now.subtract(const Duration(minutes: 15)).toIso8601String();
                }
                if (action == 'decline') state['decision'] = 'declined';
                if (action == 'return') state['returned_at'] = returnedAt!.toIso8601String();
                return FirstHourSession.fromJson(state);
              },
              measure: (
                      {required uid,
                      required deviceId,
                      required assignedAt,
                      required startedAt,
                      required now,
                      required conversations}) async =>
                  (
                    progress: Duration(minutes: progress),
                    returnedAt: now.difference(assignedAt).inHours >= 24 ? now : null
                  ),
              publish: (minutes, ready, deadline) async {
                published.add(minutes);
              }),
        ]))),
        includeDefaultProviders: false,
        brightness: Brightness.light,
        fresh: true);
    await tester.pump(const Duration(milliseconds: 600));
    await tester.pumpAndSettle();
    await tester.pump(const Duration(seconds: 1));
    await tester.pumpAndSettle();
  }

  Future<void> close(WidgetTester tester) async => tester.pumpWidget(const SizedBox.shrink());

  testWidgets('Start counts only recorded time and survives a disconnect and remount', (tester) async {
    await pump(tester);
    expect(find.text('Start my first hour'), findsOneWidget);
    if (omiRenderOutput.isNotEmpty) await captureRenderFrame(tester, 'invite');
    await tester.tap(find.text('Start my first hour'));
    await tester.pump(const Duration(milliseconds: 600));
    await tester.pump(const Duration(milliseconds: 600));
    expect(find.text('12 of 60 min with Omi'), findsOneWidget);
    expect(calls.where((e) => e == 'start'), hasLength(1));
    expect(published, contains(12));
    await close(tester);
    await pump(tester, connected: false);
    expect(find.text('Reconnect Omi to continue.'), findsOneWidget);
    await close(tester);
  });
  testWidgets('failed decline is retriable and Not now stays dismissed', (tester) async {
    await pump(tester);
    fail = true;
    await tester.tap(find.text('Not now'));
    await tester.pumpAndSettle();
    expect(find.textContaining('Couldn’t save'), findsOneWidget);
    fail = false;
    await tester.tap(find.text('Not now'));
    await tester.pumpAndSettle();
    expect(find.text('usual Home'), findsOneWidget);
    await close(tester);
    await pump(tester);
    expect(find.text('usual Home'), findsOneWidget);
    await close(tester);
  });
  testWidgets('a blocked Home never assigns, disconnected Home may only read', (tester) async {
    await pump(tester, free: false);
    expect(calls, isEmpty);
    await close(tester);
    await pump(tester, connected: false);
    expect(calls, ['read']);
    expect(find.text('usual Home'), findsOneWidget);
    await close(tester);
  });
  testWidgets('baseline and control suppress the invitation and still count returns', (tester) async {
    state['baseline'] = true;
    await pump(tester);
    expect(find.text('usual Home'), findsOneWidget);
    await close(tester);
    state['baseline'] = false;
    state['arm'] = 'usualHome';
    state['assigned_at'] = now.subtract(const Duration(hours: 25)).toIso8601String();
    await pump(tester);
    expect(find.text('usual Home'), findsOneWidget);
    expect(calls.where((e) => e == 'return'), hasLength(1));
    await close(tester);
  });
  testWidgets('hour without speech offers a note and clears on account change', (tester) async {
    progress = 60;
    state['decision'] = 'started';
    state['started_at'] = state['assigned_at'];
    await pump(tester);
    expect(find.textContaining('Tell Omi'), findsOneWidget);
    await pump(tester, uid: 'other');
    expect(find.text('usual Home'), findsOneWidget);
    expect(published.last, isNull);
    await close(tester);
  });
}
