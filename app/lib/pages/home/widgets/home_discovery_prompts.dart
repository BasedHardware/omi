// Schedules one eligible discovery prompt in Home's existing slot without reassigning control days.
// Higher-priority Home prompts choose first, and every card keeps its own eligibility and cadence.
import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/capture/widgets/widgets.dart';
import 'package:omi/pages/conversations/home/home_row_render_observer.dart';
import 'package:omi/pages/home/widgets/home_agent_card.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/experiments/home_discovery_prompt_gate.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/share_omi_for_mac.dart';

enum HomeDiscoveryPrompt { agent, mac, tasks }

int homeDiscoveryLocalDay(DateTime date) =>
    DateTime.utc(date.year, date.month, date.day).millisecondsSinceEpoch ~/ Duration.millisecondsPerDay;

HomeDiscoveryPrompt? homeDiscoveryPrompt(DateTime now, int firstDay) {
  final elapsed = homeDiscoveryLocalDay(now) - firstDay;
  return elapsed < 1 ? null : HomeDiscoveryPrompt.values[(elapsed - 1) % HomeDiscoveryPrompt.values.length];
}

bool homeTasksPromptDue(int count, DateTime now, int answeredAt) =>
    count >= 5 &&
    (answeredAt == 0 || now.millisecondsSinceEpoch - answeredAt >= const Duration(days: 14).inMilliseconds);

class HomeDiscoveryPrompts extends StatefulWidget {
  const HomeDiscoveryPrompts({super.key, required this.fallback, this.readFlags, this.assignArm});

  final Widget fallback;
  final Future<({bool agent, bool mac, bool tasks})> Function()? readFlags;
  final String Function(HomeDiscoveryPrompt prompt, String uid)? assignArm;

  @override
  State<HomeDiscoveryPrompts> createState() => _HomeDiscoveryPromptsState();
}

