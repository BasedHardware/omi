import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/app_channel.dart';
import 'package:omi/utils/logger.dart';

/// The Lead Agent this account last had, kept on the phone so a pendant tap never waits on the
/// network. Stored per account, so a second sign-in never inherits the first one's agent.
class LeadAgentState {
  LeadAgentState({AppChannel Function() channel = currentAppChannel, Future<String?> Function()? load})
      : _channel = channel,
        _load = load ?? McpApi.getLeadAgentKeyId;

  static LeadAgentState instance = LeadAgentState();

  static String prefsKey(String uid) => 'leadAgent/v1/keyId/$uid';

  final AppChannel Function() _channel;
  final Future<String?> Function() _load;
  int _revision = 0;

  bool get isActive => _channel() == AppChannel.beta && keyIdFor(SharedPreferencesUtil().uid) != null;

  /// The key last known to be [uid]'s Lead Agent.
  String? keyIdFor(String uid) {
    if (uid.isEmpty) return null;
    final keyId = SharedPreferencesUtil().getString(prefsKey(uid));
    return keyId.isEmpty ? null : keyId;
  }

  /// Keeps what the server says for [uid]: the account that was signed in when it was asked.
  void record(String? keyId, {required String uid}) {
    if (uid.isEmpty) return;
    _revision++;
    if (keyId == null || keyId.isEmpty) {
      SharedPreferencesUtil().remove(prefsKey(uid));
    } else {
      SharedPreferencesUtil().saveString(prefsKey(uid), keyId);
    }
  }

  /// Asks the server again (app start and resume). A failure keeps the last answer.
  Future<void> refresh() async {
    final uid = SharedPreferencesUtil().uid;
    if (uid.isEmpty || _channel() != AppChannel.beta) return;
    final revision = _revision;
    try {
      final keyId = await _load();
      // A change made while this was in flight is newer than its answer.
      if (revision == _revision) record(keyId, uid: uid);
    } catch (error) {
      Logger.debug('Lead Agent refresh failed: ${error.runtimeType}');
    }
  }
}
