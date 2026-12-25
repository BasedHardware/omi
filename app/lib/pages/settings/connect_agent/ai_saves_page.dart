import 'package:flutter/material.dart';

import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/services/agent_connect/ai_saves.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Everything connected AIs saved: who may save, what waits for an OK, what was saved (edit or
/// undo), and what was undone (restore).
class AiSavesPage extends StatefulWidget {
  const AiSavesPage({super.key, this.service = const AiSavesService()});

  final AiSavesService service;

  @override
  State<AiSavesPage> createState() => _AiSavesPageState();
}

class _AiSavesPageState extends State<AiSavesPage> {
  List<AiConnection> _connections = const [];
  List<AiSave>? _saves;
  String? _next;
  bool _failed = false;
  final _busy = <String>{};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final (connections, page) = await (widget.service.connections(), widget.service.load()).wait;
      if (!mounted) return;
      setState(() {
        _connections = connections;
        _saves = page.saves;
        _next = page.next;
        _failed = false;
      });
    } catch (_) {
      if (!mounted) return;
      if (_saves == null) {
        setState(() => _failed = true);
      } else {
        OmiFeedback.error(context, context.l10n.aiSavesLoadFailed);
      }
    }
  }

  Future<void> _loadMore() => _run('more', () async {
        final page = await widget.service.load(cursor: _next);
        if (!mounted) return;
        setState(() {
          _saves = [..._saves!, ...page.saves];
          _next = page.next;
        });
      });

  /// Runs one change, once at a time per [id]; false when it did not happen, which is said aloud.
  Future<bool> _run(String id, Future<void> Function() change) async {
    if (_busy.contains(id)) return false;
    setState(() => _busy.add(id));
    try {
      await change();
      return true;
    } catch (_) {
      if (mounted) OmiFeedback.error(context, context.l10n.connectAgentActionFailed);
      return false;
    } finally {
      if (mounted) setState(() => _busy.remove(id));
    }
  }

  /// The server's own rows afterwards: undoing a save can bring back an older one.
  Future<bool> _change(AiSave save, Future<void> Function() change) => _run(save.id, () async {
        await change();
        await _load();
      });

  Future<void> _undo(AiSave save) async {
    if (!await _change(save, () => widget.service.undo(save)) || !mounted) return;
    OmiFeedback.undo(
      context,
      context.l10n.aiSavesUndoneToast,
      onUndo: () => _change(save, () => widget.service.restore(save)),
    );
  }

  Future<void> _edit(AiSave save) async {
    final result = await showOmiEditSheet<_EditResult>(context: context, builder: (_) => _EditSaveSheet(save: save));
    if (result == null || !mounted) return;
    final text = result.text;
    if (text == null) return _undo(save);
    await _change(
      save,
      () => save.state == AiSaveState.waiting ? widget.service.keep(save, text: text) : widget.service.edit(save, text),
    );
  }

  Future<void> _setCanSave(AiConnection connection, bool allowed) => _run(connection.id, () async {
        final rows = await widget.service.setCanSave(connection.id, allowed);
        if (mounted) setState(() => _connections = rows);
      });

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Scaffold(
      appBar: AppBar(leading: const OmiBackButton(), title: Text(l10n.aiSavesTitle)),
      body: _saves == null
          ? (_failed
              ? OmiErrorState(message: l10n.aiSavesLoadFailed, onRetry: _load, retryLabel: l10n.tryAgain)
              : const OmiLoadingState())
          : RefreshIndicator(onRefresh: _load, child: _list(context, _saves!)),
    );
  }

  Widget _list(BuildContext context, List<AiSave> saves) {
    final l10n = context.l10n;
    List<AiSave> inState(AiSaveState state) => [...saves.where((save) => save.state == state)];
    final waiting = inState(AiSaveState.waiting);
    final saved = inState(AiSaveState.saved);
    final undone = inState(AiSaveState.undone);
    final readers = [..._connections.where((row) => row.canRead)];
    final sections = [
      if (waiting.isNotEmpty)
        OmiSettingsGroup(
          header: l10n.aiSavesWaiting,
          footer: l10n.aiSavesWaitingFooter,
          children: [for (final save in waiting) _waitingRow(context, save)],
        ),
      if (saved.isNotEmpty)
        OmiSettingsGroup(
          header: l10n.aiSavesSaved,
          children: [
            for (final save in saved)
              _row(context, save, onTap: save.canChange && !_busy.contains(save.id) ? () => _edit(save) : null),
          ],
        ),
      if (saves.isEmpty)
        OmiEmptyState(icon: Icons.bookmark_added_outlined, title: l10n.aiSavesEmpty, message: l10n.aiSavesEmptyDetail),
      if (undone.isNotEmpty)
        OmiSettingsGroup(
          header: l10n.aiSavesUndone,
          children: [
            for (final save in undone)
              _row(
                context,
                save,
                trailing: _button('ai_save_restore_${save.id}', l10n.aiSavesRestore, save,
                    () => _change(save, () => widget.service.restore(save))),
              ),
          ],
        ),
      if (_next != null)
        OmiButton.tertiary(label: l10n.aiSavesMore, isLoading: _busy.contains('more'), onPressed: _loadMore),
      if (readers.isNotEmpty)
        OmiSettingsGroup(
          header: l10n.aiSavesMaySave,
          footer: l10n.aiSavesMaySaveFooter,
          children: [
            for (final row in readers)
              OmiSettingsRow.toggle(
                key: ValueKey('ai_may_save_${row.id}'),
                leading: AgentLogo(row.ai.logo),
                title: row.ai.label(l10n),
                value: row.canSave,
                onChanged: _busy.contains(row.id) ? null : (allowed) => _setCanSave(row, allowed),
              ),
          ],
        ),
    ];
    return ListView.separated(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.md, OmiSpacing.xxl),
      itemCount: sections.length,
      separatorBuilder: (_, __) => const SizedBox(height: OmiSpacing.xl),
      itemBuilder: (_, index) => sections[index],
    );
  }

  Widget _row(BuildContext context, AiSave save, {VoidCallback? onTap, Widget? trailing}) => OmiSettingsRow(
        key: ValueKey('ai_save_${save.id}'),
        leading: AgentLogo(save.ai.logo),
        title: save.text,
        subtitle: [
          '${save.ai.label(context.l10n)} · ${OmiDateFormat.of(context).timestamp(save.createdAt)}',
          if (!save.canChange) context.l10n.aiSavesKnownBefore,
          if (save.state == AiSaveState.waiting && save.quote != null) context.l10n.aiSavesQuote(save.quote!),
        ].join('\n'),
        onTap: onTap,
        trailing: trailing,
      );

  /// A waiting save shows its words, where they came from, and the answer right under them.
  Widget _waitingRow(BuildContext context, AiSave save) {
    final l10n = context.l10n;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _row(context, save, onTap: () => _edit(save)),
        Padding(
          padding: const EdgeInsets.fromLTRB(OmiSpacing.md, 0, OmiSpacing.md, OmiSpacing.md),
          child: Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: [
              _button('ai_save_discard_${save.id}', l10n.aiSavesDiscard, save, () => _undo(save), tertiary: true),
              const SizedBox(width: OmiSpacing.sm),
              _button('ai_save_keep_${save.id}', l10n.aiSavesKeep, save,
                  () => _change(save, () => widget.service.keep(save))),
            ],
          ),
        ),
      ],
    );
  }

  Widget _button(String key, String label, AiSave save, VoidCallback onPressed, {bool tertiary = false}) => OmiButton(
        key: ValueKey(key),
        label: label,
        size: OmiButtonSize.compact,
        variant: tertiary ? OmiButtonVariant.tertiary : OmiButtonVariant.secondary,
        onPressed: _busy.contains(save.id) ? null : onPressed,
      );
}

