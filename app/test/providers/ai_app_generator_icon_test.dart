import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/ai_app_generator_provider.dart';

void main() {
  late List<String> requests;
  late bool iconWorks;
  String? icon;
  late AiAppGeneratorProvider provider;

  Future<AppLocalizations> pump(WidgetTester tester) async {
    requests = [];
    iconWorks = false;
    icon = null;
    provider = AiAppGeneratorProvider(
      generateFromPrompt: (prompt) async {
        requests.add('app:$prompt');
        return {'name': 'Coach', 'description': 'Counts workouts', 'category': 'other'};
      },
      generateIcon: (name, _, __) async {
        requests.add('icon:$name');
        return icon ?? (iconWorks ? base64Encode([1, 2, 3]) : null);
      },
    );
    addTearDown(provider.dispose);
    await tester.pumpWidget(MaterialApp(
      navigatorKey: globalNavigatorKey,
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: const SizedBox(),
    ));
    return AppLocalizations.of(tester.element(find.byType(SizedBox).first));
  }

  Future<bool> generate(WidgetTester tester, String prompt) async {
    final result = provider.generateApp(prompt);
    await tester.pump(const Duration(seconds: 2));
    await tester.pump(const Duration(seconds: 2));
    return result;
  }

  testWidgets('a failed icon says so, and the same prompt retries only the icon', (tester) async {
    final l10n = await pump(tester);

    expect(await generate(tester, 'a coach'), isFalse);
    expect(provider.errorMessage, l10n.aiGenIconFailedSendAgain);
    expect(provider.hasGeneratedApp, isFalse);

    iconWorks = true;
    expect(await generate(tester, 'a coach'), isTrue);
    expect(requests, ['app:a coach', 'icon:Coach', 'icon:Coach']);
    expect(provider.hasGeneratedApp, isTrue);
    expect(provider.errorMessage, isNull);

    iconWorks = false;
    expect(await provider.regenerateIcon(), isFalse);
    expect(provider.errorMessage, l10n.aiGenFailedToRegenerateIcon);
    expect(provider.hasGeneratedApp, isTrue, reason: 'the icon it already had stays');
  });

  testWidgets('a changed prompt generates the whole app again', (tester) async {
    await pump(tester);
    await generate(tester, 'a coach');
    await generate(tester, 'a chef');
    expect(requests, ['app:a coach', 'icon:Coach', 'app:a chef', 'icon:Coach']);
  });

  testWidgets('an earlier prompt is not answered with the app of a later one', (tester) async {
    await pump(tester);
    await generate(tester, 'a coach');
    icon = 'not an image';
    await generate(tester, 'a chef');
    icon = null;
    iconWorks = true;
    requests.clear();
    expect(await generate(tester, 'a coach'), isTrue);
    expect(requests, ['app:a coach', 'icon:Coach']);
  });
}