class _HomeDiscoveryPromptsState extends State<HomeDiscoveryPrompts> with WidgetsBindingObserver {
  String? _flagUid;
  Future<({bool agent, bool mac, bool tasks})>? _flags;
  Timer? _midnight;
  final _macAnchor = GlobalKey();
  bool _sharingMac = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _midnight?.cancel();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    final prefs = SharedPreferencesUtil();
    final uid = prefs.uid;
    if (_flagUid != uid) {
      _flagUid = uid;
      _flags = uid.isEmpty ? null : (widget.readFlags ?? HomeDiscoveryPromptGate.read)();
    }
    return HomeAgentCard(
      fallback: widget.fallback,
      choose: (agent) => FutureBuilder(
        key: ValueKey(uid),
        future: _flags,
        builder: (context, snapshot) {
          final flags = snapshot.data;
          if (flags == null || (!flags.agent && !flags.mac && !flags.tasks)) return agent ?? widget.fallback;
          final ownsPendant =
              context.select<DeviceProvider?, bool>((provider) => provider?.hasRememberedDevice ?? false);
          if (!ownsPendant) return agent ?? widget.fallback;
          return _choose(context, uid, flags, agent);
        },
      ),
    );
  }

  Widget _choose(BuildContext context, String uid, ({bool agent, bool mac, bool tasks}) flags, Widget? agent) {
    final prefs = SharedPreferencesUtil();
    final now = clock.now();
    final nextDay = DateTime(now.year, now.month, now.day + 1);
    _midnight?.cancel();
    _midnight = Timer(nextDay.difference(now), () => setState(() {}));

    final firstDayKey = 'homeDiscovery/firstDay/$uid';
    final today = homeDiscoveryLocalDay(now);
    final firstDay = prefs.getInt(firstDayKey, defaultValue: today);
    if (prefs.getInt(firstDayKey) == 0) prefs.saveInt(firstDayKey, today);
    final prompt = homeDiscoveryPrompt(now, firstDay);
    final macKey = 'homeDiscovery/macRetired/$uid';
    final tasksKey = 'homeDiscovery/tasksAnsweredAt/$uid';
    final canShowMac = prompt == HomeDiscoveryPrompt.mac &&
        flags.mac &&
        context.select<ConversationProvider?, bool>((provider) {
          final rows = provider?.conversations;
          return rows != null && rows.isNotEmpty && !rows.any((row) => row.source == ConversationSource.desktop);
        }) &&
        !prefs.getBool(macKey);
    final taskCount = prompt == HomeDiscoveryPrompt.tasks && flags.tasks
        ? context.select<ActionItemsProvider?, int?>((provider) => provider?.unresolvedTaskCount)
        : null;
    final canShowTasks = taskCount != null && homeTasksPromptDue(taskCount, now, prefs.getInt(tasksKey));
    switch (prompt) {
      case HomeDiscoveryPrompt.mac:
        if (!canShowMac ||
            !_showTest(
                HomeDiscoveryPrompt.mac, uid, HomeDiscoveryPromptGate.macArm, HomeDiscoveryPromptGate.recordMac)) {
          return widget.fallback;
        }
        return _observed(
            uid,
            HomeDiscoveryPrompt.mac,
            now,
            const HomeMacCardShown(),
            HomePromptCardRow(
              key: _macAnchor,
              icon: Icons.laptop_mac,
              label: context.l10n.getOmiForMac,
              onTap: () async {
                if (_sharingMac) return;
                _sharingMac = true;
                const TypedEvents().emit(const HomeMacCardTapped());
                final opened = await shareOmiForMac(context, anchorKey: _macAnchor);
                _sharingMac = false;
                if (opened) prefs.saveBool(macKey, true);
                if (mounted) setState(() {});
              },
              onDismiss: () {
                const TypedEvents().emit(const HomeMacCardDismissed());
                unawaited(prefs.saveBool(macKey, true));
                setState(() {});
              },
            ));
      case HomeDiscoveryPrompt.tasks:
        if (!canShowTasks ||
            !_showTest(HomeDiscoveryPrompt.tasks, uid, HomeDiscoveryPromptGate.tasksArm,
                HomeDiscoveryPromptGate.recordTasks)) {
          return widget.fallback;
        }
        final count = taskCount;
        return _observed(
            uid,
            HomeDiscoveryPrompt.tasks,
            now,
            HomeTasksCardShown(count: count),
            HomePromptCardRow(
              key: const ValueKey('home_tasks_card'),
              icon: Icons.task_alt,
              label: context.l10n.homeUnresolvedTasks(count),
              onTap: () {
                const TypedEvents().emit(HomeTasksCardTapped(count: count));
                unawaited(prefs.saveInt(tasksKey, clock.now().millisecondsSinceEpoch));
                setState(() {});
                context.read<HomeProvider>().setIndex(HomeProvider.tasksTab);
                unawaited(context.read<ActionItemsProvider>().forceRefreshActionItems());
              },
              onDismiss: () {
                const TypedEvents().emit(const HomeTasksCardDismissed());
                unawaited(prefs.saveInt(tasksKey, clock.now().millisecondsSinceEpoch));
                setState(() {});
              },
            ));
      case HomeDiscoveryPrompt.agent:
        if (agent == null) return widget.fallback;
        if (!flags.agent ||
            _showTest(HomeDiscoveryPrompt.agent, uid, HomeDiscoveryPromptGate.agentArm,
                HomeDiscoveryPromptGate.recordAgent)) {
          return agent;
        }
        return widget.fallback;
      case null:
        return widget.fallback;
    }
  }

  bool _showTest(
    HomeDiscoveryPrompt prompt,
    String uid,
    String Function(String) assign,
    void Function(String) record,
  ) {
    final arm = widget.assignArm?.call(prompt, uid) ?? assign(uid);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && SharedPreferencesUtil().uid == uid) record(arm);
    });
    return arm == 'test';
  }

  Widget _observed(String uid, HomeDiscoveryPrompt prompt, DateTime now, RegisteredEvent shown, Widget child) {
    final prefs = SharedPreferencesUtil();
    final key = 'homeDiscovery/${prompt.name}/shownDay/$uid';
    final day = homeDiscoveryLocalDay(now);
    return HomeRowRenderObserver(
      shouldObserve: () => prefs.uid == uid && prefs.getInt(key) != day,
      onComposited: () {
        prefs.saveInt(key, day);
        const TypedEvents().emit(shown);
      },
      child: child,
    );
  }
}
