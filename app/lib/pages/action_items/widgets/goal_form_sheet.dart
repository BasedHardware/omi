import 'dart:async';

import 'package:flutter/material.dart';

import 'package:intl/intl.dart';
import 'package:intl/number_symbols_data.dart' show numberFormatSymbols;

import 'package:omi/backend/http/api/goals.dart';
import 'package:omi/providers/goals_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// What the goal sheet saves.
/// Saves the goal; resolves false when the save failed, and the sheet then stays open with what the
/// reader typed (ux-contract §17.3).
typedef GoalSaveCallback = FutureOr<bool> Function(String title, double current, double target, String? emoji);

/// Opens the one goal sheet (Home and the Tasks page share it): a new goal, or [goal] for editing.
/// Cancel and Save are explicit, unsaved edits are guarded, and Delete (edit mode) is immediate
/// with Undo through [onDelete].
Future<void> showGoalFormSheet(
  BuildContext context, {
  Goal? goal,
  required GoalSaveCallback onSave,
  VoidCallback? onDelete,
  List<String> emojiChoices = const [],
  String? initialEmoji,
}) {
  return showOmiEditSheet<void>(
    context: context,
    builder: (_) => GoalFormSheet(
      goal: goal,
      onSave: onSave,
      onDelete: onDelete,
      emojiChoices: emojiChoices,
      initialEmoji: initialEmoji,
    ),
  );
}

/// Deletes [goal] at once and offers Undo (docs/ux-contract.md §4, D5): no confirmation dialog.
/// [onDeleted] runs once the delete has committed on the server.
Future<void> deleteGoalWithUndo(
  BuildContext context,
  GoalsProvider provider,
  Goal goal, {
  VoidCallback? onDeleted,
}) async {
  OmiHaptics.medium();
  provider.stageDeleteGoal(goal.id);
  final undone = await OmiFeedback.undo(
    context,
    context.l10n.goalDeleted,
    onUndo: () => provider.undoStagedGoalDelete(goal.id),
  );
  if (undone) return;
  final deleted = await provider.commitStagedGoalDelete(goal.id);
  if (deleted) {
    onDeleted?.call();
    return;
  }
  // The goal is back in the list; say why, where the reader is looking (ux-contract §17.4).
  if (!context.mounted) return;
  OmiFeedback.error(
    context,
    context.l10n.goalDeleteFailed,
    actionLabel: context.l10n.tryAgain,
    onAction: () {
      if (context.mounted) unawaited(deleteGoalWithUndo(context, provider, goal, onDeleted: onDeleted));
    },
  );
}

/// Validate the entire number before removing separators. A space in a fraction or a mix of
/// three- and two-digit groups is not a valid thousands separator.
final _groupedNumber = RegExp(r'^([+-]?[1-9]\d{0,2}([., ])(?:\d{3}\2)*\d{3})(?:(?!\2)[.,](\d*))?$');
final _indianNumber = RegExp(r'^[+-]?[1-9]\d?(?:,\d{2})+,\d{3}(?:\.\d*)?$');
final _nonBreakingSpace = RegExp(r'[\u00a0\u202f]');

/// A leading zero is never a group: `0,125` is always a decimal.
final _ambiguousComma = RegExp(r'^[+-]?[1-9]\d{0,2},\d{3}$');

/// The keypad follows the phone, not the app language. If intl falls back from en_DE to en,
/// guessing that the comma groups thousands would turn 42,195 into 42195.
bool? _phoneUsesDecimalComma() {
  final device = WidgetsBinding.instance.platformDispatcher.locale;
  final region = device.countryCode;
  final requested = region == null ? device.toString() : '${device.languageCode}_$region';
  final locale = Intl.verifiedLocale(requested, NumberFormat.localeExists, onFailure: (_) => 'en');
  final isComma = NumberFormat.decimalPattern(locale).symbols.DECIMAL_SEP == ',';
  if (region == null || locale == requested) return isComma;

  // A language-only fallback is unsafe for grouping (en_DE). Keep decimal-comma defaults
  // such as de_DE, unless the region has a conflicting format (fr_US or de_GB).
  if (!isComma) return null;
  final conflicts = numberFormatSymbols.entries.any(
    (entry) => entry.key.endsWith('_$region') && entry.value.DECIMAL_SEP != ',',
  );
  return conflicts ? null : true;
}

