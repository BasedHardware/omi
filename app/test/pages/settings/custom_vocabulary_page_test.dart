import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/custom_vocabulary_page.dart';
import 'package:omi/providers/user_provider.dart';

const _saveFailed = 'Failed to save. Please check your connection.';

/// Answers every add with false, as UserProvider does when the save fails and
/// when every word is already in the list.
class _RefusingUserProvider extends UserProvider {
  _RefusingUserProvider({this.vocabulary = const []});

  final List<String> vocabulary;
  final List<List<String>> added = [];

  @override
  List<String> get transcriptionVocabulary => vocabulary;

  @override
  Future<bool> addVocabularyWords(List<String> words) async {
    added.add(words);
    return false;
  }
}

Future<void> _addTypedWords(WidgetTester tester, UserProvider provider, String text, {bool useDone = false}) async {
  await tester.pumpWidget(
    ChangeNotifierProvider<UserProvider>.value(
      value: provider,
      child: const MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: CustomVocabularyPage(),
      ),
    ),
  );
  await tester.enterText(find.byType(TextField), text);
  if (useDone) {
    expect(tester.testTextInput.setClientArgs!['inputAction'], 'TextInputAction.done');
    await tester.testTextInput.receiveAction(TextInputAction.done);
  } else {
    await tester.tap(find.byTooltip('Add'));
  }
  await tester.pumpAndSettle();
}

String _fieldText(WidgetTester tester) => tester.widget<TextField>(find.byType(TextField)).controller!.text;

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('a failed save keeps the typed words and shows an error', (tester) async {
    final provider = _RefusingUserProvider();
    addTearDown(provider.dispose);

    await _addTypedWords(tester, provider, 'Omi, Callie');

    expect(provider.added, [
      ['Omi', 'Callie'],
    ]);
    expect(_fieldText(tester), 'Omi, Callie');
    expect(find.text(_saveFailed), findsOneWidget);
  });

  testWidgets('full-width and ideographic commas separate words like a comma', (tester) async {
    final provider = _RefusingUserProvider();
    addTearDown(provider.dispose);

    await _addTypedWords(tester, provider, 'RF filter，QPL-7421、射频滤波器, Omi');

    expect(provider.added, [
      ['RF filter', 'QPL-7421', '射频滤波器', 'Omi'],
    ]);
  });

  testWidgets('Done submits a literal semicolon even when both halves are saved', (tester) async {
    final provider = _RefusingUserProvider(vocabulary: ['ACME', 'West']);
    addTearDown(provider.dispose);

    await _addTypedWords(tester, provider, 'ACME;West', useDone: true);

    expect(provider.added, [
      ['ACME;West'],
    ]);
    expect(_fieldText(tester), 'ACME;West');
  });

  testWidgets('pasted lines split without splitting Arabic punctuation or full-width semicolons', (tester) async {
    final provider = _RefusingUserProvider();
    addTearDown(provider.dispose);
    const input = ' الرياض، جدة؛ دبي\nNew York；Paris\r\nBerlin\rOslo ';

    await _addTypedWords(tester, provider, input);

    expect(provider.added, [
      ['الرياض، جدة؛ دبي', 'New York；Paris', 'Berlin', 'Oslo'],
    ]);
    expect(_fieldText(tester), input);
  });

  testWidgets('words already in the list clear the field without an error', (tester) async {
    final provider = _RefusingUserProvider(vocabulary: ['Omi', 'Callie']);
    addTearDown(provider.dispose);

    await _addTypedWords(tester, provider, 'Omi, Callie');

    expect(provider.added, [
      ['Omi', 'Callie'],
    ]);
    expect(_fieldText(tester), isEmpty);
    expect(find.text(_saveFailed), findsNothing);
  });
}
