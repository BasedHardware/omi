import 'package:flutter/material.dart';

import 'package:omi/backend/schema/review.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/pages/entities/entity_page.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Tasks grouped under the project each belongs to (a task's workstream is its project), largest
/// project first and tasks without one last. Each project header opens that project's page.
List<Widget> projectTaskSections({
  required BuildContext context,
  required List<ActionItemWithMetadata> items,
  required Map<String, EntityRef> projects,
  required Widget Function(ActionItemWithMetadata item, List<ActionItemWithMetadata> group) buildRow,
}) {
  final groups = <String?, List<ActionItemWithMetadata>>{};
  for (final item in items) {
    final id = item.workstreamId;
    groups.putIfAbsent(id, () => []).add(item);
  }
  // Within a project: soonest due first, undated after, then the user's own order.
  for (final group in groups.values) {
    group.sort((a, b) {
      final ad = a.dueAt, bd = b.dueAt;
      if (ad != null && bd != null && ad != bd) return ad.compareTo(bd);
      if ((ad == null) != (bd == null)) return ad == null ? 1 : -1;
      return a.sortOrder.compareTo(b.sortOrder);
    });
  }
  final ordered = groups.keys.whereType<String>().toList()
    ..sort((a, b) {
      final bySize = groups[b]!.length.compareTo(groups[a]!.length);
      return bySize != 0
          ? bySize
          : (projects[a]?.name ?? a).toLowerCase().compareTo((projects[b]?.name ?? b).toLowerCase());
    });
  // One delegate across projects: one sliver per project would still lay out
  // the first row of every off-screen project to estimate its scroll extent.
  final entries = <({String? projectId, int? row})>[
    for (final id in [...ordered, if (groups.containsKey(null)) null]) ...[
      (projectId: id, row: null),
      for (var i = 0; i < groups[id]!.length; i++) (projectId: id, row: i),
    ],
  ];
  final keys = [
    for (final entry in entries)
      entry.row == null
          ? ValueKey(('project', entry.projectId))
          : ValueKey(('task', groups[entry.projectId]![entry.row!].id)),
  ];
  final indices = {for (var i = 0; i < keys.length; i++) keys[i]: i};
  return [
    SliverList(
      delegate: SliverChildBuilderDelegate(
        (context, index) {
          final entry = entries[index];
          final group = groups[entry.projectId]!;
          final row = entry.row;
          return Padding(
            key: keys[index],
            padding: EdgeInsets.only(
              left: OmiSpacing.md,
              right: OmiSpacing.md,
              top: row == null ? OmiSpacing.xs : 0,
              bottom: row == group.length - 1 ? OmiSpacing.sm : 0,
            ),
            child: row == null
                ? _ProjectHeader(
                    unresolved: entry.projectId != null && !projects.containsKey(entry.projectId),
                    project: projects[entry.projectId],
                    count: group.length)
                : buildRow(group[row], group),
          );
        },
        childCount: entries.length,
        findChildIndexCallback: (key) => indices[key],
      ),
    ),
  ];
}

class _ProjectHeader extends StatelessWidget {
  const _ProjectHeader({required this.unresolved, required this.project, required this.count});

  final bool unresolved;
  final EntityRef? project;
  final int count;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final title = project?.name ?? (unresolved ? l10n.taskProjectUnknown : l10n.tasksNoProject);
    final row = ConstrainedBox(
      constraints: const BoxConstraints(minHeight: 44),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xxs),
        child: Row(
          children: [
            Icon(Icons.folder_outlined, size: 18, color: OmiColors.textSecondary),
            const SizedBox(width: 10),
            Expanded(child: Text(title, style: OmiType.headline, maxLines: 1, overflow: TextOverflow.ellipsis)),
            Text(
              '$count',
              semanticsLabel: l10n.tasksCountLabel(count),
              style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
            ),
            if (project != null) ...[
              const SizedBox(width: 4),
              Icon(Icons.chevron_right, size: 20, color: OmiColors.textTertiary),
            ] else
              const SizedBox(width: 4),
          ],
        ),
      ),
    );
    if (project == null) return Semantics(header: true, child: row);
    return Semantics(
      header: true,
      button: true,
      child: InkWell(
        key: ValueKey('project_header_${project!.entityId}'),
        borderRadius: OmiRadius.mdAll,
        onTap: () => openEntityPage(context, project!),
        child: row,
      ),
    );
  }
}
