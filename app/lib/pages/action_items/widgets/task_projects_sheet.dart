// Pick and manage projects without loading every project's details.
// New projects use either a saved task or a draft that waits for Save.
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/api/task_projects.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

typedef ProjectChoice = ({String? id, String? anchor, String? draftName});

Future<ProjectChoice?> showTaskProjects(BuildContext context, {List<ActionItemWithMetadata>? tasks, String? selected}) {
  final provider = context.read<ActionItemsProvider>();
  return showOmiSheet<ProjectChoice>(
    context: context,
    title: context.l10n.taskProjects,
    builder: (_) => _Projects(provider: provider, tasks: tasks, selected: selected),
  );
}

class _Projects extends StatefulWidget {
  const _Projects({required this.provider, this.tasks, this.selected});
  final ActionItemsProvider provider;
  // Null opens management. An empty list is the picker for an unsaved task.
  final List<ActionItemWithMetadata>? tasks;
  final String? selected;

  @override
  State<_Projects> createState() => _ProjectsState();
}

class _ProjectsState extends State<_Projects> {
  late final bool Function() current;
  late final api = widget.provider.projectsApi;
  bool busy = false;
  bool loading = true;
  final details = <String, ProjectDetail>{};

  Map<String, EntityRef>? _lastIndex;
  List<EntityRef> _ordered = const [];
  List<EntityRef> _projects() {
    final index = widget.provider.projects;
    if (!identical(index, _lastIndex)) {
      _lastIndex = index;
      _ordered = index.values.toList()..sort((a, b) => a.name.toLowerCase().compareTo(b.name.toLowerCase()));
    }
    return _ordered;
  }

  @override
  void initState() {
    super.initState();
    current = widget.provider.projectSession();
    _load();
  }

  Future<void> _load() async {
    await widget.provider.loadProjects();
    if (mounted) setState(() => loading = false);
  }

  Future<void> _run(Future<void> Function() action) async {
    if (busy || !current()) return;
    setState(() => busy = true);
    try {
      await action();
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> _open(String id, {required bool manage}) async {
    final result = await api.detail(id, current);
    if (!mounted || !current()) return;
    final l = context.l10n;
    if (result is! ApiSuccess<ProjectDetail>) {
      OmiFeedback.error(context, l.taskProjectLoadError);
      return;
    }
    final project = result.data;
    details[id] = project;
    widget.provider.recordProject(project);
    if (!manage) {
      final tasks = widget.tasks!;
      if (project.status != 'open' ||
          (tasks.isEmpty ? project.goalId != null : tasks.any((t) => t.goalId != project.goalId))) {
        OmiFeedback.info(context, l.taskProjectMismatch);
        return;
      }
      Navigator.pop<ProjectChoice>(context, (id: id, anchor: null, draftName: null));
      return;
    }
    final archived = project.status == 'archived';
    final rename = await showOmiSheet<bool>(
        context: context,
        title: project.ref.name,
        builder: (sheet) => Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                ListTile(
                    leading: const Icon(Icons.edit_outlined),
                    title: Text(l.taskProjectRename),
                    onTap: () => Navigator.pop(sheet, true)),
                ListTile(
                    leading: Icon(archived ? Icons.unarchive_outlined : Icons.archive_outlined),
                    title: Text(archived ? l.taskProjectRestore : l.taskProjectArchive),
                    onTap: () => Navigator.pop(sheet, false)),
              ],
            ));
    if (!mounted || rename == null || !current()) return;
    final name = rename ? await _name(context, project.ref.name) : null;
    if (!mounted || !current() || (rename && (name == null || name == project.ref.name))) return;
    final provider = widget.provider;
    final updated =
        await api.update(id, rename ? {'title': name!} : {'status': archived ? 'open' : 'archived'}, current);
    if (!current()) return;
    if (updated is! ApiSuccess<ProjectDetail>) {
      if (mounted) OmiFeedback.error(context, l.taskProjectError);
      return;
    }
    provider.recordProject(updated.data);
    details[id] = updated.data;
  }

