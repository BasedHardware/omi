// Manage task projects and pick a destination without changing the underlying task draft.
// New projects start with one real task and retain that task across a failed project write.
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:uuid/uuid.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/api/task_projects.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/pages/entities/entity_page.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

typedef ProjectChoice = ({String? id, String? anchor, String? draftName});

Future<ProjectChoice?> showTaskProjects(BuildContext context,
    {List<ActionItemWithMetadata>? tasks, String? selected, bool deferCreate = false}) {
  final provider = context.read<ActionItemsProvider>();
  final l = context.l10n;
  return showOmiSheet<ProjectChoice>(
    context: context,
    title: tasks == null
        ? l.taskProjects
        : deferCreate || tasks.isEmpty
            ? l.taskProjectPickerTitle
            : l.taskProjectMove,
    builder: (_) => _Projects(provider: provider, tasks: tasks, selected: selected, deferCreate: deferCreate),
  );
}

class _Projects extends StatefulWidget {
  const _Projects({required this.provider, required this.tasks, required this.selected, required this.deferCreate});
  final ActionItemsProvider provider;
  // Null opens management. An empty list is the picker for an unsaved task.
  final List<ActionItemWithMetadata>? tasks;
  final String? selected;
  final bool deferCreate;
  @override
  State<_Projects> createState() => _ProjectsState();
}

class _ProjectsState extends State<_Projects> {
  late final bool Function() current;
  late final provider = widget.provider;
  bool loading = true;
  String? busy;
  final search = TextEditingController();
  @override
  void dispose() {
    search.dispose();
    super.dispose();
  }

  String query = '';
  bool get managing => widget.tasks == null;

  @override
  void initState() {
    super.initState();
    current = provider.projectSession();
    _load();
  }

  Future<void> _load() async {
    await provider.loadProjects();
    if (mounted) setState(() => loading = false);
  }

  Future<void> _run(String id, Future<void> Function() action) async {
    if (!mounted || busy != null || !current()) return;
    setState(() => busy = id);
    try {
      await action();
    } finally {
      if (mounted) setState(() => busy = null);
    }
  }

  void _visit(EntityRef project) {
    if (!mounted || !current()) return;
    final host = Navigator.of(context).overlay!.context;
    Navigator.pop(context);
    openEntityPage(host, project);
  }

  Future<void> _open(String id, {required bool manage}) async {
    final result = await provider.projectsApi.detail(id, current);
    if (!mounted || !current()) return;
    final l = context.l10n;
    if (result is! ApiSuccess<ProjectDetail>) {
      OmiFeedback.error(context, l.taskProjectLoadError);
      return;
    }
    final project = result.data;
    provider.recordProject(project);
    final archived = project.status == 'archived';
    if (!manage) {
      final tasks = widget.tasks!;
      if (project.status != 'open' ||
          (tasks.isEmpty ? project.goalId != null : tasks.any((t) => t.goalId != project.goalId))) {
        OmiFeedback.info(context, archived ? l.projectArchivedHint : l.taskProjectMismatch);
        return;
      }
      Navigator.pop<ProjectChoice>(context, (id: id, anchor: null, draftName: null));
      return;
    }
    showOmiRowMenu(context, title: project.ref.name, actions: [
      OmiMenuAction(icon: Icons.open_in_new_rounded, label: l.open, onSelected: () => _visit(project.ref)),
      OmiMenuAction(
          icon: Icons.edit_outlined,
          label: l.taskProjectRename,
          onSelected: () {
            if (mounted && current()) {
              showOmiEditSheet<ProjectChoice>(
                  context: context,
                  builder: (_) => _ProjectEditor(provider: provider, current: current, rename: project));
            }
          }),
      OmiMenuAction(
          icon: archived ? Icons.unarchive_outlined : Icons.archive_outlined,
          label: archived ? l.taskProjectRestore : l.taskProjectArchive,
          onSelected: () => _run(id, () => _archive(project, !archived))),
    ]);
  }

  Future<void> _archive(ProjectDetail project, bool archive) async {
    if (!current()) return;
    final id = project.ref.entityId;
    final result = await provider.projectsApi.update(id, {'status': archive ? 'archived' : 'open'}, current);
    if (!current()) return;
    if (result is! ApiSuccess<ProjectDetail>) {
      if (mounted) OmiFeedback.error(context, context.l10n.taskProjectError);
      return;
    }
    provider.recordProject(result.data);
    if (mounted && archive) {
      OmiFeedback.undo(context, context.l10n.taskProjectArchived, onUndo: () async {
        if (!current()) return;
        final latest = await provider.projectsApi.detail(id, current);
        if (latest is ApiSuccess<ProjectDetail> && latest.data.status == 'archived' && current()) {
          await _archive(latest.data, false);
        }
      });
    }
  }

