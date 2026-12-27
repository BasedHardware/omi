import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/private_cloud_sync_page.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/private_cloud_sync_auth_fixture.dart';

Future<void> pumpPage(WidgetTester tester, UserProvider provider) {
  return tester.pumpWidget(
    ChangeNotifierProvider.value(
      value: provider,
      child: const MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: [Locale('en')],
        home: PrivateCloudSyncPage(),
      ),
    ),
  );
}

void main() {
  testWidgets('a slow cloud audio write stays visibly pending after leaving and returning', (tester) async {
    final posted = Completer<bool>();
    final writes = <bool>[];
    final provider = UserProvider(
      privateCloudSyncFetcher: () async => writes.isEmpty,
      privateCloudSyncSetter: (value) {
        writes.add(value);
        return posted.future;
      },
    );
    addTearDown(provider.dispose);
    await pumpPage(tester, provider);
    await tester.pumpAndSettle();
    final toggle = find.byType(OmiSwitch);
    await tester.tap(toggle);
    await tester.pumpAndSettle();
    expect(find.text('Saving…'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    await pumpPage(tester, provider);
    await tester.pumpAndSettle();
    expect(find.text('Saving…'), findsOneWidget);
    expect(tester.widget<OmiSwitch>(toggle).value, isFalse);
    await tester.tap(toggle, warnIfMissed: false);
    await tester.pump();
    expect(writes, [false]);
    posted.complete(true);
    await tester.pumpAndSettle();
    expect(find.text('Saving…'), findsNothing);
    expect(tester.widget<OmiSwitch>(toggle).value, isFalse);
  });

  testWidgets('shows retry instead of an assumed setting when a first read fails', (tester) async {
    final read = Completer<bool?>();
    var readCount = 0;
    final writes = <bool>[];
    final provider = UserProvider(
      privateCloudSyncFetcher: () => ++readCount == 1 ? read.future : Future<bool?>.value(false),
      privateCloudSyncSetter: (value) async {
        writes.add(value);
        return true;
      },
    );
    addTearDown(provider.dispose);

    await pumpPage(tester, provider);
    expect(find.byType(OmiLoadingState), findsOneWidget);
    expect(find.byType(OmiSwitch), findsNothing);

    read.complete(null);
    await tester.pumpAndSettle();
    expect(find.byType(OmiErrorState), findsOneWidget);
    expect(find.byType(OmiSwitch), findsNothing);

    final l10n = AppLocalizations.of(tester.element(find.byType(PrivateCloudSyncPage)));
    await tester.tap(find.text(l10n.tryAgain));
    await tester.pumpAndSettle();

    expect(tester.widget<OmiSwitch>(find.byType(OmiSwitch)).value, isFalse);
    expect(writes, isEmpty);
  });

  testWidgets('a cloud audio confirmation belongs only to the account that opened it', (tester) async {
    final auth = PrivateCloudSyncAuthFixture();
    final writes = <bool>[];
    final provider = UserProvider(
      privateCloudSyncAuth: auth.service,
      privateCloudSyncFetcher: () async => false,
      privateCloudSyncSetter: (value) async {
        writes.add(value);
        return true;
      },
    );
    addTearDown(provider.dispose);

    await pumpPage(tester, provider);
    await tester.pumpAndSettle();
    await tester.tap(find.byType(OmiSwitch));
    await tester.pumpAndSettle();
    final l10n = AppLocalizations.of(tester.element(find.byType(PrivateCloudSyncPage)));
    final confirm = find.descendant(of: find.byType(OmiAlertDialog), matching: find.text(l10n.enable));
    expect(confirm, findsOneWidget);

    auth.switchTo('account-b');
    // Auth changes immediately even if the page and provider have not been reset yet.
    await tester.tap(confirm);
    await tester.pumpAndSettle();

    expect(writes, isEmpty);
    expect(find.text(l10n.cloudStorageEnabled), findsNothing);
    expect(provider.privateCloudSyncEnabled, isFalse);
  });

  testWidgets('loads the server state on entry and keeps Off after a delayed previous read', (tester) async {
    final staleRead = Completer<bool?>();
    var readCount = 0;
    final writes = <bool>[];
    final provider = UserProvider(
      privateCloudSyncFetcher: () => ++readCount == 1 ? Future<bool?>.value(true) : staleRead.future,
      privateCloudSyncSetter: (value) async {
        writes.add(value);
        return true;
      },
    );
    addTearDown(provider.dispose);

    await pumpPage(tester, provider);
    await tester.pumpAndSettle();
    final toggle = find.byType(OmiSwitch);
    expect(tester.widget<OmiSwitch>(toggle).value, isTrue);

    final refresh = provider.loadPrivateCloudSyncStatus();
    await tester.tap(toggle);
    await tester.pumpAndSettle();
    expect(tester.widget<OmiSwitch>(toggle).value, isFalse);

    staleRead.complete(true);
    await refresh;
    await tester.pumpAndSettle();
    expect(tester.widget<OmiSwitch>(toggle).value, isFalse);
    expect(writes, [false]);
  });
}
