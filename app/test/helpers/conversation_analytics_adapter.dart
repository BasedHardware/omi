import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

class ConversationAnalyticsAdapter implements AnalyticsAdapter {
  Future<List<Map<String, Object>>> deleteConfirmations() async {
    await AnalyticsManager.flushPending(force: true);
    return events
        .where((e) => e.$1 == 'Conversation Action' && e.$2['action'] == 'delete')
        .map((e) => Map<String, Object>.fromEntries(
            e.$2.entries.where((p) => !p.key.startsWith('app_') && p.key != 'platform' && p.key != 'trigger')))
        .toList();
  }

  final events = <(String, Map<String, Object>)>[];
  bool initialized = false;

  @override
  bool get isInitialized => initialized;

  @override
  Future<void> init() async => initialized = true;

  @override
  void identify({required String userId, Map<String, Object>? userProperties}) {}

  @override
  void alias({required String newUserId}) {}

  @override
  void track({required String eventName, Map<String, Object>? properties}) =>
      events.add((eventName, properties ?? const {}));

  @override
  void setInteractionContext({String? screenName, required String target}) {}

  @override
  void registerSuperProperties(Map<String, Object> properties) {}

  @override
  void enable() {}

  @override
  void disable() {}

  @override
  void reset() {}
}
