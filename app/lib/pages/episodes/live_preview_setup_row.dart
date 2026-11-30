import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/services/live_preview/live_preview_setup.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Mounted by the live page only for this device's local preview when no
/// engine could start. Keep the native prompt scoped to the visible route.
class LivePreviewSetupRow extends StatefulWidget {
  const LivePreviewSetupRow({super.key, required this.active, this.setup});

  final bool active;
  final LivePreviewSetup? setup;

  @override
  State<LivePreviewSetupRow> createState() => _LivePreviewSetupRowState();
}

class _LivePreviewSetupRowState extends State<LivePreviewSetupRow> with WidgetsBindingObserver {
  LivePreviewSetup get _setup => widget.setup ?? LivePreviewSetup.instance;
  bool _checking = false;
  bool _current = false;
  LivePreviewPermission _status = LivePreviewPermission.unknown;

  bool get _visible {
    final lifecycle = WidgetsBinding.instance.lifecycleState;
    return mounted && widget.active && _current && (lifecycle == null || lifecycle == AppLifecycleState.resumed);
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _current = ModalRoute.isCurrentOf(context) != false;
    _scheduleCheck();
  }

  @override
  void didUpdateWidget(covariant LivePreviewSetupRow oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.active == oldWidget.active) return;
    _status = LivePreviewPermission.unknown;
    _scheduleCheck();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _scheduleCheck();
  }

  void _scheduleCheck() {
    if (!_visible || !_setup.supported) return;
    WidgetsBinding.instance.addPostFrameCallback((_) => unawaited(_check()));
    WidgetsBinding.instance.ensureVisualUpdate();
  }

  Future<void> _check() async {
    if (!_visible || _checking) return;
    _checking = true;
    try {
      var status = LivePreviewPermission.unknown;
      if (await _setup.enabled() && _visible) {
        status = await _setup.permission();
        if (!_visible) return;
        if (status == LivePreviewPermission.notDetermined) {
          status = await _setup.requestFromLivePage();
        } else if (status == LivePreviewPermission.authorized) {
          unawaited(_setup.prepareAsset());
        }
      }
      if (mounted && widget.active) setState(() => _status = status);
    } finally {
      _checking = false;
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (!widget.active || _status != LivePreviewPermission.blocked) return const SizedBox.shrink();
    return Align(
      alignment: AlignmentDirectional.centerStart,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md),
        child: OmiButton.tertiary(
          key: const Key('live_preview_turn_on_live_text'),
          label: context.l10n.livePreviewTurnOnLiveText,
          size: OmiButtonSize.compact,
          onPressed: () => openLivePreviewSettings(context, _setup),
        ),
      ),
    );
  }
}

/// Open iOS app Settings from the two live speech permission affordances.
Future<void> openLivePreviewSettings(BuildContext context, LivePreviewSetup setup) async {
  if (await setup.openSettings() || !context.mounted) return;
  OmiFeedback.error(
    context,
    context.l10n.somethingWentWrong,
    actionLabel: context.l10n.tryAgain,
    onAction: () => openLivePreviewSettings(context, setup),
  );
}
