import 'dart:async';

import 'package:flutter/material.dart';

import 'package:url_launcher/url_launcher.dart';

import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/services/agent_connect/ai_saves.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Proves the connection: the person writes one thing, one tap saves it and opens their AI with a
/// question about it, and this page turns green when the server has seen that AI read Omi.
class AiProofStep extends StatefulWidget {
  const AiProofStep({super.key, required this.onDone, required this.onPickAi, this.service = const AiSavesService()});

  final VoidCallback onDone;

  /// Back to the list of AIs, when none is connected.
  final VoidCallback onPickAi;
  final AiSavesService service;

  static const pollEvery = Duration(seconds: 3);

  @override
  State<AiProofStep> createState() => _AiProofStepState();
}

class _AiProofStepState extends State<AiProofStep> with WidgetsBindingObserver {
  final _text = TextEditingController();
  Timer? _timer;
  List<AiConnection>? _connections;

  /// When each AI had last read Omi as this page opened: only a newer read is proof.
  Map<String, DateTime?>? _before;
  AiConnection? _reader;
  bool _failed = false;
  bool _loading = false;
  bool _saving = false;
  bool _asked = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _load();
    _timer = Timer.periodic(AiProofStep.pollEvery, (_) => _load());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _timer?.cancel();
    _text.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _load();
  }

  Future<void> _load() async {
    if (_loading || _reader != null) return;
    _loading = true;
    try {
      final rows = [...(await widget.service.connections()).where((row) => row.canRead)];
      if (!mounted) return;
      final before = _before ??= {for (final row in rows) row.id: row.lastRead};
      final reader = rows.where((row) => row.lastRead != null && row.lastRead != before[row.id]).firstOrNull;
      setState(() {
        _connections = rows;
        _failed = false;
        _reader = reader;
      });
      if (reader != null) {
        _timer?.cancel();
        OmiHaptics.success();
      }
    } catch (_) {
      if (mounted) setState(() => _failed = _connections == null);
    } finally {
      _loading = false;
    }
  }

  /// The AI to open: one that opens with the question typed in, if there is one.
  AiConnection? get _target {
    final rows = _connections ?? const [];
    return rows.where((row) => row.ai.promptUrl('') != null).firstOrNull ?? rows.firstOrNull;
  }

  Future<void> _ask(AiConnection target) async {
    final l10n = context.l10n;
    FocusManager.instance.primaryFocus?.unfocus();
    if (!_asked) {
      setState(() => _saving = true);
      try {
        await widget.service.remember(_text.text.trim());
      } catch (_) {
        if (!mounted) return;
        setState(() => _saving = false);
        OmiFeedback.error(context, l10n.aiProofSaveFailed);
        return;
      }
      if (!mounted) return;
      setState(() {
        _saving = false;
        _asked = true;
      });
    }
    final name = target.ai.label(l10n);
    final url = target.ai.promptUrl(l10n.aiProofQuestion);
    if (url == null) {
      await OmiClipboard.copy(context, l10n.aiProofQuestion);
    } else if (!await launchUrl(url, mode: LaunchMode.externalApplication) && mounted) {
      OmiFeedback.error(context, l10n.chatAppsCouldNotOpen(name));
    }
  }

  Future<void> _allowSaving(bool allowed) async {
    final reader = _reader!;
    try {
      final rows = await widget.service.setCanSave(reader.id, allowed);
      if (mounted) setState(() => _reader = rows.where((row) => row.id == reader.id).firstOrNull ?? reader);
    } catch (_) {
      if (mounted) OmiFeedback.error(context, context.l10n.connectAgentActionFailed);
    }
  }

  @override
  Widget build(BuildContext context) {
    return OnboardingStep(
      card: OnboardingCard(
        padding: const EdgeInsets.fromLTRB(OmiSpacing.xl, OmiSpacing.xl, OmiSpacing.xl, OmiSpacing.xs),
        crossAxisAlignment: CrossAxisAlignment.stretch,
        content: _content(context),
        footer: [const SizedBox(height: OmiSpacing.lg), ..._footer(context)],
      ),
    );
  }

  Widget _title(String text) =>
      Semantics(header: true, child: Text(text, style: OmiType.title1, textAlign: TextAlign.center));

  Widget _detail(String text) => Padding(
        padding: const EdgeInsets.only(top: OmiSpacing.sm),
        child: Text(
          text,
          style: OmiType.callout.copyWith(color: OmiColors.textSecondary),
          textAlign: TextAlign.center,
        ),
      );

  List<Widget> _content(BuildContext context) {
    final l10n = context.l10n;
    final reader = _reader;
    if (reader != null) {
      final name = reader.ai.label(l10n);
      return [
        Center(child: AgentLogo(reader.ai.logo, size: 56)),
        const SizedBox(height: OmiSpacing.md),
        Center(child: Icon(Icons.check_circle, size: 28, color: OmiColors.success)),
        const SizedBox(height: OmiSpacing.sm),
        Semantics(liveRegion: true, child: _title(l10n.aiProofRead(name))),
        _detail(l10n.aiProofReadDetail(name)),
        const SizedBox(height: OmiSpacing.xl),
        OmiSettingsGroup(
          children: [
            OmiSettingsRow.toggle(
              key: const Key('ai_proof_let_save'),
              title: l10n.aiSavesLetSave(name),
              subtitle: l10n.aiSavesLetSaveDetail,
              value: reader.canSave,
              onChanged: _allowSaving,
            ),
          ],
        ),
      ];
    }
    final target = _target;
    if (_connections == null) {
      return [
        _title(l10n.aiProofTitle),
        const SizedBox(height: OmiSpacing.xl),
        _failed
            ? OmiErrorState(message: l10n.connectAgentLoadFailed, onRetry: _load, retryLabel: l10n.tryAgain)
            : const Center(child: OmiSpinner()),
      ];
    }
    if (target == null) return [_title(l10n.aiProofNotConnected)];
    final name = target.ai.label(l10n);
    return [
      Center(child: AgentLogo(target.ai.logo, size: 56)),
      const SizedBox(height: OmiSpacing.md),
      _title(l10n.aiProofTitle),
      if (_asked) ...[
        const SizedBox(height: OmiSpacing.lg),
        const Center(child: OmiSpinner()),
        _detail(l10n.aiProofWaiting(name)),
        if (target.ai.promptUrl('') == null) _detail(l10n.aiProofCopied(name)),
      ] else ...[
        _detail(l10n.aiProofBody(name)),
        const SizedBox(height: OmiSpacing.lg),
        Container(
          decoration: BoxDecoration(
            color: OmiColors.surface1,
            borderRadius: OmiRadius.lgAll,
            border: Border.all(color: OmiColors.border),
          ),
          child: TextField(
            key: const Key('ai_proof_text'),
            controller: _text,
            minLines: 2,
            maxLines: 4,
            maxLength: 300,
            style: OmiType.body,
            textCapitalization: TextCapitalization.sentences,
            textInputAction: TextInputAction.done,
            onChanged: (_) => setState(() {}),
            decoration: InputDecoration(
              counterText: '',
              hintText: l10n.aiProofExample,
              hintStyle: OmiType.body.copyWith(color: OmiColors.textTertiary),
              border: InputBorder.none,
              contentPadding: const EdgeInsets.all(OmiSpacing.lg),
            ),
          ),
        ),
      ],
    ];
  }

  List<Widget> _footer(BuildContext context) {
    final l10n = context.l10n;
    if (_reader != null) {
      return [OmiButton(key: const Key('ai_proof_done'), label: l10n.done, expand: true, onPressed: widget.onDone)];
    }
    final target = _target;
    final name = target?.ai.label(l10n) ?? '';
    return [
      if (_connections != null && target == null)
        OmiButton(
          key: const Key('ai_proof_pick'),
          label: l10n.aiProofPickAi,
          expand: true,
          onPressed: widget.onPickAi,
        ),
      if (target != null)
        OmiButton(
          key: const Key('ai_proof_ask'),
          label: _asked
              ? l10n.aiProofAskAgain(name)
              : (target.ai.promptUrl('') == null ? l10n.aiProofCopy : l10n.aiProofAsk(name)),
          expand: true,
          isLoading: _saving,
          onPressed: _saving || (!_asked && _text.text.trim().isEmpty) ? null : () => _ask(target),
        ),
      OmiButton(
        key: const Key('ai_proof_skip'),
        variant: OmiButtonVariant.tertiary,
        label: l10n.skip,
        expand: true,
        onPressed: widget.onDone,
      ),
    ];
  }
}
