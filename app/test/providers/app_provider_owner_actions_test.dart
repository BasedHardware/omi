import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/providers/app_provider.dart';

App _app(String id, {bool private = false}) => App.fromJson({
      'id': id,
      'name': id,
      'author': 'Test',
      'description': 'A test app',
      'image': '',
      'capabilities': ['chat'],
      'status': 'approved',
      'category': 'productivity',
      'approved': !private,
      'private': private,
      'enabled': false,
      'deleted': false,
    });

// The catalog list holds public apps only, so an owner's private app is on My Apps (the search
// results) and nowhere else.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late AppProvider provider;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    provider = AppProvider()
      ..apps = [_app('public')]
      ..searchResults = [_app('mine', private: true), _app('other', private: true)];
    provider.filteredApps = provider.searchResults;
    addTearDown(provider.dispose);
  });

  test('deleting a private app takes it off My Apps', () async {
    var notified = 0;
    provider
      ..deleteAppOverride = ((_) async => true)
      ..addListener(() => notified++);
    await provider.deleteApp('mine');
    expect(provider.filteredApps.map((a) => a.id), ['other']);
    expect(provider.searchResults.map((a) => a.id), ['other']);
    expect(provider.apps.map((a) => a.id), ['public']);
    expect(notified, 1);
  });

  test('a refused delete changes nothing', () async {
    provider.deleteAppOverride = (_) async => false;
    await provider.deleteApp('mine');
    expect(provider.filteredApps.map((a) => a.id), ['mine', 'other']);
  });

  test('making a private app public shows on My Apps', () async {
    provider.changeVisibilityOverride = (_, __) async => true;
    await provider.toggleAppPublic('mine', true);
    expect(provider.filteredApps.first.private, isFalse);
    expect(provider.filteredApps.last.private, isTrue);
  });
}
