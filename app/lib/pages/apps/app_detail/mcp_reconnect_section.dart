import 'dart:async';

import 'package:flutter/material.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/pages/apps/app_detail/widgets/app_preview_gallery.dart';
import 'package:omi/services/integrations/connection_wait.dart';
import 'package:omi/services/integrations/integration_oauth.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Reconnects an MCP app whose stored sign-in the server reported as refused.
///
/// The page shows it only while that mark is set, so the mark being gone from a fresh
/// read is the proof that the new sign-in worked; opening the browser is not.
class McpReconnectSection extends StatefulWidget {
  const McpReconnectSection({
    super.key,
    required this.app,
    required this.readApp,
    required this.authorizeServer,
    required this.onReconnected,
  });

  final App app;
  final Future<App?> Function() readApp;
  final Future<String?> Function(String appId) authorizeServer;
  final ValueChanged<App> onReconnected;

  @override
  State<McpReconnectSection> createState() => _McpReconnectSectionState();
}

class _McpReconnectSectionState extends State<McpReconnectSection> with WidgetsBindingObserver {
  ConnectionWait? _wait;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _wait?.cancel();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _wait?.refresh();
  }

  /// The button spins until the browser opens, then stays tappable: a reader who closes the
  /// browser early can start over, which retires the previous wait.
  Future<void> _reconnect() async {
    final uid = SharedPreferencesUtil().uid;
    bool current() => mounted && SharedPreferencesUtil().uid == uid;
    _wait?.cancel();
    final opened = await launchIntegrationOAuth(() => widget.authorizeServer(widget.app.id), isCurrent: current);
    if (!mounted || !current()) return;
    if (!opened) {
      OmiFeedback.error(context, context.l10n.mcpConnectionFailed);
      return;
    }
    unawaited(_waitForSignIn(current));
  }

  Future<void> _waitForSignIn(bool Function() current) async {
    App? fresh;
    final wait = _wait = ConnectionWait(
      isCurrent: current,
      probe: () async {
        fresh = await widget.readApp();
        return fresh == null || fresh!.needsMcpSignIn ? ConnectionProbe.pending : ConnectionProbe.connected;
      },
    );
    final outcome = await wait.start();
    if (!mounted || outcome != ConnectionWaitOutcome.connected) return;
    OmiFeedback.confirm(context, context.l10n.mcpServerConnected(fresh!.chatTools?.length ?? 0));
    widget.onReconnected(fresh!);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Column(
      children: [
        AppDetailNotice(icon: FontAwesomeIcons.circleInfo, text: l10n.mcpSignInNeeded),
        const SizedBox(height: 10),
        OmiButton.secondary(
          key: const Key('app-mcp-reconnect'),
          label: l10n.reconnect,
          size: OmiButtonSize.compact,
          onPressed: _reconnect,
        ),
      ],
    );
  }
}
