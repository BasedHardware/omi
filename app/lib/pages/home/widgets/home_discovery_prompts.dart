// Reserve a single eligible Home opportunity per account and local day, before reading its arm.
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
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/experiments/home_discovery_prompt_gate.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/share_omi_for_mac.dart';

enum HomeDiscoveryPrompt { agent, mac, tasks }

int homeDiscoveryLocalDay(DateTime date) =>
    DateTime.utc(date.year, date.month, date.day).millisecondsSinceEpoch ~/ Duration.millisecondsPerDay;

// Rotate by actual opportunities, including controls. Missing a day never skips a card.
HomeDiscoveryPrompt? homeDiscoveryPrompt({
  required String uid,
  required int today,
  required Map<HomeDiscoveryPrompt, int> lastOffered,
  required Set<HomeDiscoveryPrompt> eligible,
}) {
  for (final entry in lastOffered.entries) {
    if (entry.value == today) return eligible.contains(entry.key) ? entry.key : null;
  }
  if (eligible.isEmpty) return null;
  final oldest = eligible.map((card) => lastOffered[card] ?? 0).reduce((a, b) => a < b ? a : b);
  final tied = eligible.where((card) => (lastOffered[card] ?? 0) == oldest).toList();
  return tied[HomeDiscoveryPromptGate.slot(uid, tied.length)];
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
  Timer? _reevaluate;
  Timer? _loadingGrace;
  late bool _foreground;
  bool _onHome = false;
  final _macAnchor = GlobalKey();
  bool _sharingMac = false;

  @override
  void initState() {
    super.initState();
    final state = WidgetsBinding.instance.lifecycleState;
    _foreground = state == null || state == AppLifecycleState.resumed;
    WidgetsBinding.instance.addObserver(this);
    AnalyticsManager.settledIdentity.addListener(_identityChanged);
  }

  void _reset() {
    _flags = null;
    _flagRefresh?.cancel();
    _reevaluate?.cancel();
    _loadingGrace?.cancel();
    _loadingGrace = null;
  }

  void _identityChanged() => setState(_reset);

  @override
  void dispose() {
    AnalyticsManager.settledIdentity.removeListener(_identityChanged);
    WidgetsBinding.instance.removeObserver(this);
    _reset();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final foreground = state == AppLifecycleState.resumed;
    if (_foreground == foreground) return;
    _foreground = foreground;
    setState(_reset);
  }

  void _refreshFlags(String uid) {
    final read = widget.readFlags?.call() ?? HomeDiscoveryPromptGate.read(uid);
    _flags = read;
    unawaited(read.then((flags) {
      if (!mounted || !_foreground || !_onHome || !identical(_flags, read)) return;
      _flagRefresh?.cancel();
      _flagRefresh = Timer(flags == null ? const Duration(seconds: 10) : const Duration(minutes: 2), () {
        setState(() => _flags = null);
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
    _onHome = onHome;
    final checkFlags = uid.isNotEmpty && (ownsPendant || SharedPreferencesUtil().getBool(_agentControlKey(uid)));
    if (_flagUid != uid || !_onHome || !_foreground || !checkFlags) {
      _reset();
      _flagUid = uid;
    }
    if (!_onHome || !_foreground) return widget.fallback;
    if (!checkFlags) return HomeAgentCard(fallback: widget.fallback);
    if (_flags == null) _refreshFlags(uid);
    return HomeAgentCard(
      fallback: widget.fallback,
      choose: (agent, {required checking}) => FutureBuilder(
        key: ValueKey(uid),
        future: _flags,
        builder: (context, snapshot) {
          if (!_foreground || !_onHome || SharedPreferencesUtil().uid != uid) return widget.fallback;
          if (snapshot.connectionState != ConnectionState.done) return widget.fallback;
          final flags = snapshot.data;
          if (flags == null) return widget.fallback;
          // Disconnect never assigns a slot. Only an explicit off result restores the ordinary card for control.
          if (!ownsPendant) return flags.agent ? widget.fallback : agent ?? widget.fallback;
          return _choose(context, uid, flags, agent, checking);
        },
      ),
    );
  }

  Widget _choose(BuildContext context, String uid, HomeDiscoveryFlags flags, Widget? agent, bool checkingAgent) {
    final prefs = SharedPreferencesUtil();
    final now = clock.now();
    final nextDay = DateTime(now.year, now.month, now.day + 1);
    final wait = AgentCardGate.instance.timeUntilEligible;
    _reevaluate?.cancel();
    _reevaluate = Timer(wait > Duration.zero ? wait : nextDay.difference(now), () => setState(() {}));
    if (wait > Duration.zero) return widget.fallback;

    final today = homeDiscoveryLocalDay(now);
    String offeredKey(HomeDiscoveryPrompt card) => 'homeDiscovery/${card.name}/offeredDay/$uid';
    final lastOffered = {for (final card in HomeDiscoveryPrompt.values) card: prefs.getInt(offeredKey(card))};
    final locked = lastOffered.containsValue(today);
    final fallback = !locked && !flags.agent && agent != null ? agent : widget.fallback;
    final macKey = 'homeDiscovery/macRetired/$uid';
    final tasksKey = 'homeDiscovery/tasksAnsweredAt/$uid';
    final canShowMac = flags.mac &&
        !prefs.getBool(macKey) &&
        context.select<ConversationProvider?, bool>((provider) {
          final rows = provider?.conversations;
          return rows != null && rows.isNotEmpty && !rows.any((row) => row.source == ConversationSource.desktop);
        });
    final tasks = flags.tasks
        ? context.select<ActionItemsProvider?, ({int? count, bool loading})>(
            (provider) => (count: provider?.unresolvedTaskCount, loading: provider != null && !provider.hasLoaded))
        : null;
    final taskCount = tasks?.count;
    final canShowTasks = taskCount != null && homeTasksPromptDue(taskCount, now, prefs.getInt(tasksKey));

    // Home preloads Tasks after the first frame. Give it and the AI check a bounded
    // chance to join the draw, even when the conversation list is already cached.
    if (!locked && ((flags.agent && checkingAgent) || (tasks?.loading == true && taskCount == null))) {
      _loadingGrace ??= Timer(const Duration(seconds: 2), () => setState(() {}));
      if (_loadingGrace!.isActive) return widget.fallback;
    }
    final prompt = homeDiscoveryPrompt(
      uid: uid,
      today: today,
      lastOffered: lastOffered,
      eligible: {
        if (flags.agent && agent != null) HomeDiscoveryPrompt.agent,
        if (canShowMac) HomeDiscoveryPrompt.mac,
        if (canShowTasks) HomeDiscoveryPrompt.tasks,
      },
    );
    if (prompt == null) return fallback;
    final read = _flags;
    bool current() =>
        context.mounted &&
        _foreground &&
        _onHome &&
        prefs.uid == uid &&
        identical(read, _flags) &&
        homeDiscoveryLocalDay(clock.now()) == today;

    String assign() {
      if (lastOffered[prompt] != today) unawaited(prefs.saveInt(offeredKey(prompt), today));
      return widget.assignArm?.call(prompt, uid) ??
          switch (prompt) {
            HomeDiscoveryPrompt.agent => HomeDiscoveryPromptGate.agentArm(uid),
            HomeDiscoveryPrompt.mac => HomeDiscoveryPromptGate.macArm(uid),
            HomeDiscoveryPrompt.tasks => HomeDiscoveryPromptGate.tasksArm(uid),
          };
    }

    void recordArm(String arm) {
      final record = widget.recordExposure;
      if (record != null) return record(prompt, arm);
      switch (prompt) {
        case HomeDiscoveryPrompt.agent:
          HomeDiscoveryPromptGate.recordAgent(arm);
        case HomeDiscoveryPrompt.mac:
          HomeDiscoveryPromptGate.recordMac(arm);
        case HomeDiscoveryPrompt.tasks:
          HomeDiscoveryPromptGate.recordTasks(arm);
      }
    }

    if (prompt == HomeDiscoveryPrompt.mac) {
      return _MacOpportunity(
        key: ValueKey((uid, today)),
        choose: () {
          if (!current()) return null;
          final arm = assign();
          recordArm(arm);
          return arm == 'test';
        },
        control: widget.fallback,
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
    }

    final arm = assign();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!current()) return;
      if (prompt == HomeDiscoveryPrompt.agent && arm == 'control') {
        final key = _agentControlKey(uid);
        if (!prefs.getBool(key)) unawaited(prefs.saveBool(key, true));
      }
      recordArm(arm);
    });
    if (arm != 'test') return widget.fallback;
    if (prompt == HomeDiscoveryPrompt.agent) return agent!;
    final count = taskCount!;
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
  }

  Widget _observed(String uid, HomeDiscoveryPrompt prompt, DateTime now, RegisteredEvent shown, Widget child) {
    final prefs = SharedPreferencesUtil();
    final key = 'homeDiscovery/${prompt.name}/shownDay/$uid';
    final day = homeDiscoveryLocalDay(now);
    return HomeRowRenderObserver(
      shouldObserve: () => _foreground && _onHome && prefs.uid == uid && prefs.getInt(key) != day,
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
class _MacOpportunity extends StatefulWidget {
  const _MacOpportunity({super.key, required this.choose, required this.control, required this.treatment});

  final bool? Function() choose;
  final Widget control;
  final Widget treatment;

  @override
  State<_MacOpportunity> createState() => _MacOpportunityState();
}

class _MacOpportunityState extends State<_MacOpportunity> {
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
