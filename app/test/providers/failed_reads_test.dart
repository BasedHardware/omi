import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/action_items.dart';
import 'package:omi/backend/http/api/apps.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/messages.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/payments/payment_method_provider.dart';
import 'package:omi/providers/app_provider.dart';

class _UnreachableApiEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

App _paidApp() => App.fromJson({
      'id': 'app_123',
      'name': 'My Template',
      'author': 'Jane',
      'description': 'A test template',
      'image': 'https://img.invalid/logo.png',
      'category': 'other',
      'capabilities': ['chat'],
      'private': true,
      'is_paid': true,
      'price': 5.0,
      'payment_plan': 'monthly_recurring',
      'thumbnails': <String>[],
    });

/// With no server, a read must say it failed. An empty answer is shown as "you have none".
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUpAll(() => Env.init(_UnreachableApiEnv()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('chat history', () => expectLater(getMessagesServer(), throwsA(isA<ChatHistoryUnavailable>())));

  test('apps of a category', () => expectLater(retrieveAppsByCategory(category: 'other'), throwsException));

  test('apps of a capability',
      () => expectLater(retrieveCapabilityAppsGroupedByCategory(capability: 'chat'), throwsException));

  test('app API keys', () => expectLater(listApiKeysServer('app_123'), throwsException));

  test('a daily summary', () => expectLater(getDailySummary('summary'), throwsException));

  test('a shared task link', () => expectLater(getSharedActionItems('token'), throwsException));

  test('nearby calendar events', () async => expect(await listGoogleCalendarEvents(), isNull));

  test('an app search', () async {
    final provider = AppProvider();
    addTearDown(provider.dispose);
    provider.searchApps('notes');
    await pumpEventQueue();
    await provider.performServerSearch();
    while (provider.isSearching) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
    }
    expect(provider.filteredApps, isEmpty);
    expect(provider.searchFailed, isTrue);
  });

  test('a list of keys already on screen stays when its refresh fails', () async {
    final key = AppApiKey(id: 'k', label: 'sk_1', createdAt: DateTime(2026));
    var fail = false;
    final provider = AddAppProvider(listApiKeysServerFn: (_) async => fail ? throw Exception() : [key]);
    addTearDown(provider.dispose);
    await provider.loadApiKeys('app_123');
    expect(provider.apiKeysFailed, isFalse);
    fail = true;
    await provider.loadApiKeys('app_123');
    expect(provider.apiKeysFailed, isTrue);
    expect(provider.apiKeys, [key]);
  });

  test('the edit form of an app whose options did not load', () async {
    final provider = AddAppProvider()..setAppProvider(AppProvider());
    addTearDown(provider.dispose);
    await provider.prepareUpdate(_paidApp());
    expect(provider.isLoading, isFalse);
    expect(provider.prepareFailed, isTrue, reason: 'saving a form without options would drop the capabilities');
  });

  test('payment methods', () async {
    final provider = PaymentMethodProvider();
    addTearDown(provider.dispose);
    await provider.getPaymentMethodsStatus();
    expect(provider.isLoading, isFalse);
    expect(provider.statusFailed, isTrue);
  });
}
