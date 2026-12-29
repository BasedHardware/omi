import 'dart:async';

import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/chat/chat_route.dart';
import 'package:omi/pages/chat/page.dart';
import 'package:omi/pages/home/widgets/home_tab_switcher.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/home_bottom_bar.dart';

/// The foot of a pushed page's side rail on iPhone Duo, the same as Home's own: Home and Tasks, then
/// Ask Omi nearest the thumb. Passed to [OmiPanes]; docs/ux-contract.md §1, "Side rail".
List<Widget> pageRailFoot(BuildContext context) => [
      const PageRailTabs(),
      if (!OmiPanes.askOmiBeside(context))
        OmiRailPrimaryButton(
          key: const Key('page_rail_ask_omi'),
          icon: const FaIcon(kAskOmiGlyph, size: 21),
          label: context.l10n.askOmi,
          onPressed: () {
            OmiHaptics.selection();
            PlatformManager.instance.analytics.bottomNavigationTabClicked('Chat');
            unawaited(openChatSheet<void>(context, const ChatPage(isPivotBottom: false)));
          },
        ),
    ];

/// Home and Tasks on a page above them: closes every page down to Home, asking first about unsaved
/// edits. Nothing while Home is in sight in the other pane, with tabs of its own.
class PageRailTabs extends StatefulWidget {
  const PageRailTabs({super.key});

  @override
  State<PageRailTabs> createState() => _PageRailTabsState();
}

class _PageRailTabsState extends State<PageRailTabs> {
  bool _leaving = false;

  Future<void> _go(int index) async {
    if (_leaving) return;
    _leaving = true;
    final home = context.read<HomeProvider>();
    final tasks = context.read<ActionItemsProvider>();
    try {
      if (!await OmiPanes.backToHome(context)) return;
      if (index == HomeProvider.tasksTab) unawaited(tasks.forceRefreshActionItems());
      home.setIndex(index);
    } finally {
      _leaving = false;
    }
  }

  @override
  Widget build(BuildContext context) => OmiPanes.homeCovered(context)
      ? HomeRailTabs(onPage: true, onTabTap: (index, _) => unawaited(_go(index)))
      : const SizedBox.shrink();
}
