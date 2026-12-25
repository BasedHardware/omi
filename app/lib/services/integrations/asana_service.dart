import 'package:omi/services/integrations/integration_oauth.dart';

import 'package:omi/backend/http/api/task_integrations.dart';
import 'package:omi/utils/logger.dart';

class AsanaService {
  static final AsanaService _instance = AsanaService._internal();
  factory AsanaService() => _instance;
  AsanaService._internal();

  bool _isAuthenticated = false;
  String? _userGid;

  /// Check if user is authenticated (updated by provider from Firebase)
  bool get isAuthenticated => _isAuthenticated;

  String? get currentUserGid => _userGid;

  void setAuthenticated(bool value, {String? userGid}) {
    _isAuthenticated = value;
    _userGid = userGid;
  }

  /// Start OAuth authentication flow (get URL from backend)
  Future<bool> authenticate({bool Function()? isCurrent}) =>
      launchIntegrationOAuth(() => getOAuthUrl('asana'), isCurrent: isCurrent);

  /// Handle OAuth callback
  Future<bool> handleCallback({String? userGid}) async {
    _isAuthenticated = true;
    _userGid = userGid;
    Logger.debug('Asana authentication successful');
    return true;
  }

  /// Get user's workspaces
  Future<List<Map<String, dynamic>>> getWorkspaces() async {
    try {
      final workspaces = await getAsanaWorkspaces();
      return workspaces ?? [];
    } catch (e) {
      Logger.debug('Error fetching Asana workspaces: $e');
      return [];
    }
  }

  /// Get projects in a workspace
  Future<List<Map<String, dynamic>>> getProjects(String workspaceGid) async {
    try {
      final projects = await getAsanaProjects(workspaceGid);
      if (projects != null && projects.isNotEmpty) {
        Logger.debug('✓ Found ${projects.length} projects');
      }
      return projects ?? [];
    } catch (e) {
      Logger.debug('Error fetching Asana projects: $e');
      return [];
    }
  }

  /// Create a task in Asana
  Future<bool> createTask({required String name, String? notes, DateTime? dueDate}) async {
    try {
      final result = await createTaskViaIntegration('asana', title: name, description: notes, dueDate: dueDate);

      if (result != null && result['success'] == true) {
        Logger.debug('Task created successfully in Asana');
        return true;
      }

      Logger.debug('Failed to create task in Asana: ${result?['error']}');
      return false;
    } catch (e) {
      Logger.debug('Error creating task in Asana: $e');
      return false;
    }
  }

  /// Disconnect from Asana
  /// False when the account is still connected.
  Future<bool> disconnect() async {
    try {
      if (!await deleteTaskIntegration('asana')) return false;
      _isAuthenticated = false;
      _userGid = null;
      Logger.debug('Disconnected from Asana');
      return true;
    } catch (e) {
      Logger.debug('Error disconnecting from Asana: $e');
      return false;
    }
  }
}