  Future<void> _create() async {
    final l = context.l10n;
    final available =
        widget.provider.actionItems.where((t) => t.workstreamId == null && !t.id.startsWith('temp_')).toList();
    final assigned = widget.tasks;
    // A new task is still a draft. Do not create anything until its Save.
    if (assigned != null && assigned.isEmpty) {
      final name = await _name(context, null);
      if (mounted && current() && name != null) {
        Navigator.pop<ProjectChoice>(context, (id: null, anchor: null, draftName: name));
      }
      return;
    }
    if (assigned == null && available.isEmpty) {
      final name = await _name(context, null);
      if (!mounted || !current() || name == null) return;
      final description =
          await showOmiEditSheet<String>(context: context, builder: (_) => _ProjectName(firstTaskFor: name));
      if (!mounted || !current() || description == null) return;
      final provider = widget.provider;
      final task = await provider.createActionItem(description: description);
      if (!current()) return;
      if (task == null) {
        if (mounted) OmiFeedback.error(context, l.failedToCreateActionItem);
        return;
      }
      final id = await provider.createProjectForTask(task.id, name, current);
      if (mounted && current() && id == null) {
        OmiFeedback.error(context, '${l.actionItemCreated}. ${l.taskProjectCreateFailed}');
      }
      return;
    }
    final anchor = assigned != null && assigned.isNotEmpty
        ? available.where((t) => assigned.any((item) => item.id == t.id)).firstOrNull
        : await showOmiSheet<ActionItemWithMetadata>(
            context: context,
            title: l.taskProjectNew,
            builder: (sheet) => ListView.builder(
                itemCount: available.length + 1,
                itemBuilder: (_, index) {
                  if (index == 0) return Text(l.taskProjectAnchor, style: OmiType.subhead);
                  final item = available[index - 1];
                  return ListTile(title: Text(item.description), onTap: () => Navigator.pop(sheet, item));
                }));
    if (!mounted || !current() || anchor == null) return;
    final title = await _name(context, null);
    if (!mounted || title == null || !current()) return;
    final id = await widget.provider.createProjectForTask(anchor.id, title, current);
    if (!mounted || !current()) return;
    if (id == null) {
      OmiFeedback.error(context, l.taskProjectCreateFailed);
    } else if (assigned != null && assigned.isNotEmpty) {
      Navigator.pop<ProjectChoice>(context, (id: id, anchor: anchor.id, draftName: null));
    }
  }

  Future<String?> _name(BuildContext context, String? initial) =>
      showOmiEditSheet<String>(context: context, builder: (_) => _ProjectName(initial: initial));

  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    final tasks = widget.tasks;
    return ListenableBuilder(
        listenable: widget.provider,
        builder: (context, _) {
          final projects = _projects();
          final canCreate =
              (tasks ?? widget.provider.actionItems).any((t) => t.workstreamId == null && !t.id.startsWith('temp_'));
          return CustomScrollView(slivers: [
            SliverList.list(children: [
              if ((busy || loading) && ModalRoute.isCurrentOf(context) == true) const LinearProgressIndicator(),
              if (widget.provider.projectsFailed)
                ListTile(
                    title: Text(l.taskProjectLoadError),
                    trailing: OmiButton.tertiary(label: l.tryAgain, onPressed: _load)),
              if (tasks != null)
                ListTile(
                    leading: const Icon(Icons.folder_off_outlined),
                    title: Text(l.tasksNoProject),
                    onTap: busy
                        ? null
                        : () => Navigator.pop<ProjectChoice>(context, (id: null, anchor: null, draftName: null))),
              if (tasks == null || tasks.isEmpty || canCreate)
                ListTile(
                    leading: const Icon(Icons.create_new_folder_outlined),
                    title: Text(l.taskProjectNew),
                    onTap: busy ? null : () => _run(_create)),
            ]),
            SliverList.builder(
                itemCount: projects.length,
                itemBuilder: (_, index) {
                  final project = projects[index];
                  return ListTile(
                      leading: Icon(widget.selected == project.entityId ? Icons.check : Icons.folder_outlined),
                      title: Text(project.name),
                      subtitle: details[project.entityId]?.status == 'archived' ? Text(l.taskProjectArchived) : null,
                      onTap: busy ? null : () => _run(() => _open(project.entityId, manage: tasks == null)),
                      trailing: tasks == null
                          ? const Icon(Icons.chevron_right)
                          : OmiIconButton(
                              icon: const Icon(Icons.more_horiz),
                              label: l.moreOptions,
                              onPressed: busy ? null : () => _run(() => _open(project.entityId, manage: true))));
                })
          ]);
        });
  }
}

class _ProjectName extends StatefulWidget {
  const _ProjectName({this.initial, this.firstTaskFor});
  final String? firstTaskFor;
  final String? initial;
  @override
  State<_ProjectName> createState() => _ProjectNameState();
}

class _ProjectNameState extends State<_ProjectName> {
  late String value = widget.initial ?? '';
  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    return OmiEditSheet(
        title: widget.firstTaskFor ?? (widget.initial == null ? l.taskProjectNew : l.taskProjectRename),
        isDirty: value != (widget.initial ?? ''),
        child: SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, children: [
          TextFormField(
              initialValue: widget.initial,
              autofocus: true,
              maxLength: 256,
              decoration: InputDecoration(labelText: widget.firstTaskFor == null ? l.taskProjectName : l.newTask),
              onChanged: (text) => setState(() => value = text)),
          OmiButton(
              label: widget.firstTaskFor == null ? l.save : l.createActionItem,
              onPressed: value.trim().isEmpty ? null : () => Navigator.pop(context, value.trim())),
        ])));
  }
}
