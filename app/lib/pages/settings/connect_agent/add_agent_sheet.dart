import 'package:flutter/material.dart';

import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Asks for the name of an agent that is not on the list (Claude Code, Codex, Cursor, a person's
/// own agent). Resolves the trimmed name, or null when closed. The caller decides what the name
/// means: a listed agent, ChatGPT, Claude or Muse opens that agent's own path, a name already in
/// use is refused, and anything else becomes a new agent with its own key.
Future<String?> showAddAgentSheet(BuildContext context, {required Set<String> takenNames}) {
  return showOmiSheet<String>(
    context: context,
    title: context.l10n.connectAgentAddTitle,
    builder: (context) => AddAgentSheet(takenNames: takenNames),
  );
}

class AddAgentSheet extends StatefulWidget {
  const AddAgentSheet({super.key, required this.takenNames});

  /// Lowercase names of agents that already hold a key.
  final Set<String> takenNames;

  @override
  State<AddAgentSheet> createState() => _AddAgentSheetState();
}

class _AddAgentSheetState extends State<AddAgentSheet> {
  final _controller = TextEditingController();
  String? _error;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _submit() {
    final l10n = context.l10n;
    final name = _controller.text.trim();
    final problem = agentNameProblem(name);
    final error = switch (problem) {
      AgentNameProblem.empty => l10n.connectAgentAddNameEmpty,
      AgentNameProblem.tooLong => l10n.connectAgentAddNameTooLong(maxAgentNameLength),
      AgentNameProblem.reserved => l10n.connectAgentAddNameReserved,
      null => widget.takenNames.contains(name.toLowerCase()) ? l10n.connectAgentAddNameTaken(name) : null,
    };
    if (error != null) {
      setState(() => _error = error);
      return;
    }
    Navigator.of(context).pop(name);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(l10n.connectAgentAddBody, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
          const SizedBox(height: OmiSpacing.lg),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.xs),
            decoration: BoxDecoration(
              color: OmiColors.surface2,
              borderRadius: OmiRadius.mdAll,
              border: Border.all(color: _error == null ? OmiColors.border : OmiColors.danger),
            ),
            child: TextField(
              key: const ValueKey('add_agent_name'),
              controller: _controller,
              autofocus: true,
              maxLength: maxAgentNameLength,
              textCapitalization: TextCapitalization.words,
              textInputAction: TextInputAction.done,
              onSubmitted: (_) => _submit(),
              onChanged: (_) {
                if (_error != null) setState(() => _error = null);
              },
              style: OmiType.callout,
              cursorColor: OmiColors.accent,
              decoration: InputDecoration(
                counterText: '',
                border: InputBorder.none,
                hintText: l10n.connectAgentAddHint,
                hintStyle: OmiType.callout.copyWith(color: OmiColors.textTertiary),
              ),
            ),
          ),
          if (_error != null) ...[
            const SizedBox(height: OmiSpacing.xs),
            Text(_error!, style: OmiType.footnote.copyWith(color: OmiColors.danger)),
          ],
          const SizedBox(height: OmiSpacing.lg),
          OmiButton(
            key: const ValueKey('add_agent_continue'),
            label: l10n.continueButton,
            expand: true,
            onPressed: _submit,
          ),
          const SizedBox(height: OmiSpacing.md),
        ],
      ),
    );
  }
}
