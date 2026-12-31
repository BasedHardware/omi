import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth_service.dart';

/// Where a reader without an Omi is waiting. Kept per account, so a relaunch days later opens the
/// waiting room they left.
enum DeviceWait {
  /// Not in the waiting room.
  none,

  /// In the waiting room, no order yet.
  browsing,

  /// They ordered one and wait for the parcel.
  ordered;

  static String _key(String uid) => 'onboarding/device_gate/wait/$uid';

  static DeviceWait of(String uid) {
    final saved = SharedPreferencesUtil().getString(_key(uid));
    return values.asNameMap()[saved] ?? none;
  }

  Future<bool> save(String uid) =>
      this == none ? SharedPreferencesUtil().remove(_key(uid)) : SharedPreferencesUtil().saveString(_key(uid), name);
}

/// Keep owner signals across an offline tap, a relaunch, and even "not ordered".
/// A failed entry can safely miss the campaign. Never replay it on a later day.
Future<bool> syncWaitingRoom(String uid, {DeviceWait? change}) async {
  try {
    final prefs = SharedPreferencesUtil();
    final key = 'onboarding/device_gate/owner/$uid';
    if (change == DeviceWait.ordered || change == DeviceWait.none) {
      await prefs.saveString(key, change == DeviceWait.ordered ? 'ordered' : 'have_omi');
    }
    final owner = prefs.getString(key);
    if (owner.isEmpty && change != DeviceWait.browsing) return true;
    final session = AuthService.instance.captureSessionSnapshot(expectedUid: uid);
    if (session == null) return false;
    final saved = await recordWaitingRoomVisit(session, owner.isEmpty ? 'entered' : owner);
    if (saved && owner.isNotEmpty) await prefs.remove(key);
    return saved;
  } catch (_) {
    // A session may disappear mid-transition. Keep any pending suppression for resume.
    return false;
  }
}

/// What the account already is when it reaches the connect step.
enum DeviceGateStanding {
  /// New to Omi: an Omi has to be connected to go on.
  newcomer,

  /// Already uses Omi (a new phone, or Omi for Mac first): may go on without connecting now.
  customer,

  /// The server says onboarding was finished: straight Home.
  finished,

  /// The server did not say. Held like a [newcomer] until it does, so the step asks again: a paying
  /// customer on a new phone must never stay held for a failed read.
  unknown,
}

/// Reads [DeviceGateStanding] from the server, again: the read at sign-in may have failed.
Future<DeviceGateStanding> readDeviceGateStanding() async {
  final conversations = _hasConversations();
  final answered = await AuthService.instance.restoreOnboardingState();
  if (SharedPreferencesUtil().onboardingCompleted) return DeviceGateStanding.finished;
  return switch (await conversations) {
    true => DeviceGateStanding.customer,
    false when answered => DeviceGateStanding.newcomer,
    _ => DeviceGateStanding.unknown,
  };
}

/// Any conversation at all, with the ones Home hides: a page without those can come back empty for an
/// account that has used Omi for months. Null when the server did not say.
Future<bool?> _hasConversations() async {
  try {
    final page = await getConversationsResult(limit: 1, includeDiscarded: true);
    if (page.items.isNotEmpty) return true;
    return page.ok && !page.truncated ? false : null;
  } catch (_) {
    return null;
  }
}