  Future<void> _create(ActionItemWithMetadata? anchor) async {
    final draft = widget.deferCreate || widget.tasks?.isEmpty == true;
    final result = await showOmiEditSheet<ProjectChoice>(
        context: context,
        builder: (_) => _ProjectEditor(provider: provider, current: current, anchor: anchor, draft: draft));
    if (!mounted || !current() || result == null) return;
    if (!managing) {
      Navigator.pop<ProjectChoice>(context, result);
      return;
    }
    if (query.isNotEmpty) {
      search.clear();
      setState(() => query = '');
    }
    OmiFeedback.confirm(context, context.l10n.projectCreatedFeedback);
  }

  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    final tasks = widget.tasks;
    return ListenableBuilder(
        listenable: provider,
        builder: (context, _) {
          final all = provider.orderedProjects;
          final showSearch = all.length >= 8;
          final options = all.where((p) => !showSearch || p.name.toLowerCase().contains(query));
          final projects = options.where((p) => !provider.archivedProjects.contains(p.entityId)).toList();
          final archived = options.where((p) => provider.archivedProjects.contains(p.entityId)).toList();
          final anchor = tasks?.where((t) => t.workstreamId == null && !t.id.startsWith('temp_')).firstOrNull;
          final canCreate = tasks == null || tasks.isEmpty || anchor != null;
          final moving = !widget.deferCreate && tasks != null && tasks.isNotEmpty;
          final currentProject = moving ? tasks.first.workstreamId : widget.selected;
          final hasCommonChoice = !moving || tasks.every((task) => task.workstreamId == currentProject);
          final empty = managing && all.isEmpty && !loading && !provider.projectsFailed;
          final create = OmiButton(
              label: l.taskProjectNew,
              icon: Icons.add_rounded,
              onPressed: busy == null
                  ? () {
                      _create(anchor);
                    }
                  : null,
              expand: !empty);
          Widget projectRow(EntityRef project) {
            final id = project.entityId;
            final selected = hasCommonChoice && currentProject == id;
            void menu() => _run(id, () => _open(id, manage: true));
            final waiting = busy == id;
            return ListTile(
              key: ValueKey('project_row_$id'),
              contentPadding: EdgeInsets.zero,
              horizontalTitleGap: OmiSpacing.sm,
              minLeadingWidth: 24,
              leading: Icon(Icons.folder_outlined, color: OmiColors.textSecondary, size: 22),
              title: Text(project.name, style: OmiType.callout, maxLines: 2, overflow: TextOverflow.ellipsis),
              selected: !managing && selected,
              trailing: waiting
                  ? const OmiSpinner(size: OmiSpinnerSize.small)
                  : managing
                      ? OmiIconButton(
                          key: ValueKey('project_menu_$id'),
                          icon: const Icon(Icons.more_horiz),
                          label: l.moreOptions,
                          onPressed: busy == null ? menu : null)
                      : selected
                          ? const Icon(Icons.check_rounded)
                          : null,
              onLongPress: managing && busy == null ? menu : null,
              onTap: busy != null
                  ? null
                  : managing
                      ? () => _visit(project)
                      : () => _run(id, () => _open(id, manage: false)),
            );
          }

          Widget noProject() => ListTile(
                contentPadding: EdgeInsets.zero,
                minLeadingWidth: 24,
                horizontalTitleGap: OmiSpacing.sm,
                leading: Icon(Icons.folder_off_outlined, size: 22, color: OmiColors.textSecondary),
                title: Text(l.tasksNoProject, style: OmiType.callout),
                trailing: hasCommonChoice && currentProject == null ? const Icon(Icons.check_rounded) : null,
                onTap: busy != null
                    ? null
                    : () => Navigator.pop<ProjectChoice>(context, (id: null, anchor: null, draftName: null)),
              );
          Widget archivedLabel() => Padding(
                padding: const EdgeInsets.only(top: OmiSpacing.sm),
                child: Text(l.taskProjectArchived, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
              );
          if (empty) {
            return SingleChildScrollView(
                child: OmiEmptyState(
                    icon: Icons.folder_outlined,
                    title: l.projectNoProjects,
                    message: l.projectEmptyHint,
                    action: create));
          }
          return Column(mainAxisSize: MainAxisSize.min, children: [
            if (loading) const LinearProgressIndicator(),
            if (provider.projectsFailed)
              ListTile(
                  contentPadding: EdgeInsets.zero,
                  title: Text(l.taskProjectLoadError),
                  trailing: OmiButton.tertiary(label: l.tryAgain, onPressed: _load)),
            if (showSearch)
              Padding(
                  padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xs),
                  child: OmiSearchField(
                      controller: search,
                      placeholder: l.search,
                      onChanged: (s) => setState(() => query = s.trim().toLowerCase()))),
            Flexible(
                child: !showSearch
                    ? SingleChildScrollView(
                        child: Column(
                            mainAxisSize: MainAxisSize.min,
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                            if (!managing) noProject(),
                            for (final project in projects) projectRow(project),
                            if (archived.isNotEmpty) archivedLabel(),
                            for (final project in archived) projectRow(project),
                          ]))
                    : CustomScrollView(keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag, slivers: [
                        if (!managing) SliverToBoxAdapter(child: noProject()),
                        if (query.isNotEmpty && projects.isEmpty && archived.isEmpty)
                          SliverToBoxAdapter(child: OmiEmptyState(icon: Icons.search_off, title: l.noResultsFound)),
                        SliverList.builder(itemCount: projects.length, itemBuilder: (_, i) => projectRow(projects[i])),
                        if (archived.isNotEmpty) ...[
                          SliverToBoxAdapter(child: archivedLabel()),
                          SliverList.builder(
                              itemCount: archived.length, itemBuilder: (_, i) => projectRow(archived[i])),
                        ],
                      ])),
            if (!managing)
              Row(children: [
                if (canCreate)
                  Expanded(
                      child: OmiButton.tertiary(
                          icon: Icons.add_rounded,
                          label: l.taskProjectNew,
                          onPressed: busy == null
                              ? () {
                                  _create(anchor);
                                }
                              : null)),
                Expanded(
                    child: OmiButton.tertiary(
                        icon: Icons.folder_outlined,
                        label: l.taskProjects,
                        onPressed: busy == null
                            ? () {
                                showTaskProjects(context);
                              }
                            : null)),
              ]),
            if (managing)
              Padding(padding: const EdgeInsets.only(top: OmiSpacing.xs, bottom: OmiSpacing.md), child: create),
          ]);
        });
  }
}

