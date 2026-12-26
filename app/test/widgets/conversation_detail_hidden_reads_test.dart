import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/live_conversation_refresher.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/ui/ui.dart';

// SCA-9445: a locked phone keeps the open detail route current, so its 15 s live refresh kept reading
// the conversation for as long as the lock lasted. Display reads wait for the app to come back.

ServerConversation _live() => ServerConversation(
      id: 'live-detail',
      createdAt: DateTime(2026, 12, 16, 10),
      structured: Structured('Standup', ''),
      status: ConversationStatus.in_progress,
      v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.live),
    );

/// Pumps the real detail page over [conversation]; [onFetch] counts the page's conversation reads.
Future<void> _pumpDetail(WidgetTester tester, ServerConversation conversation, void Function() onFetch) async {
  final conversations = ConversationProvider(isSignedIn: () => false)
    ..conversations = [conversation]
    ..groupedConversations = {
      conversationLocalDayKey(conversation.createdAt): [conversation],
    }
    ..conversationDetailsFetcherOverride = (_) async => conversation;
  final apps = AppProvider();
  final detail = ConversationDetailProvider(fetchConversation: (_) async {
    onFetch();
    return conversation;
  })
    ..setProviders(apps, conversations);
  addTearDown(() {
    detail.dispose();
    conversations.dispose();
    apps.dispose();
  });
  await tester.pumpWidget(MaterialApp(
    theme: buildOmiTheme(),
    localizationsDelegates: AppLocalizations.localizationsDelegates,
    supportedLocales: AppLocalizations.supportedLocales,
    home: MultiProvider(
      providers: [
        ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
        ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
        ChangeNotifierProvider<AppProvider>.value(value: apps),
        ChangeNotifierProvider(create: (_) => FolderProvider(foldersFetcher: () async => [])),
        ChangeNotifierProvider(create: (_) => ConnectivityProvider()),
        ChangeNotifierProvider(create: (_) => PeopleProvider()),
        ChangeNotifierProvider(
          create: (_) => IntegrationProvider(
            fetchStatus: (_) async => null,
            saveStatus: (_, __) async => false,
            deleteStatus: (_) async => false,
            persistPref: (_, __) async {},
          ),
        ),
      ],
      child: ConversationDetailPage(conversation: conversation),
    ),
  ));
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('a live detail route left current while locked makes no reads for 10 min, one catch-up on resume',
      (tester) async {
    final conversation = _live();
    var fetches = 0;
    await _pumpDetail(tester, conversation, () => fetches++);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));

    // In front, the live conversation re-reads on the refresher's cadence.
    final settled = fetches;
    await tester.pump(const Duration(seconds: 15));
    await tester.pump();
    expect(fetches, settled + 1, reason: 'the foreground refresher still runs');

    for (final state in [AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pump();
    final locked = fetches;
    for (var i = 0; i < 40; i++) {
      await tester.pump(const Duration(seconds: 15)); // 10 minutes, one refresher period at a time
    }
    expect(fetches, locked, reason: 'zero display reads while the phone is locked');

    for (final state in [AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pump();
    expect(fetches, locked + 1, reason: 'one catch-up read on resume');
    await tester.pump(const Duration(seconds: 15));
    await tester.pump();
    expect(fetches, locked + 2, reason: 'then the normal cadence, with no overlapping timer');

    await tester.pump(const Duration(seconds: 10));
    await tester.pumpWidget(const SizedBox());
  });

  // Review F10: the activity strip under the tabs re-read a processing conversation every 5 s (up to 36
  // reads) behind the lock. It waits for the app too, and shares the page's one catch-up on resume.
  testWidgets('a processing detail left open while locked: the activity strip makes no reads, one catch-up',
      (tester) async {
    final conversation = ServerConversation(
      id: 'processing-detail',
      createdAt: DateTime(2026, 12, 16, 10),
      structured: Structured('Standup', ''),
      status: ConversationStatus.processing,
    );
    var fetches = 0;
    await _pumpDetail(tester, conversation, () => fetches++);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));

    final settled = fetches;
    await tester.pump(const Duration(seconds: 5));
    await tester.pump();
    expect(fetches, settled + 1, reason: 'in front, the strip polls the processing conversation');

    for (final state in [AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pump();
    final locked = fetches;
    for (var i = 0; i < 120; i++) {
      await tester.pump(const Duration(seconds: 5)); // 10 minutes, one strip period at a time
    }
    expect(fetches, locked, reason: 'zero display reads while the phone is locked');

    for (final state in [AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await tester.pump();
    expect(fetches, locked + 1, reason: 'one catch-up read on resume, the page\'s');
    await tester.pump(const Duration(seconds: 5));
    await tester.pump();
    expect(fetches, locked + 2, reason: 'then the strip cadence again');

    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('LiveConversationRefresher keeps no timer while the app is not in front', (tester) async {
    var reads = 0;
    final refresher = LiveConversationRefresher(
      read: _live,
      refresh: () async {
        reads++;
        return true;
      },
      inFront: () => true,
    )..start();
    expect(refresher.running, isTrue);
    for (final state in [AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    expect(refresher.running, isFalse);
    refresher.start(); // a page built while the app is hidden does not start reading either
    expect(refresher.running, isFalse);
    await tester.pump(const Duration(minutes: 10));
    expect(reads, 0);
    for (final state in [AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    expect(refresher.running, isTrue);
    await tester.pump(const Duration(seconds: 15));
    expect(reads, 1);
    refresher.dispose();
    expect(refresher.running, isFalse);
  });
}
