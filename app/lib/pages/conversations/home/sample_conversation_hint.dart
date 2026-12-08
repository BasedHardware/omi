import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';

/// The one Home hint that points a new owner at the sample conversation the server wrote when they
/// skipped recording their first one. It shows while the sample is Home's only conversation, until
/// the owner taps the hint or the sample, or dismisses the hint. Answered once per account.
abstract final class SampleConversationHint {
  static String _key(String uid) => 'home/sampleConversationHint/answered/$uid';

  static bool answered(String uid) => uid.isEmpty || SharedPreferencesUtil().getBool(_key(uid));

  static Future<void> answer(String uid) async {
    if (uid.isEmpty) return;
    await SharedPreferencesUtil().saveBool(_key(uid), true);
  }

  /// The sample to point at, or null. Pure, so the rules are tested without widgets.
  static ServerConversation? target(Iterable<ServerConversation>? conversations, {required bool answered}) {
    if (answered || conversations == null) return null;
    final shown = conversations.where((c) => !c.isHiddenFromDefaultList).toList();
    if (shown.length != 1 || !shown.single.isOnboardingSample) return null;
    return shown.single;
  }
}