// A project needs a real first task. Keep both choices in a single draft and
// retain the saved task ID if only the second write needs to be retried.
class _ProjectEditor extends StatefulWidget {
  const _ProjectEditor({required this.provider, required this.current, this.rename, this.anchor, this.draft = false});
  final ActionItemsProvider provider;
  final bool Function() current;
  final ProjectDetail? rename;
  final ActionItemWithMetadata? anchor;
  final bool draft;
  @override
  State<_ProjectEditor> createState() => _ProjectEditorState();
}

class _ProjectEditorState extends State<_ProjectEditor> {
  late final name = TextEditingController(text: widget.rename?.ref.name ?? '');
  final description = TextEditingController();
  final _createKey = const Uuid().v4();
  ActionItemWithMetadata? chosen;
  ActionItemWithMetadata? saved;
  bool saving = false;
  String? error;
  bool get needsTask => widget.rename == null && !widget.draft && widget.anchor == null;
  bool get duplicate => widget.provider.projects.values.any((p) =>
      p.entityId != widget.rename?.ref.entityId && p.name.trim().toLowerCase() == name.text.trim().toLowerCase());
  bool get canSave =>
      !saving &&
      name.text.trim().isNotEmpty &&
      name.text.trim() != widget.rename?.ref.name &&
      !duplicate &&
      (!needsTask || chosen != null || saved != null || description.text.trim().isNotEmpty);
  @override
  void initState() {
    super.initState();
    if (widget.rename != null) name.selection = TextSelection(baseOffset: 0, extentOffset: name.text.length);
  }

  @override
  void dispose() {
    name.dispose();
    description.dispose();
    super.dispose();
  }

