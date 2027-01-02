import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/account_cutover/account_cutover_blocking_gate.dart';
import 'package:omi/services/account_cutover/account_cutover_control_client.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';

void main() {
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
    await tester.pumpWidget(MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: AccountCutoverBlockingGate(connectionChanges: changes.stream, child: const Text('product')),
    ));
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