/// Reads a number as typed; null when it is invalid or ambiguous. A lone point remains decimal.
double? _parseTypedNumber(String text) {
  final typed = text.trim().replaceAll(_nonBreakingSpace, ' ');
  final plain = double.tryParse(typed);
  if (plain != null) return plain.isFinite ? plain : null;

  String normalized;
  if (_ambiguousComma.hasMatch(typed)) {
    final decimalComma = _phoneUsesDecimalComma();
    if (decimalComma == null) return null;
    normalized = typed.replaceFirst(',', decimalComma ? '.' : '');
  } else if (_indianNumber.hasMatch(typed)) {
    normalized = typed.replaceAll(',', '');
  } else {
    final grouped = _groupedNumber.firstMatch(typed);
    normalized = grouped == null
        ? typed.replaceFirst(',', '.')
        : '${grouped[1]!.replaceAll(grouped[2]!, '')}.${grouped[3] ?? ''}';
  }
  final value = double.tryParse(normalized);
  return value != null && value.isFinite ? value : null;
}

class GoalFormSheet extends StatefulWidget {
  const GoalFormSheet({
    super.key,
    this.goal,
    required this.onSave,
    this.onDelete,
    this.emojiChoices = const [],
    this.initialEmoji,
  });

  /// Null creates a goal.
  final Goal? goal;
  final GoalSaveCallback onSave;

  /// Shown as a trailing delete control in edit mode. Called after the sheet closes.
  final VoidCallback? onDelete;

  /// When not empty (and editing), an icon row lets the reader pick one.
  final List<String> emojiChoices;
  final String? initialEmoji;

  @override
  State<GoalFormSheet> createState() => _GoalFormSheetState();
}

class _GoalFormSheetState extends State<GoalFormSheet> {
  late final TextEditingController _titleController;
  late final TextEditingController _currentController;
  late final TextEditingController _targetController;
  late final String _initialTitle;
  late final String _initialCurrent;
  late final String _initialTarget;
  String? _emoji;

  bool get _isEditing => widget.goal != null;

  // Both fields are parsed on every save, even when only the title or icon changed.
  static String _rawNum(double v) => v == v.roundToDouble() ? v.toStringAsFixed(0) : v.toString();

  @override
  void initState() {
    super.initState();
    final goal = widget.goal;
    _initialTitle = goal?.title ?? '';
    _initialCurrent = goal == null ? '0' : _rawNum(goal.currentValue);
    _initialTarget = goal == null ? '100' : _rawNum(goal.targetValue);
    _titleController = TextEditingController(text: _initialTitle);
    _currentController = TextEditingController(text: _initialCurrent);
    _targetController = TextEditingController(text: _initialTarget);
    _emoji = widget.initialEmoji;
  }

  @override
  void dispose() {
    _titleController.dispose();
    _currentController.dispose();
    _targetController.dispose();
    super.dispose();
  }

  bool get _isDirty =>
      _titleController.text.trim() != _initialTitle.trim() ||
      _currentController.text.trim() != _initialCurrent ||
      _targetController.text.trim() != _initialTarget ||
      _emoji != widget.initialEmoji;

  bool _saving = false;
  bool _saveFailed = false;

  /// The sheet closes once the save succeeded. A failed save keeps it open with what the reader
  /// typed and says so, with Try Again (ux-contract §17.3).
  Future<void> _save() async {
    final title = _titleController.text.trim();
    if (title.isEmpty || _saving) return;
    // An empty field keeps the old value or the default. Text that is no number is a failed save, never
    // some other number (ux-contract §17.2).
    final current = _currentController.text.trim().isEmpty
        ? widget.goal?.currentValue ?? 0
        : _parseTypedNumber(_currentController.text);
    final target = _targetController.text.trim().isEmpty
        ? widget.goal?.targetValue ?? 100
        : _parseTypedNumber(_targetController.text);
    if (current == null || target == null) {
      setState(() => _saveFailed = true);
      return;
    }
    setState(() {
      _saving = true;
      _saveFailed = false;
    });
    var saved = false;
    try {
      saved = await widget.onSave(title, current, target, _emoji);
    } catch (_) {
      saved = false;
    }
    if (!mounted) return;
    setState(() {
      _saving = false;
      _saveFailed = !saved;
    });
    if (saved) Navigator.pop(context);
    // A failed save is said inside the sheet: a toast on the page's messenger sits under this modal
    // route, where the reader cannot see it (ux-contract §17).
  }