  Future<void> submit() async {
    if (!canSave || !widget.current()) return;
    final title = name.text.trim();
    if (widget.draft) {
      Navigator.pop<ProjectChoice>(context, (id: null, anchor: null, draftName: title));
      return;
    }
    final provider = widget.provider;
    final current = widget.current;
    final l = context.l10n;
    final rename = widget.rename;
    final taskText = description.text.trim();
    setState(() {
      saving = true;
      error = null;
    });
    FocusScope.of(context).unfocus();
    try {
      if (rename != null) {
        final result = await provider.projectsApi.update(rename.ref.entityId, {'title': title}, current);
        if (!current()) return;
        if (result is ApiSuccess<ProjectDetail>) {
          provider.recordProject(result.data);
          if (mounted) Navigator.pop(context);
          return;
        }
        error = l.taskProjectError;
        return;
      }
      final task = widget.anchor ??
          chosen ??
          saved ??
          (saved = await provider.createActionItem(
              description: taskText, idempotencyKey: const Uuid().v5(_createKey, taskText)));
      if (!current()) return;
      if (task == null) {
        error = l.failedToCreateActionItem;
        return;
      }
      final id = await provider.createProjectForTask(task.id, title, current);
      if (!mounted || !current()) return;
      if (id == null) {
        error = saved == null ? l.taskProjectCreateFailed : l.projectSavedTaskRetry;
        return;
      }
      Navigator.pop<ProjectChoice>(context, (id: id, anchor: task.id, draftName: null));
    } finally {
      if (mounted) setState(() => saving = false);
    }
  }

  Future<void> choose(List<ActionItemWithMetadata> available) async {
    FocusScope.of(context).unfocus();
    final result = await showOmiSheet<ActionItemWithMetadata>(
        context: context,
        title: context.l10n.projectChooseTitle,
        builder: (_) => _FirstTaskList(tasks: available, selected: chosen?.id));
    if (mounted && widget.current() && result != null) {
      setState(() {
        chosen = result;
        error = null;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    final available = needsTask
        ? widget.provider.actionItems
            .where((t) => t.workstreamId == null && !t.id.startsWith('temp_') && !t.completed)
            .toList(growable: false)
        : const <ActionItemWithMetadata>[];
    final task = widget.anchor ?? saved ?? chosen;
    final initial = widget.rename?.ref.name ?? '';
    final editing = widget.rename != null;
    final compact = editing || widget.draft;
    final label = editing || widget.draft
        ? l.save
        : error == null
            ? l.projectCreateAction
            : l.tryAgain;
    Widget field(TextEditingController controller, String hint, IconData icon, {bool first = false}) => TextFormField(
          key: ValueKey(first ? 'project_name_field' : 'project_first_task_field'),
          controller: controller,
          autofocus: first,
          enabled: !saving,
          maxLength: first ? 256 : 4096,
          maxLines: first ? 1 : 2,
          minLines: 1,
          textCapitalization: TextCapitalization.sentences,
          textInputAction: first && needsTask && task == null ? TextInputAction.next : TextInputAction.done,
          onChanged: (_) => setState(() => error = null),
          onFieldSubmitted: (_) {
            if (!first || compact) submit();
          },
          style: OmiType.body,
          decoration: InputDecoration(
            hintText: hint,
            hintStyle: OmiType.callout.copyWith(color: OmiColors.textTertiary),
            counterText: '',
            prefixIcon: Icon(icon, size: 20, color: OmiColors.textSecondary),
            filled: true,
            fillColor: OmiColors.surface2,
            border: const OutlineInputBorder(borderSide: BorderSide.none, borderRadius: OmiRadius.mdAll),
            errorText: first && name.text.trim().isNotEmpty && duplicate ? l.projectAlreadyExists : null,
            errorMaxLines: 3,
          ),
        );
    return OmiEditSheet(
        title: editing ? l.taskProjectRename : l.taskProjectNew,
        isDirty: name.text != initial || description.text.isNotEmpty || chosen != null,
        enabled: !saving,
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Flexible(
              child: SingleChildScrollView(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            const SizedBox(height: OmiSpacing.sm),
            field(name, l.taskProjectName, Icons.folder_outlined, first: true),
            if (!compact) ...[
              const SizedBox(height: OmiSpacing.lg),
              Text(l.projectFirstTask, style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600)),
              const SizedBox(height: OmiSpacing.xs),
              if (task == null)
                field(description, l.newTask, Icons.add_task_rounded)
              else
                DecoratedBox(
                    decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.mdAll),
                    child: Padding(
                        padding: const EdgeInsetsDirectional.fromSTEB(12, 8, 4, 8),
                        child: Row(children: [
                          Icon(Icons.check_circle_outline_rounded, color: OmiColors.textSecondary, size: 20),
                          const SizedBox(width: OmiSpacing.sm),
                          Expanded(
                              child: Text(task.description,
                                  style: OmiType.callout, maxLines: 3, overflow: TextOverflow.ellipsis)),
                          if (chosen != null && saved == null)
                            OmiIconButton(
                                label: l.clearSelection,
                                icon: const Icon(Icons.close),
                                onPressed: saving ? null : () => setState(() => chosen = null))
                          else
                            const SizedBox(width: OmiSpacing.xs),
                        ]))),
              if (available.isNotEmpty && saved == null && chosen == null && description.text.trim().isEmpty)
                Align(
                    alignment: AlignmentDirectional.centerStart,
                    child: OmiButton.tertiary(
                        label: l.projectChooseTask,
                        icon: Icons.search_rounded,
                        onPressed: saving
                            ? null
                            : () {
                                choose(available);
                              })),
            ],
            if (error != null)
              Padding(
                  padding: const EdgeInsets.only(top: OmiSpacing.xs),
                  child: Semantics(
                      liveRegion: true, child: Text(error!, style: OmiType.subhead.copyWith(color: OmiColors.danger)))),
          ]))),
          const SizedBox(height: OmiSpacing.md),
          Row(children: [
            Expanded(
                child: OmiButton.secondary(
                    label: l.cancel, expand: true, onPressed: saving ? null : () => Navigator.pop(context))),
            const SizedBox(width: OmiSpacing.sm),
            Expanded(
                flex: compact ? 1 : 2,
                child: OmiButton(
                    key: const Key('project_submit'),
                    label: label,
                    expand: true,
                    isLoading: saving,
                    onPressed: canSave ? submit : null)),
          ]),
        ]));
  }
}

