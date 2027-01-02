import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/account_cutover/account_cutover_blocking_gate.dart';
import 'package:omi/services/account_cutover/account_cutover_control_client.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';

void main() {
  Widget gate(Stream<bool> changes) => MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: AccountCutoverBlockingGate(connectionChanges: changes, child: const Text('product')),
      );

  testWidgets('reconnects during a refresh coalesce into one immediate retry', (tester) async {
    final runtime = AccountCutoverRuntime.instance;
    runtime.resetForTesting();
    addTearDown(runtime.resetForTesting);
    final changes = StreamController<bool>.broadcast();
    addTearDown(changes.close);
    final pending = Completer<AccountCutoverFetchResult>();
    var fetches = 0;
    AccountCutoverRuntime.controlClientOverrideForTesting = AccountCutoverControlClient(fetch: () async {
      if (++fetches == 2) return pending.future;
      return const AccountCutoverFetchResult.unavailable();
    });
    await runtime.bindAuthenticatedOwner('owner');
    await tester.pumpWidget(gate(changes.stream));
    changes.add(true);
    await tester.pump();
    changes
      ..add(true)
      ..add(true);
    await tester.pump();
    expect(fetches, 2);
    pending.complete(const AccountCutoverFetchResult.unavailable());
    await tester.pump();
    expect(fetches, 3);
    await tester.pump(const Duration(seconds: 1));
    expect(fetches, 3);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('updating the connection stream replaces the subscription', (tester) async {
    final runtime = AccountCutoverRuntime.instance;
    runtime.resetForTesting();
    addTearDown(runtime.resetForTesting);
    final old = StreamController<bool>.broadcast();
    final next = StreamController<bool>.broadcast();
    addTearDown(old.close);
    addTearDown(next.close);
    var fetches = 0;
    AccountCutoverRuntime.controlClientOverrideForTesting = AccountCutoverControlClient(fetch: () async {
      fetches++;
      return const AccountCutoverFetchResult.unavailable();
    });
    await runtime.bindAuthenticatedOwner('owner');
    await tester.pumpWidget(gate(old.stream));
    expect(old.hasListener, isTrue);
    await tester.pumpWidget(gate(next.stream));
    expect(old.hasListener, isFalse);
    expect(next.hasListener, isTrue);
    old.add(true);
    await tester.pump();
    expect(fetches, 1);
    next.add(true);
    await tester.pump();
    expect(fetches, 2);
    await tester.pumpWidget(const SizedBox.shrink());
    expect(next.hasListener, isFalse);
  });

  testWidgets('a fenced gate refreshes immediately on reconnect and unsubscribes on disposal', (tester) async {
    final runtime = AccountCutoverRuntime.instance;
    runtime.resetForTesting();
    addTearDown(runtime.resetForTesting);
    final changes = StreamController<bool>.broadcast();
    addTearDown(changes.close);
    var fetches = 0;
    AccountCutoverRuntime.controlClientOverrideForTesting = AccountCutoverControlClient(fetch: () async {
      fetches++;
      return const AccountCutoverFetchResult.unavailable();
    });
    await runtime.bindAuthenticatedOwner('owner');
    await tester.pumpWidget(gate(changes.stream));
    expect(find.text('product'), findsNothing);
    changes.add(false);
    await tester.pump();
    expect(fetches, 1);
    changes.add(true);
    await tester.pump();
    expect(fetches, 2);
    await tester.pumpWidget(const SizedBox.shrink());
    expect(changes.hasListener, isFalse);
    changes.add(true);
    await tester.pump();
    expect(fetches, 2);
  });
}
