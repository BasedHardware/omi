// Schedules one eligible discovery prompt in Home's existing slot without reassigning control days.
// Higher-priority Home prompts choose first, and every card keeps its own eligibility and cadence.
import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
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
  const HomeDiscoveryPrompts({super.key, required this.fallback, this.readFlags, this.assignArm, this.recordExposure});

  final Widget fallback;
  final Future<HomeDiscoveryFlags?> Function()? readFlags;
  final String Function(HomeDiscoveryPrompt prompt, String uid)? assignArm;
  final void Function(HomeDiscoveryPrompt prompt, String arm)? recordExposure;

  @override
  State<HomeDiscoveryPrompts> createState() => _HomeDiscoveryPromptsState();
}

class _HomeDiscoveryPromptsState extends State<HomeDiscoveryPrompts> with WidgetsBindingObserver {
  // A missing pendant is not evidence that this account never entered AI control.
  static String _agentControlKey(String uid) => 'homeDiscovery/agentControl/v1/$uid';

  String? _flagUid;
  Future<HomeDiscoveryFlags?>? _flags;
  Timer? _flagRefresh;
  Timer? _midnight;
  bool _foreground = true;
  bool _onHome = false;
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
    _flagRefresh?.cancel();
    _midnight?.cancel();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final foreground = state == AppLifecycleState.resumed;
    if (_foreground == foreground) return;
    _foreground = foreground;
    if (foreground) {
      setState(() => _flags = null);
    } else {
      _flagRefresh?.cancel();
    }
  }

  void _refreshFlags() {
    final read = (widget.readFlags ?? HomeDiscoveryPromptGate.read)();
    _flags = read;
    unawaited(read.then((flags) {
      if (!mounted || !_foreground || !_onHome || !identical(_flags, read)) return;
      _flagRefresh?.cancel();
      _flagRefresh = Timer(flags == null ? const Duration(seconds: 10) : const Duration(minutes: 2), () {
        setState(_refreshFlags);
      });
    }));
  }

  @override
  Widget build(BuildContext context) {
    final uid = SharedPreferencesUtil().uid;
    final index = context.select<HomeProvider?, int?>((home) => home?.selectedIndex);
    final onHome = (index == null || index == HomeProvider.homeTab) && (ModalRoute.isCurrentOf(context) ?? true);
    final ownsPendant = context.select<DeviceProvider?, bool>((provider) {
      final device = provider?.pairedDevice ?? SharedPreferencesUtil().btDevice;
      return device.id.isNotEmpty && device.type == DeviceType.omi;
    });
    if (_flagUid != uid || (!_onHome && onHome)) {
      _flagUid = uid;
      _flags = null;
    }
    _onHome = onHome;
    if (!_onHome || !_foreground) {
      _flagRefresh?.cancel();
      _midnight?.cancel();
      return widget.fallback;
    }
    final checkFlags = uid.isNotEmpty && (ownsPendant || SharedPreferencesUtil().getBool(_agentControlKey(uid)));
    if (checkFlags && _flags == null) {
      _refreshFlags();
    }
    return HomeAgentCard(
      fallback: widget.fallback,
      choose: (agent) => FutureBuilder(
        key: ValueKey(uid),
        future: _flags,
        builder: (context, snapshot) {
          if (!checkFlags) return agent ?? widget.fallback;
          if (snapshot.connectionState != ConnectionState.done) return widget.fallback;
          final flags = snapshot.data;
          if (flags == null) return widget.fallback;
          // Disconnect never assigns a slot. Only an explicit off result restores the ordinary card for control.
          if (!ownsPendant) return flags.agent ? widget.fallback : agent ?? widget.fallback;
          if (!flags.agent && !flags.mac && !flags.tasks) return agent ?? widget.fallback;
          return _choose(context, uid, flags, agent);
        },
      ),
    );
  }

  Widget _choose(BuildContext context, String uid, HomeDiscoveryFlags flags, Widget? agent) {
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
    final fallback = (flags.agent ? null : agent) ?? widget.fallback;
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

    Widget visibleOpportunity({
      required HomeDiscoveryPrompt card,
      required String Function(String) assign,
      required void Function(String) record,
      required Widget treatment,
    }) {
      return _VisibleOpportunity(
        key: ValueKey((uid, today, card)),
        choose: () {
          if (!mounted || !_foreground || !_onHome || prefs.uid != uid || homeDiscoveryLocalDay(clock.now()) != today) {
            return null;
          }
          final arm = widget.assignArm?.call(card, uid) ?? assign(uid);
          _record(card, arm, record);
          return arm == 'test';
        },
        control: fallback,
        treatment: treatment,
      );
    }

    switch (prompt) {
      case HomeDiscoveryPrompt.mac:
        if (!canShowMac) return fallback;
        return visibleOpportunity(
          card: HomeDiscoveryPrompt.mac,
          assign: HomeDiscoveryPromptGate.macArm,
          record: HomeDiscoveryPromptGate.recordMac,
          treatment: _observed(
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
              )),
        );
      case HomeDiscoveryPrompt.tasks:
        if (!canShowTasks) return fallback;
        final count = taskCount;
        return visibleOpportunity(
          card: HomeDiscoveryPrompt.tasks,
          assign: HomeDiscoveryPromptGate.tasksArm,
          record: HomeDiscoveryPromptGate.recordTasks,
          treatment: _observed(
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
              )),
        );
      case HomeDiscoveryPrompt.agent:
        if (agent == null) return widget.fallback;
        if (!flags.agent ||
            _showTest(HomeDiscoveryPrompt.agent, uid, HomeDiscoveryPromptGate.agentArm,
                HomeDiscoveryPromptGate.recordAgent)) {
          return agent;
        }
        return widget.fallback;
      case null:
        return fallback;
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
      if (!mounted || !_foreground || !_onHome || SharedPreferencesUtil().uid != uid) return;
      if (prompt == HomeDiscoveryPrompt.agent && arm == 'control') {
        final prefs = SharedPreferencesUtil();
        final key = _agentControlKey(uid);
        if (!prefs.getBool(key)) unawaited(prefs.saveBool(key, true));
      }
      _record(prompt, arm, record);
    });
    return arm == 'test';
  }

  void _record(HomeDiscoveryPrompt prompt, String arm, void Function(String) record) {
    final override = widget.recordExposure;
    if (override == null) {
      record(arm);
    } else {
      override(prompt, arm);
    }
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

/// Measure the same insertion point before choosing either arm. The control
/// fallback can have zero height, so observing its pixels would bias enrollment.
class _VisibleOpportunity extends StatefulWidget {
  const _VisibleOpportunity({super.key, required this.choose, required this.control, required this.treatment});

  final bool? Function() choose;
  final Widget control;
  final Widget treatment;

  @override
  State<_VisibleOpportunity> createState() => _VisibleOpportunityState();
}

class _VisibleOpportunityState extends State<_VisibleOpportunity> {
  bool? _test;

  @override
  Widget build(BuildContext context) {
    if (_test != null) return _test! ? widget.treatment : widget.control;
    return HomeRowRenderObserver(
      shouldObserve: () => _test == null,
      onComposited: () {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted || _test != null) return;
          final test = widget.choose();
          if (test != null) setState(() => _test = test);
        });
      },
      // Only until the slot enters the viewport. Neither arm keeps a spacer.
      child: const SizedBox.square(dimension: 1),
    );
  }
}
