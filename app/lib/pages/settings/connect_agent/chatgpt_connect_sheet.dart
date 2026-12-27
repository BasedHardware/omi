import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:device_info_plus/device_info_plus.dart';
import 'package:url_launcher/url_launcher.dart';

import 'package:omi/pages/settings/connect_agent/agents_controller.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/connect_agent/disconnect_agent_button.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

/// Connects ChatGPT in two steps: Omi's approved listing, where the person signs in, then one message that makes
/// that chat answer the pendant button. One button opens whichever comes next, and the sheet closes with `true`
/// once ChatGPT takes the button.
///
/// A grant that is missing access ([AgentLink.needsReconnect]) is still live, so the sheet offers Disconnect for it.
Future<bool?> showChatGptConnectSheet(BuildContext context, AgentsController agents) {
  return showOmiSheet<bool>(context: context, builder: (context) => ChatGptConnectSheet(agents: agents));
}

class ChatGptConnectSheet extends StatefulWidget {
  const ChatGptConnectSheet({super.key, required this.agents});

  final AgentsController agents;

  @override
  State<ChatGptConnectSheet> createState() => _ChatGptConnectSheetState();
}

class _ChatGptConnectSheetState extends State<ChatGptConnectSheet> with ClosesWhenSetUp {
  @override
  AgentsController get agents => widget.agents;

  @override
  bool isSetUp(AgentConnections connections) =>
      connections.takesButton(HostedAgent.chatGpt) && _link == AgentLink.connected;

  AgentLink? get _link => agents.connections?.linkOf(HostedAgent.chatGpt);

  Future<void> _open() async {
    final l10n = context.l10n;
    var url = chatGptDirectoryUrl;
    var mode = LaunchMode.externalApplication;
    var opened = false;
    if (_link == AgentLink.connected) {
      try {
        final setup = await agents.service.buttonSetup(HostedAgent.chatGpt);
        if (!mounted) return;
        // The page opens with the message typed in; the copy is for a page that did not keep it.
        await OmiClipboard.copy(context, setup.message, what: l10n.chatAppsMessage);
        url = Uri.parse(setup.url);
        if (defaultTargetPlatform == TargetPlatform.android) {
          opened = await _openInApp(setup.appUrl);
          // Without the app, a tab over Omi: closing it leads back to this sheet.
          mode = LaunchMode.inAppBrowserView;
        }
      } catch (error) {
        Logger.debug('Loading the ChatGPT setup failed: ${error.runtimeType}');
        if (!mounted) return;
        OmiFeedback.error(context, l10n.connectAgentActionFailed, actionLabel: l10n.tryAgain, onAction: _open);
        return;
      }
    }
    if (!opened) opened = await launchUrl(url, mode: mode);
    if (!mounted) return;
    if (opened) {
      agents.expectChange();
    } else {
      OmiFeedback.error(context, l10n.chatAppsCouldNotOpen(chatGptBrandName));
    }
  }

  /// Opens the chat in the ChatGPT app, where most people are signed in already; false without that app.
  ///
  /// Android 10 cannot refuse a browser here. The app does not run there, so it goes to the browser's own link.
  Future<bool> _openInApp(String? appUrl) async {
    if (appUrl == null) return false;
    try {
      if ((await DeviceInfoPlugin().androidInfo).version.sdkInt < 30) return false;
      return await launchUrl(Uri.parse(appUrl), mode: LaunchMode.externalNonBrowserApplication);
    } on PlatformException {
      return false;
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          AgentSetupHeader(agent: HostedAgent.chatGpt, title: l10n.connectChatGptTitle),
          AgentSetupStep(
            number: 1,
            title: l10n.connectChatGptStepApprove,
            done: _link == AgentLink.connected,
          ),
          const SizedBox(height: OmiSpacing.md),
          AgentSetupStep(number: 2, title: l10n.connectChatGptStepSend),
          const SizedBox(height: OmiSpacing.xl),
          OmiButton(
            key: const ValueKey('connect_chatgpt_open'),
            label: l10n.openChatGpt,
            expand: true,
            onPressed: _open,
          ),
          if (_link == AgentLink.needsReconnect) ...[
            const SizedBox(height: OmiSpacing.xs),
            DisconnectAgentButton(
              agents: agents,
              agent: HostedAgent.chatGpt,
              onDisconnected: () => Navigator.of(context).pop(),
            ),
          ],
          const SizedBox(height: OmiSpacing.md),
        ],
      ),
    );
  }
}
