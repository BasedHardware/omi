// Realistic Home shell and sample conversation fixtures shared by visual audit scenarios and unit
// render tests. Lives under integration_test/visual_audit/ so visual_audit.sh copies it onto both
// --base and --head worktrees.
import 'package:flutter/material.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/pages/home/home_content.dart';
import 'package:omi/pages/home/widgets/battery_info_widget.dart';
import 'package:omi/pages/home/widgets/home_tab_switcher.dart';
import 'package:omi/pages/settings/connect_agent/settings_gear_hint.dart';
import 'package:omi/services/app_update/app_update_notice.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/header_circle_button.dart';
import 'package:omi/widgets/home_bottom_bar.dart';

/// Sample Omi pendant for realistic Home header captures.
final sampleRenderPendant = BtDevice(
  id: 'render-d1',
  name: 'Omi Device',
  type: DeviceType.omi,
  rssi: -40,
);

/// Five realistic dated conversations (Today, Yesterday, Last Week) so Home renders look like a
/// populated user feed instead of an empty scaffold.
List<ServerConversation> sampleHomeConversations([DateTime? now]) {
  final anchor = now ?? DateTime.now();
  final today = DateTime(anchor.year, anchor.month, anchor.day);
  ServerConversation convo(
    String id,
    String title,
    String emoji,
    DateTime at,
    int minutes,
  ) =>
      ServerConversation(
        id: id,
        createdAt: at,
        startedAt: at,
        finishedAt: at.add(Duration(minutes: minutes)),
        structured: Structured(title, 'Overview', emoji: emoji, category: 'work'),
        status: ConversationStatus.completed,
      );
  return [
    convo(
      'h1',
      'Device Connection Troubleshooting',
      '🔧',
      today.add(const Duration(hours: 9, minutes: 12)),
      2,
    ),
    convo(
      'h2',
      'Trying to Identify a Place',
      '📍',
      today.subtract(const Duration(hours: 1, minutes: 42)),
      3,
    ),
    convo(
      'h3',
      'Dinner, a Mall Walk, and Plans for Tomorrow',
      '🍽️',
      today.subtract(const Duration(hours: 2, minutes: 50)),
      49,
    ),
    convo(
      'h4',
      'Omi Reliability Talk on Stage',
      '🎤',
      today.subtract(const Duration(hours: 9)),
      31,
    ),
    convo(
      'h5',
      'Weekly Sync',
      '📅',
      today.subtract(const Duration(days: 6, hours: 7)),
      32,
    ),
  ];
}

/// A [ConversationProvider] pre-populated and date-grouped with [items] (defaults to
/// [sampleHomeConversations]).
ConversationProvider seededHomeConversationProvider({
  List<ServerConversation>? items,
}) {
  final list = items ?? sampleHomeConversations();
  return ConversationProvider(
    conversationListFetcher: () async => (items: list, ok: true),
    isSignedIn: () => true,
  )
    ..conversations = list
    ..groupConversationsByDate();
}

/// Home as HomePage lays it out: header (device chip, calendar, search, Settings gear),
/// Home | Tasks switcher, real [HomeContentPage] (including [HomePromptSlot] and the conversation
/// list), and the floating Ask Omi bar.
class HomeRenderShell extends StatefulWidget {
  const HomeRenderShell({
    super.key,
    this.tasks,
    this.requestInitialLoad = true,
  });

  /// The Tasks page to show instead of Home (no Ask Omi bar there).
  final Widget? tasks;

  /// Mirrors [HomeContentPage.requestInitialLoad]. Callers that seed [ConversationProvider]
  /// directly pass false; visual audit scenarios backed by the loopback fixture server keep true.
  final bool requestInitialLoad;

  @override
  State<HomeRenderShell> createState() => _HomeRenderShellState();
}

class _HomeRenderShellState extends State<HomeRenderShell> {
  final GlobalKey _settingsGearKey = GlobalKey();

  @override
  void initState() {
    super.initState();
    SettingsGearAnchor.current = _settingsGearKey;
  }

  @override
  void dispose() {
    if (identical(SettingsGearAnchor.current, _settingsGearKey)) {
      SettingsGearAnchor.current = null;
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      appBar: AppBar(
        automaticallyImplyLeading: false,
        backgroundColor: Theme.of(context).colorScheme.surface,
        titleSpacing: NavigationToolbar.kMiddleSpacing - (kMinTapTarget - kHeaderCircleDiameter) / 2,
        title: Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            const Flexible(
              child: Padding(
                padding: EdgeInsets.only(
                  left: (kMinTapTarget - kHeaderCircleDiameter) / 2,
                ),
                child: BatteryInfoWidget(),
              ),
            ),
            Row(
              children: [
                HeaderCircleButton(
                  semanticLabel: 'Filter by date',
                  onTap: () {},
                  icon: FaIcon(
                    FontAwesomeIcons.calendar,
                    size: 16,
                    color: OmiColors.textSecondary,
                  ),
                ),
                HeaderCircleButton(
                  semanticLabel: 'Search',
                  onTap: () {},
                  icon: Icon(
                    Icons.search,
                    size: 20,
                    color: OmiColors.textSecondary,
                  ),
                ),
                // As HomePage: a dot on the gear while a store update waits in Settings.
                ListenableBuilder(
                  listenable: AppUpdateNotice.instance,
                  builder: (context, _) => HeaderCircleButton(
                    key: _settingsGearKey,
                    semanticLabel: 'Settings',
                    showDot: AppUpdateNotice.instance.available,
                    onTap: () {},
                    icon: FaIcon(
                      FontAwesomeIcons.gear,
                      size: 16,
                      color: OmiColors.textSecondary,
                    ),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
      body: Stack(
        children: [
          Column(
            children: [
              HomeTabSwitcher(onTabTap: (_, __) {}),
              Expanded(
                child: widget.tasks ??
                    HomeContentPage(
                      requestInitialLoad: widget.requestInitialLoad,
                    ),
              ),
            ],
          ),
          if (widget.tasks == null) const HomeChatBarBackdrop(),
          if (widget.tasks == null)
            Positioned(
              left: 16,
              right: 16,
              bottom: homeChatBarOffset(context),
              child: const HomeAskOmiButton(),
            ),
        ],
      ),
    );
  }
}
