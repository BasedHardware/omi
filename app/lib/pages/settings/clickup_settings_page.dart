import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/settings/integration_selection_card.dart';
import 'package:omi/pages/settings/integration_settings_page.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/services/integrations/clickup_service.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

class ClickUpSettingsPage extends StatefulWidget {
  const ClickUpSettingsPage({super.key, this.service});

  /// Injected in tests; defaults to the app-wide [ClickUpService].
  final ClickUpService? service;

  @override
  State<ClickUpSettingsPage> createState() => _ClickUpSettingsPageState();
}

class _ClickUpSettingsPageState extends State<ClickUpSettingsPage> {
  late final ClickUpService _clickupService = widget.service ?? ClickUpService();
  List<Map<String, dynamic>> _teams = [];
  List<Map<String, dynamic>> _spaces = [];
  List<Map<String, dynamic>> _lists = [];
  bool _isLoadingTeams = true;
  bool _isLoadingSpaces = false;
  bool _isLoadingLists = false;
  String? _selectedTeamId;
  String? _selectedSpaceId;
  String? _selectedListId;

  @override
  void initState() {
    super.initState();
    _initializeClickUp();
  }

  Future<void> _initializeClickUp() async {
    setState(() => _isLoadingTeams = true);
    final provider = context.read<TaskIntegrationProvider>();
    final (teams, _) = await (_clickupService.getWorkspaces(), provider.loadFromBackend(silent: true)).wait;
    if (!mounted) return;

    final saved = provider.getConnectionDetails(TaskIntegrationApp.clickup.key);
    setState(() {
      _teams = teams;
      _isLoadingTeams = false;
      _selectedTeamId = saved?['team_id'] as String?;
      _selectedSpaceId = saved?['space_id'] as String?;
      _selectedListId = saved?['list_id'] as String?;
    });

    if (_selectedTeamId != null) {
      await _loadSpaces(_selectedTeamId!);
      if (mounted && _selectedSpaceId != null) await _loadLists(_selectedSpaceId!);
    } else if (teams.length == 1) {
      _selectTeam(teams.single);
    } else if (teams.isEmpty) {
      // Reading the workspaces may be what showed that ClickUp refuses the sign-in.
      await provider.refresh();
    }
  }

  Future<void> _loadSpaces(String teamId) async {
    setState(() => _isLoadingSpaces = true);
    final spaces = await _clickupService.getSpaces(teamId);
    if (!mounted || _selectedTeamId != teamId) return;
    setState(() {
      _spaces = spaces;
      _isLoadingSpaces = false;
    });
  }

  Future<void> _loadLists(String spaceId) async {
    setState(() => _isLoadingLists = true);
    final lists = await _clickupService.getLists(spaceId);
    if (!mounted || _selectedSpaceId != spaceId) return;
    setState(() {
      _lists = lists;
      _isLoadingLists = false;
    });
  }

  // Nothing is saved until a list is chosen, so looking around never loses the list tasks go to.
  void _selectTeam(Map<String, dynamic> team) {
    final teamId = team['id'].toString();
    setState(() {
      _selectedTeamId = teamId;
      _selectedSpaceId = null;
      _selectedListId = null;
      _spaces = [];
      _lists = [];
    });
    unawaited(_loadSpaces(teamId));
  }

  void _selectSpace(Map<String, dynamic> space) {
    final spaceId = space['id'].toString();
    setState(() {
      _selectedSpaceId = spaceId;
      _selectedListId = null;
      _lists = [];
    });
    unawaited(_loadLists(spaceId));
  }

