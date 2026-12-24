import 'package:omi/backend/http/api/conversations.dart';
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

  static String _key(String uid) => 'onboarding/pocket/v4/deviceWait/$uid';

  static DeviceWait of(String uid) {
    final saved = SharedPreferencesUtil().getString(_key(uid));
    return values.asNameMap()[saved] ?? none;
  }

  Future<bool> save(String uid) =>
      this == none ? SharedPreferencesUtil().remove(_key(uid)) : SharedPreferencesUtil().saveString(_key(uid), name);
}

/// What the account already is when it reaches the connect step.
enum DeviceGateStanding {
  /// New to Omi: an Omi has to be connected to go on.
  newcomer,

  /// Already uses Omi (a new phone, or Omi for Mac first): may go on without connecting now.
  customer,

  /// The server says onboarding was finished: straight Home.
  finished,
}

/// Reads [DeviceGateStanding] from the server, again: the sign-in read may have failed, and a paying
/// customer on a new phone must never be held here for that. Any failure counts as [newcomer], and
/// the next launch asks again.
Future<DeviceGateStanding> readDeviceGateStanding() async {
  await AuthService.instance.restoreOnboardingState();
  if (SharedPreferencesUtil().onboardingCompleted) return DeviceGateStanding.finished;
  try {
    final conversations = await getConversationsResult(limit: 1);
    return conversations.items.isEmpty ? DeviceGateStanding.newcomer : DeviceGateStanding.customer;
  } catch (_) {
    return DeviceGateStanding.newcomer;
  }
}