/// What the edit sheet decided: new text, or undo when [text] is null.
class _EditResult {
  const _EditResult(this.text);

  final String? text;
}

class _EditSaveSheet extends StatefulWidget {
  const _EditSaveSheet({required this.save});

  final AiSave save;

  @override
  State<_EditSaveSheet> createState() => _EditSaveSheetState();
}

class _EditSaveSheetState extends State<_EditSaveSheet> {
  late final _text = TextEditingController(text: widget.save.text);

  bool get _dirty => _text.text.trim() != widget.save.text;

  @override
  void dispose() {
    _text.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final save = widget.save;
    final waiting = save.state == AiSaveState.waiting;
    final secondary = OmiType.subhead.copyWith(color: OmiColors.textSecondary);
    return OmiEditSheet(
      title: l10n.aiSavesEdit,
      isDirty: _dirty,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            decoration: BoxDecoration(
              color: OmiColors.surface2,
              borderRadius: OmiRadius.mdAll,
              border: Border.all(color: OmiColors.border),
            ),
            child: TextField(
              key: const ValueKey('ai_save_text'),
              controller: _text,
              minLines: 2,
              maxLines: 6,
              maxLength: 500,
              style: OmiType.body,
              onChanged: (_) => setState(() {}),
              decoration: const InputDecoration(
                counterText: '',
                border: InputBorder.none,
                contentPadding: EdgeInsets.all(OmiSpacing.md),
              ),
            ),
          ),
          const SizedBox(height: OmiSpacing.md),
          Text(
            [
              save.ai.label(l10n),
              if (save.topic case final topic?) topic,
              OmiDateFormat.of(context).dateTime(save.createdAt),
            ].join(' · '),
            style: secondary,
          ),
          if (save.quote case final quote?) ...[
            const SizedBox(height: OmiSpacing.xs),
            Text(l10n.aiSavesQuote(quote), style: secondary),
          ],
          const SizedBox(height: OmiSpacing.xl),
          OmiButton(
            key: const ValueKey('ai_save_submit'),
            label: waiting ? l10n.aiSavesKeep : l10n.save,
            expand: true,
            onPressed: _text.text.trim().isEmpty || !(waiting || _dirty)
                ? null
                : () => Navigator.of(context).pop(_EditResult(_text.text.trim())),
          ),
          const SizedBox(height: OmiSpacing.xs),
          OmiButton.destructive(
            key: const ValueKey('ai_save_undo'),
            label: waiting ? l10n.aiSavesDiscard : l10n.undo,
            expand: true,
            onPressed: () => Navigator.of(context).pop(const _EditResult(null)),
          ),
        ],
      ),
    );
  }
}
