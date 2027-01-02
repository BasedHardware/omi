import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/home/home_widgets_publisher.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/home_widgets_service.dart';

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  Map<String, Map<String, Object?>?> publish({DateTime? syncedAt, bool loading = false, bool filtered = false}) {
    final service = _Service();
    HomeWidgetsPublisher(
      devices: _Devices(),
      tasks: _Tasks(),
      conversations: _Conversations(syncedAt, loading, filtered),
      l10n: () => lookupAppLocalizations(const Locale('en')),
      dates: () => throw UnimplementedError(),
      service: service,
    ).publishNow();
    return service.published;
  }

  test('a loaded list with no conversation clears Latest', () {
    final published = publish(syncedAt: DateTime.utc(2027));
    expect(published.containsKey(HomeWidgetsService.latestKey), isTrue);
    expect(published[HomeWidgetsService.latestKey], isNull);
  });

  test('a list not loaded, still loading or filtered leaves Latest alone', () {
    for (final published in [
      publish(),
      publish(syncedAt: DateTime.utc(2027), loading: true),
      publish(syncedAt: DateTime.utc(2027), filtered: true),
    ]) {
      expect(published.containsKey(HomeWidgetsService.latestKey), isFalse);
    }
  });
}

class _Service implements HomeWidgetsService {
  final published = <String, Map<String, Object?>?>{};

  @override
  Future<void> publish(String key, Map<String, Object?>? document) async => published[key] = document;

  @override
  Future<void> clear() async {}
}

class _Devices extends ChangeNotifier implements DeviceProvider {
  @override
  dynamic noSuchMethod(Invocation invocation) => switch (invocation.memberName) {
        #isConnected || #isCharging => false,
        #displayBatteryLevel => -1,
        _ => null,
      };
}

class _Tasks extends ChangeNotifier implements ActionItemsProvider {
  @override
  bool get hasLoaded => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Conversations extends ChangeNotifier implements ConversationProvider {
  _Conversations(this.lastConversationsSyncedAt, this.isLoadingConversations, this.hasActiveHomeFilter);

  @override
  final DateTime? lastConversationsSyncedAt;
  @override
  bool isLoadingConversations;
  @override
  final bool hasActiveHomeFilter;
  @override
  List<Never> get conversations => const [];

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}
