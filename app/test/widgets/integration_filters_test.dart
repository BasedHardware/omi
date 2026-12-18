import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/apps/explore_install_page.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/apps/widgets/filter_sheet.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

class _AddApp extends AddAppProvider {
  @override
  Future<void> init({bool presetForConversationAnalysis = false, bool presetExternalIntegration = false}) async {}
}

void main() {
  late AppProvider apps;
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    apps = AppProvider();
  });
  tearDown(() => apps.dispose());

  Widget page(Widget body) => MultiProvider(
        providers: [
          ChangeNotifierProvider.value(value: apps),
          ChangeNotifierProvider<AddAppProvider>(create: (_) => _AddApp()),
          ChangeNotifierProvider(create: (_) => HomeProvider()),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(body: body),
        ),
      );

  testWidgets('filter changes are local until Apply and Reset commits an empty selection', (tester) async {
    await tester.pumpWidget(page(Builder(
        builder: (context) =>
            TextButton(onPressed: () => FilterBottomSheet.show(context), child: const Text('Open')))));
    Future<void> tap(Finder finder) async {
      await tester.ensureVisible(finder);
      await tester.tap(finder);
      await tester.pumpAndSettle();
    }

    await tap(find.text('Open'));
    await tap(find.text('Created by me'));
    expect(apps.filters, isEmpty);
    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    expect(apps.filters, isEmpty);
    await tap(find.text('Open'));
    await tap(find.text('A-Z'));
    await tap(find.byKey(const ValueKey('filter_sheet_apply_button')));
    expect(apps.filters, {'Sort': 'A-Z'});
    await tap(find.text('Open'));
    await tap(find.byKey(const ValueKey('filter_sheet_reset_button')));
    expect(apps.filters, isEmpty);
  });

  testWidgets('restored catalog search cannot reappear after clearing during debounce', (tester) async {
    apps.searchQuery = 'Calendar';
    await tester.pumpWidget(page(const ExploreInstallPage()));
    await tester.pump();
    final bar = find.byType(SearchBar);
    expect(tester.widget<SearchBar>(bar).controller!.text, 'Calendar');
    await tester.enterText(find.byType(EditableText), 'calendars');
    await tester.tap(find.descendant(of: bar, matching: find.byIcon(Icons.close)));
    await tester.pump(const Duration(milliseconds: 600));
    expect(apps.searchQuery, isEmpty);
    expect(tester.widget<SearchBar>(bar).controller!.text, isEmpty);
  });
}
