import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';

/// Wraps [child] in a MaterialApp configured with all l10n delegates so
/// `AppLocalizations.of(context)!.copyConversationId` etc. resolve.
Widget buildTestApp(Widget child, {Locale locale = const Locale('en')}) {
  return MaterialApp(
    locale: locale,
    localizationsDelegates: const [
      AppLocalizations.delegate,
      GlobalMaterialLocalizations.delegate,
      GlobalWidgetsLocalizations.delegate,
      GlobalCupertinoLocalizations.delegate,
    ],
    supportedLocales: AppLocalizations.supportedLocales,
    home: child,
  );
}

void main() {
  group('AppLocalizations strings (en)', () {
    testWidgets('copyConversationId exposes the menu label', (tester) async {
      late AppLocalizations l10n;
      await tester.pumpWidget(
        buildTestApp(
          Builder(
            builder: (context) {
              l10n = AppLocalizations.of(context);
              return const SizedBox.shrink();
            },
          ),
        ),
      );
      expect(l10n.copyConversationId, 'Copy Conversation ID');
    });

    testWidgets('conversationIdCopied exposes the snackbar message', (tester) async {
      late AppLocalizations l10n;
      await tester.pumpWidget(
        buildTestApp(
          Builder(
            builder: (context) {
              l10n = AppLocalizations.of(context);
              return const SizedBox.shrink();
            },
          ),
        ),
      );
      expect(l10n.conversationIdCopied, 'Conversation ID copied to clipboard');
    });
  });
}