  Future<void> _selectList(Map<String, dynamic> list) async {
    final previous = _selectedListId;
    final listId = list['id'].toString();
    String? nameOf(List<Map<String, dynamic>> items, String? id) =>
        items.where((item) => item['id'].toString() == id).firstOrNull?['name'] as String?;
    setState(() => _selectedListId = listId);
    final saved = await saveTaskDestination(context, TaskIntegrationApp.clickup, {
      'team_id': _selectedTeamId,
      'team_name': nameOf(_teams, _selectedTeamId),
      'space_id': _selectedSpaceId,
      'space_name': nameOf(_spaces, _selectedSpaceId),
      'list_id': listId,
      'list_name': list['name'] as String,
    });
    if (!saved && mounted && _selectedListId == listId) setState(() => _selectedListId = previous);
  }

  @override
  Widget build(BuildContext context) {
    if (_isLoadingTeams) {
      // Give the first load the same header as the loaded page, so it can always be left.
      return Scaffold(
        appBar: OmiPageBar(leading: const OmiBackButton(), title: Text(context.l10n.appSettings('ClickUp'))),
        body: const OmiLoadingState(),
      );
    }

    return IntegrationSettingsPage(
      appName: 'ClickUp',
      appKey: 'clickup',
      disconnectService: _clickupService.disconnect,
      showRefresh: true,
      onRefresh: _initializeClickUp,
      children: [
        Text(
          context.l10n.defaultWorkspace,
          style: OmiType.title3,
        ),
        const SizedBox(height: OmiSpacing.xs),
        Text(context.l10n.tasksCreatedInWorkspace, style: OmiType.subhead.copyWith(color: OmiColors.textTertiary)),
        const SizedBox(height: OmiSpacing.md),
        ..._teams.map((team) {
          final teamId = team['id'].toString();
          final teamName = team['name'] as String;
          final isSelected = _selectedTeamId == teamId;
          return IntegrationSelectionCard(
            label: teamName,
            isSelected: isSelected,
            onTap: () => _selectTeam(team),
          );
        }),
        const SizedBox(height: OmiSpacing.xxl),
        if (_selectedTeamId != null) ...[
          Text(
            context.l10n.defaultSpace,
            style: OmiType.title3,
          ),
          const SizedBox(height: OmiSpacing.xs),
          Text(context.l10n.selectSpaceInWorkspace, style: OmiType.subhead.copyWith(color: OmiColors.textTertiary)),
          const SizedBox(height: OmiSpacing.md),
          if (_isLoadingSpaces)
            const Center(
              child: Padding(padding: EdgeInsets.all(OmiSpacing.lg), child: OmiSpinner()),
            )
          else if (_spaces.isEmpty)
            IntegrationSelectionEmpty(context.l10n.noSpacesInWorkspace)
          else
            ..._spaces.map((space) {
              final spaceId = space['id'].toString();
              final spaceName = space['name'] as String;
              final isSelected = _selectedSpaceId == spaceId;
              return IntegrationSelectionCard(
                label: spaceName,
                isSelected: isSelected,
                onTap: () => _selectSpace(space),
              );
            }),
          const SizedBox(height: OmiSpacing.xxl),
        ],
        if (_selectedSpaceId != null) ...[
          Text(
            context.l10n.defaultList,
            style: OmiType.title3,
          ),
          const SizedBox(height: OmiSpacing.xs),
          Text(context.l10n.tasksAddedToList, style: OmiType.subhead.copyWith(color: OmiColors.textTertiary)),
          const SizedBox(height: OmiSpacing.md),
          if (_isLoadingLists)
            const Center(
              child: Padding(padding: EdgeInsets.all(OmiSpacing.lg), child: OmiSpinner()),
            )
          else if (_lists.isEmpty)
            IntegrationSelectionEmpty(context.l10n.noListsInSpace)
          else
            ..._lists.map((list) {
              final listId = list['id'].toString();
              final listName = list['name'] as String;
              final isSelected = _selectedListId == listId;
              return IntegrationSelectionCard(
                label: listName,
                isSelected: isSelected,
                onTap: () => _selectList(list),
              );
            }),
          const SizedBox(height: OmiSpacing.xxl),
        ],
      ],
    );
  }
}