  void _delete() {
    Navigator.pop(context);
    widget.onDelete?.call();
  }

  Widget _field(String label, TextEditingController controller, {bool number = false, bool autofocus = false}) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(label, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
        const SizedBox(height: OmiSpacing.xs),
        TextField(
          controller: controller,
          autofocus: autofocus,
          keyboardType: number ? const TextInputType.numberWithOptions(decimal: true) : TextInputType.text,
          onChanged: (_) => setState(() {}),
          style: OmiType.callout,
          cursorColor: OmiColors.accent,
          decoration: InputDecoration(
            filled: true,
            fillColor: OmiColors.surface2,
            contentPadding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: 14),
            border: const OutlineInputBorder(borderRadius: OmiRadius.mdAll, borderSide: BorderSide.none),
          ),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return OmiEditSheet(
      title: _isEditing ? l10n.editGoal : l10n.addGoal,
      isDirty: _isDirty,
      actions: [
        if (_isEditing && widget.onDelete != null)
          OmiIconButton(
            icon: const Icon(Icons.delete_outline),
            label: l10n.deleteGoal,
            isDestructive: true,
            onPressed: _delete,
          ),
      ],
      child: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (_isEditing && widget.emojiChoices.isNotEmpty) ...[
              Text(l10n.icon, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
              const SizedBox(height: OmiSpacing.xs),
              SizedBox(
                height: kOmiMinTapTarget,
                child: ListView.separated(
                  scrollDirection: Axis.horizontal,
                  itemCount: widget.emojiChoices.length,
                  separatorBuilder: (_, __) => const SizedBox(width: OmiSpacing.xs),
                  itemBuilder: (context, index) {
                    final emoji = widget.emojiChoices[index];
                    final selected = emoji == _emoji;
                    return Semantics(
                      button: true,
                      selected: selected,
                      label: emoji,
                      child: GestureDetector(
                        onTap: () {
                          OmiHaptics.selection();
                          setState(() => _emoji = emoji);
                        },
                        child: Container(
                          width: kOmiMinTapTarget,
                          height: kOmiMinTapTarget,
                          decoration: BoxDecoration(
                            color: selected ? OmiColors.surface3 : OmiColors.surface2,
                            borderRadius: OmiRadius.mdAll,
                            border: selected ? Border.all(color: OmiColors.textSecondary, width: 2) : null,
                          ),
                          alignment: Alignment.center,
                          child: ExcludeSemantics(child: Text(emoji, style: OmiType.title3)),
                        ),
                      ),
                    );
                  },
                ),
              ),
              const SizedBox(height: OmiSpacing.md),
            ],
            _field(l10n.goalTitle, _titleController, autofocus: true),
            const SizedBox(height: OmiSpacing.md),
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(child: _field(l10n.current, _currentController, number: true)),
                const SizedBox(width: OmiSpacing.md),
                Expanded(child: _field(l10n.target, _targetController, number: true)),
              ],
            ),
            if (_saveFailed)
              OmiPartialNotice(
                key: const Key('goal_save_failed'),
                message: l10n.goalSaveFailed,
                onRetry: _save,
              ),
            const SizedBox(height: OmiSpacing.xl),
            Row(
              children: [
                Expanded(
                  child: OmiButton.secondary(label: l10n.cancel, expand: true, onPressed: () => Navigator.pop(context)),
                ),
                const SizedBox(width: OmiSpacing.sm),
                Expanded(
                  child: OmiButton(
                    key: const Key('goal_save_button'),
                    label: _isEditing ? l10n.save : l10n.addGoal,
                    expand: true,
                    isLoading: _saving,
                    onPressed: _titleController.text.trim().isEmpty ? null : _save,
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
