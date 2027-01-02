import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth/signed_in_account.dart';
import 'package:omi/utils/logger.dart';

/// The Lead Agent this account last had, kept on the phone so a pendant tap never waits on the
/// network. Stored per account, so a second sign-in never inherits the first one's agent.
class LeadAgentState {
  LeadAgentState({Future<String?> Function()? load}) : _load = load ?? _fromServer;

  static LeadAgentState instance = LeadAgentState();

  static Future<String?> _fromServer() async => (await McpApi.getLeadAgent()).leadAgentKeyId;

  static String prefsKey(String uid) => SharedPreferencesUtil.leadAgentKey(uid);

  final Future<String?> Function() _load;
  int _revision = 0;

  bool get isActive => keyId != null;

  /// The id last known to be the signed-in account's Lead Agent.
  String? get keyId => keyIdFor(SharedPreferencesUtil().uid);

  /// The id last known to be [uid]'s Lead Agent: an MCP key's, or a hosted agent's.
  String? keyIdFor(String uid) {
    if (uid.isEmpty) return null;
    final keyId = SharedPreferencesUtil().getString(prefsKey(uid));
    return keyId.isEmpty ? null : keyId;
  }

  /// Keeps what the server says for [uid]: the account that was signed in when it was asked. Once that one is
  /// gone, so is what the phone knew about it.
  void record(String? keyId, {required String uid}) {
    if (uid.isEmpty || uid != SharedPreferencesUtil().uid) return;
    _revision++;
    if (keyId == null || keyId.isEmpty) {
      SharedPreferencesUtil().remove(prefsKey(uid));
    } else {
      SharedPreferencesUtil().saveString(prefsKey(uid), keyId);
    }
  }

  /// Asks the server again (app start and resume). A failure keeps the last answer.
  Future<void> refresh() async {
    final account = SignedInAccount();
    if (account.uid.isEmpty) return;
    final revision = _revision;
    try {
      final keyId = await _load();
      // A change made while this was in flight is newer than its answer.
      if (revision == _revision && account.isCurrent) record(keyId, uid: account.uid);
    } catch (error) {
      Logger.debug('Lead Agent refresh failed: ${error.runtimeType}');
    }
  }
}