class _FirstTaskList extends StatefulWidget {
  const _FirstTaskList({required this.tasks, this.selected});
  final List<ActionItemWithMetadata> tasks;
  final String? selected;
  @override
  State<_FirstTaskList> createState() => _FirstTaskListState();
}

class _FirstTaskListState extends State<_FirstTaskList> {
  String query = '';
  late String? selected = widget.selected;
  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    final rows = widget.tasks.where((item) => item.description.toLowerCase().contains(query)).toList(growable: false);
    final choice = rows.where((t) => t.id == selected).firstOrNull;
    return Column(children: [
      const SizedBox(height: OmiSpacing.xs),
      OmiSearchField(
          placeholder: l.searchActionItems, onChanged: (value) => setState(() => query = value.trim().toLowerCase())),
      const SizedBox(height: OmiSpacing.xs),
      Expanded(
          child: rows.isEmpty
              ? SingleChildScrollView(child: OmiEmptyState(icon: Icons.search_off, title: l.noResultsFound))
              : ListView.separated(
                  keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
                  itemCount: rows.length,
                  separatorBuilder: (_, __) => Divider(height: 1, color: OmiColors.border),
                  itemBuilder: (context, index) {
                    final t = rows[index];
                    final picked = t.id == selected;
                    return Semantics(
                        selected: picked,
                        button: true,
                        child: InkWell(
                            onTap: () => setState(() => selected = t.id),
                            child: Padding(
                                padding: const EdgeInsets.symmetric(vertical: OmiSpacing.md),
                                child: Row(children: [
                                  Expanded(
                                      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                                    Text(t.description, style: OmiType.callout),
                                    if (t.dueAt != null)
                                      Text(OmiDateFormat.of(context).dayHeader(t.dueAt!.toLocal()),
                                          style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
                                  ])),
                                  const SizedBox(width: OmiSpacing.sm),
                                  Icon(picked ? Icons.radio_button_checked : Icons.radio_button_off,
                                      color: picked ? OmiColors.accent : OmiColors.textTertiary, size: 22),
                                ]))));
                  })),
      Padding(
          padding: const EdgeInsets.symmetric(vertical: OmiSpacing.sm),
          child: OmiButton(
              label: l.projectUseTask,
              expand: true,
              onPressed: choice == null ? null : () => Navigator.pop(context, choice))),
    ]);
  }
}
