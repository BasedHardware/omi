import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

class ConversationDisplaySettings extends StatefulWidget {
  const ConversationDisplaySettings({super.key});

  @override
  State<ConversationDisplaySettings> createState() => _ConversationDisplaySettingsState();
}

class _ConversationDisplaySettingsState extends State<ConversationDisplaySettings> {
  @override
  void initState() {
    super.initState();
    PlatformManager.instance.analytics.conversationDisplaySettingsOpened();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: OmiPageBar(leading: const OmiBackButton(), title: Text(context.l10n.conversationDisplay)),
      body: Consumer<ConversationProvider>(
        builder: (context, provider, child) {
          return ListView(
            padding: const EdgeInsets.all(OmiSpacing.md),
            children: [
              OmiSettingsGroup(
                header: context.l10n.visibility,
                headerSubtitle: context.l10n.visibilitySubtitle,
                children: [
                  OmiSettingsRow.toggle(
                    title: context.l10n.showDiscardedConversations,
                    subtitle: context.l10n.showDiscardedConversationsDesc,
                    value: provider.showDiscardedConversations,
                    onChanged: (_) {
                      provider.toggleDiscardConversations();
                      PlatformManager.instance.analytics.showDiscardedConversationsToggled(
                        provider.showDiscardedConversations,
                      );
                    },
                  ),
                ],
              ),
            ],
          );
        },
      ),
    );
  }
}
