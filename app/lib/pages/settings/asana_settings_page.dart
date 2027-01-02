import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/settings/connection_row.dart';
import 'package:omi/pages/settings/integration_selection_card.dart';
import 'package:omi/pages/settings/integration_settings_page.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/services/integrations/asana_service.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

class AsanaSettingsPage extends StatefulWidget {
  const AsanaSettingsPage({super.key, this.service});

  /// Injected in tests; defaults to the app-wide [AsanaService].
  final AsanaService? service;

  @override
  State<AsanaSettingsPage> createState() => _AsanaSettingsPageState();
}

class _AsanaSettingsPageState extends State<AsanaSettingsPage> {
  late final AsanaService _asanaService = widget.service ?? AsanaService();
  List<Map<String, dynamic>> _workspaces = [];
  List<Map<String, dynamic>> _projects = [];
  bool _isLoadingWorkspaces = true;
  bool _isLoadingProjects = false;
  String? _selectedWorkspaceGid;
  String? _selectedProjectGid;

  @override
  void initState() {
    super.initState();
    _initializeAsana();
  }

  Future<void> _initializeAsana() async {
    setState(() => _isLoadingWorkspaces = true);
    final provider = context.read<TaskIntegrationProvider>();
    final (workspaces, _) = await (_asanaService.getWorkspaces(), provider.loadFromBackend(silent: true)).wait;
    if (!mounted) return;

    final saved = provider.getConnectionDetails(TaskIntegrationApp.asana.key);
    setState(() {
      _workspaces = workspaces;
      _isLoadingWorkspaces = false;
      _selectedWorkspaceGid = saved?['workspace_gid'] as String?;
      _selectedProjectGid = saved?['project_gid'] as String?;
    });

    if (_selectedWorkspaceGid != null) {
      await _loadProjects(_selectedWorkspaceGid!);
    } else if (workspaces.length == 1 && provider.statusOf(TaskIntegrationApp.asana) == ConnectionStatus.chooseList) {
      await _selectWorkspace(workspaces.single);
    } else if (workspaces.isEmpty) {
      // Reading the workspaces may be what showed that Asana refuses the sign-in.
      await provider.refresh();
    }
  }

  Future<void> _loadProjects(String workspaceGid) async {
    setState(() => _isLoadingProjects = true);
    final projects = await _asanaService.getProjects(workspaceGid);
    if (!mounted || _selectedWorkspaceGid != workspaceGid) return;
    setState(() {
      _projects = projects;
      _isLoadingProjects = false;
    });
  }

  Future<void> _selectWorkspace(Map<String, dynamic> workspace) async {
    final workspaceGid = workspace['gid'] as String;
    if (workspaceGid == _selectedWorkspaceGid) return;
    final saved = await _save(workspaceGid, null, {
      'workspace_gid': workspaceGid,
      'workspace_name': workspace['name'] as String,
      'project_gid': null,
      'project_name': null,
    });
    if (saved && mounted) await _loadProjects(workspaceGid);
  }

  Future<void> _selectProject(Map<String, dynamic>? project) => _save(
        _selectedWorkspaceGid,
        project?['gid'] as String?,
        {'project_gid': project?['gid'], 'project_name': project?['name']},
      );

  /// Shows the choice at once and takes it back if the server does not keep it.
  Future<bool> _save(String? workspaceGid, String? projectGid, Map<String, dynamic> destination) async {
    void show(String? workspace, String? project) => setState(() {
          _selectedWorkspaceGid = workspace;
          _selectedProjectGid = project;
        });
    final (previousWorkspace, previousProject) = (_selectedWorkspaceGid, _selectedProjectGid);
    show(workspaceGid, projectGid);
    final saved = await saveTaskDestination(context, TaskIntegrationApp.asana, destination);
    if (!saved && mounted && _selectedWorkspaceGid == workspaceGid && _selectedProjectGid == projectGid) {
      show(previousWorkspace, previousProject);
    }
    return saved;
  }

  @override
  Widget build(BuildContext context) {
    if (_isLoadingWorkspaces) {
      // Give the first load the same header as the loaded page, so it can always be left.
      return Scaffold(
        appBar: OmiPageBar(leading: const OmiBackButton(), title: Text(context.l10n.appSettings('Asana'))),
        body: const OmiLoadingState(),
      );
    }

    return IntegrationSettingsPage(
      appName: 'Asana',
      appKey: 'asana',
      disconnectService: _asanaService.disconnect,
      showRefresh: true,
      onRefresh: _initializeAsana,
      children: [
        Text(
          context.l10n.defaultWorkspace,
          style: OmiType.title3,
        ),
        const SizedBox(height: OmiSpacing.xs),
        Text(context.l10n.tasksCreatedInWorkspace, style: OmiType.subhead.copyWith(color: OmiColors.textTertiary)),
        const SizedBox(height: OmiSpacing.md),
        ..._workspaces.map((workspace) {
          final workspaceGid = workspace['gid'] as String;
          final workspaceName = workspace['name'] as String;
          final isSelected = _selectedWorkspaceGid == workspaceGid;
          return IntegrationSelectionCard(
            label: workspaceName,
            isSelected: isSelected,
            onTap: () => _selectWorkspace(workspace),
          );
        }),
        const SizedBox(height: OmiSpacing.xxl),
        if (_selectedWorkspaceGid != null) ...[
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Expanded(child: Text(context.l10n.defaultProjectOptional, style: OmiType.title3)),
              if (_selectedProjectGid != null)
                OmiButton.tertiary(
                    label: context.l10n.clear, onPressed: () => _selectProject(null), size: OmiButtonSize.compact),
            ],
          ),
          const SizedBox(height: OmiSpacing.xs),
          Text(context.l10n.leaveUnselectedTasks, style: OmiType.subhead.copyWith(color: OmiColors.textTertiary)),
          const SizedBox(height: OmiSpacing.md),
          if (_isLoadingProjects)
            const Center(
              child: Padding(padding: EdgeInsets.all(OmiSpacing.lg), child: OmiSpinner()),
            )
          else if (_projects.isEmpty)
            IntegrationSelectionEmpty(context.l10n.noProjectsInWorkspace)
          else
            ..._projects.map((project) {
              final projectGid = project['gid'] as String;
              final projectName = project['name'] as String;
              final isSelected = _selectedProjectGid == projectGid;
              return IntegrationSelectionCard(
                label: projectName,
                isSelected: isSelected,
                onTap: () => _selectProject(project),
              );
            }),
        ],
      ],
    );
  }
}
