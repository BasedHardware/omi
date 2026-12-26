import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/conversation_display_settings.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

void main() {
  for (final saved in [false, true]) {
    testWidgets('Home has one visibility switch and honors saved showDiscardedMemories = $saved', (tester) async {
      SharedPreferences.setMockInitialValues({
        if (saved) 'showDiscardedMemories': true,
        'showShortConversations': true,
        'v2/shortConversationThreshold': 300,
      });
      await SharedPreferencesUtil.init();
      PlatformManager.initializeForLocalHarness();
      await tester.pumpWidget(ChangeNotifierProvider(
        create: (_) => ConversationProvider(isSignedIn: () => false),
        child: const MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: ConversationDisplaySettings(),
        ),
      ));
      final row = find.byType(OmiSettingsRow);
      expect(row, findsOneWidget);
      expect(tester.widget<OmiSettingsRow>(row).toggleValue, saved);
      await tester.tap(find.text('Show Filtered Conversations'));
      await tester.pumpAndSettle();
      expect(tester.widget<OmiSettingsRow>(row).toggleValue, !saved);
      expect(SharedPreferencesUtil().showDiscardedMemories, !saved);
    });
  }
}
