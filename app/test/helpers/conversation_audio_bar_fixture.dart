// Mounts the production detail player with a synthetic server-backed conversation.
// Widget and render tests supply the URL response and optional display theme.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/audio.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart';

Future<ConversationDetailProvider> pumpPlaybackBar(
  WidgetTester tester,
  Future<ApiResult<AudioUrlsResponse>> Function(String) fetch, {
  ThemeData? theme,
  bool withAudioStart = true,
}) async {
  final start = DateTime.utc(2026, 9, 24, 9, 39);
  final conversation = ServerConversation(
    id: 'conv-audio',
    createdAt: start,
    startedAt: start,
    structured: Structured('A call', ''),
    audioFiles: [
      AudioFile(
          id: 'a',
          uid: 'u',
          conversationId: 'c',
          chunkTimestamps: const [],
          duration: 120,
          startedAt: withAudioStart ? start : null)
    ],
  );
  final provider = ConversationDetailProvider()
    ..selectedDate = conversationLocalDayKey(conversation.createdAt)
    ..setCachedConversation(conversation);
  addTearDown(provider.dispose);
  await tester.pumpWidget(
    MaterialApp(
      theme: theme,
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: ChangeNotifierProvider<ConversationDetailProvider>.value(
        value: provider,
        child: Scaffold(
          backgroundColor: theme?.scaffoldBackgroundColor,
          body: Align(
            alignment: Alignment.bottomCenter,
            child: ConversationBottomBar(
              mode: ConversationBottomBarMode.detail,
              selectedTab: ConversationTab.transcript,
              onTabSelected: (_) {},
              onStopPressed: () {},
              conversation: conversation,
              fetchAudioUrls: fetch,
            ),
          ),
        ),
      ),
    ),
  );
  await tester.pump();
  return provider;
}
