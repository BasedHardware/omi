// Schedules one eligible discovery prompt in Home's existing slot for every account whose rule is on.
// Higher-priority Home prompts choose first, and every card keeps its own eligibility and cadence.
// A rule's payload can change its card's text, days, show limit, quiet time and share of accounts,
// and one more rule lists cards the server defines itself.
import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:url_launcher/url_launcher.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/capture/widgets/widgets.dart';
import 'package:omi/pages/conversations/home/home_row_render_observer.dart';
import 'package:omi/pages/home/widgets/home_agent_card.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/experiments/home_discovery_prompt_gate.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/share_omi_for_mac.dart';

enum HomeDiscoveryPrompt { agent, mac, tasks }

int homeDiscoveryLocalDay(DateTime date) =>
    DateTime.utc(date.year, date.month, date.day).millisecondsSinceEpoch ~/ Duration.millisecondsPerDay;

/// The cards that own [now]'s local day, in the order Home offers them. Built in, the three take
/// turns from the second day; a rule's payload can move its card to other days.
List<HomeDiscoveryPrompt> homeDiscoveryPrompts(DateTime now, int firstDay, [HomeDiscoveryFlags? flags]) {
  final day = homeDiscoveryLocalDay(now) - firstDay + 1;
  return [
    for (final prompt in HomeDiscoveryPrompt.values)
      if ((switch (prompt) {
                HomeDiscoveryPrompt.agent => flags?.agentTuning,
                HomeDiscoveryPrompt.mac => flags?.macTuning,
                HomeDiscoveryPrompt.tasks => flags?.tasksTuning,
              } ??
              HomeCardTuning.none)
          .scheduled(day, first: prompt.index + 2, every: 3))
        prompt,
  ];
}

/// Whether [quietDays] have passed since [since]; never for an unset time or no quiet time.
bool homeQuietOver(int since, int? quietDays, DateTime now) =>
    quietDays != null && since > 0 && now.millisecondsSinceEpoch - since >= Duration(days: quietDays).inMilliseconds;

bool homeTasksPromptDue(int count, DateTime now, int answeredAt, {int minOpen = 5, int quietDays = 14}) =>
    count >= minOpen && (answeredAt == 0 || homeQuietOver(answeredAt, quietDays, now));

class HomeDiscoveryPrompts extends StatefulWidget {
  const HomeDiscoveryPrompts({super.key, required this.fallback, this.readFlags, this.recordExposure, this.openLink});

  final Widget fallback;
  final Future<HomeDiscoveryFlags?> Function()? readFlags;

  /// Test seam; defaults to the analytics exposure for a rule that holds some accounts out.
  final void Function(String key, String arm)? recordExposure;

  /// Test seam; defaults to opening a server-defined card's link outside the app.
  final Future<void> Function(Uri link)? openLink;

  @override
  State<HomeDiscoveryPrompts> createState() => _HomeDiscoveryPromptsState();
}

class _HomeDiscoveryPromptsState extends State<HomeDiscoveryPrompts> with WidgetsBindingObserver {
  String? _flagUid;
  Future<HomeDiscoveryFlags?>? _flags;
  HomeDiscoveryFlags? _read;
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
    unawaited(
      read.then((flags) {
        if (!mounted || !identical(_flags, read)) return;
        if (flags != null) {
          AgentCardGate.instance.quietDaysAfterDismiss = flags.agent ? flags.agentTuning.quietDaysAfterDismiss : null;
          setState(() => _read = flags);
        }
        if (!_foreground || !_onHome) return;
        _flagRefresh?.cancel();
        _flagRefresh = Timer(flags == null ? const Duration(seconds: 10) : const Duration(minutes: 2), () {
          setState(_refreshFlags);
        });
      }),
    );
  }

  @override
  Widget build(BuildContext context) {
    final uid = SharedPreferencesUtil().uid;
    final index = context.select<HomeProvider?, int?>((home) => home?.selectedIndex);
    final onHome = (index == null || index == HomeProvider.homeTab) && (ModalRoute.isCurrentOf(context) ?? true);
    final ownsPendant = context.select<DeviceProvider?, bool>((provider) {
      final device = SharedPreferencesUtil().accountSavedDevice;
      return device.id.isNotEmpty && device.type == DeviceType.omi;
    });
    final pressAsks = ownsPendant && _pressAsks();
    if (_flagUid != uid || (!_onHome && onHome)) {
      if (_flagUid != uid) _read = null;
      _flagUid = uid;
      _flags = null;
    }
    _onHome = onHome;
    if (!_onHome || !_foreground) {
      _flagRefresh?.cancel();
      _midnight?.cancel();
      return widget.fallback;
    }
    final checkFlags = uid.isNotEmpty && ownsPendant;
    if (checkFlags && _flags == null) {
      _refreshFlags();
    }
    final locale = Localizations.localeOf(context).toString();
    final agentTuning = checkFlags && (_read?.agent ?? false) ? _read!.agentTuning : HomeCardTuning.none;
    return HomeAgentCard(
      fallback: widget.fallback,
      title: agentTuning.titleFor(locale),
      subtitle: agentTuning.subtitleFor(locale),
      pressAsks: pressAsks,
      choose: (agent) => FutureBuilder(
        key: ValueKey(uid),
        future: _flags,
        builder: (context, snapshot) {
          if (!checkFlags) return agent ?? widget.fallback;
          if (snapshot.connectionState != ConnectionState.done) return widget.fallback;
          final flags = snapshot.data;
          if (flags == null) return widget.fallback;
          if (!flags.agent && !flags.mac && !flags.tasks && flags.remote.isEmpty) return agent ?? widget.fallback;
          return _choose(context, uid, flags, agent);
        },
      ),
    );
  }

  /// Whether one press of the saved pendant asks a question: a pendant with a button, its actions on,
  /// and the question not moved to the double press.
  bool _pressAsks() {
    final prefs = SharedPreferencesUtil();
    final device = prefs.accountSavedDevice;
    return DeviceUtils.isOmiCv1(modelNumber: device.modelNumber, deviceName: device.name) &&
        prefs.omiButtonActionsEnabled &&
        !prefs.doubleTapAsks;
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
    final locale = Localizations.localeOf(context).toString();
    final fallback = (flags.agent ? null : agent) ?? widget.fallback;
    // One eligible card a day: the three built-in cards in their order, then the server's own list.
    Widget? offer(String name, String exposureKey, HomeCardTuning tuning, Widget? Function() build) {
      final max = tuning.maxShows;
      if (max != null &&
          prefs.getInt('homeDiscovery/$name/shows/$uid') >= max &&
          prefs.getInt('homeDiscovery/$name/shownDay/$uid') != today) {
        return null;
      }
      final card = build();
      if (card == null || tuning.percent >= 100) return card;
      // The rule holds some accounts out: decide, and count the account, once the slot is on screen.
      return _VisibleOpportunity(
        key: ValueKey((uid, today, name, tuning.percent)),
        choose: () {
          if (!mounted || !_foreground || !_onHome || prefs.uid != uid || homeDiscoveryLocalDay(clock.now()) != today) {
            return null;
          }
          final test = tuning.includes(exposureKey, uid);
          (widget.recordExposure ?? HomeDiscoveryPromptGate.recordExposure)(exposureKey, test ? 'test' : 'control');
          return test;
        },
        control: widget.fallback,
        treatment: card,
      );
    }

    for (final prompt in homeDiscoveryPrompts(now, firstDay, flags)) {
      final (on, tuning, flag) = switch (prompt) {
        HomeDiscoveryPrompt.agent => (flags.agent, flags.agentTuning, HomeDiscoveryPromptGate.agentFlag),
        HomeDiscoveryPrompt.mac => (flags.mac, flags.macTuning, HomeDiscoveryPromptGate.macFlag),
        HomeDiscoveryPrompt.tasks => (flags.tasks, flags.tasksTuning, HomeDiscoveryPromptGate.tasksFlag),
      };
      if (!on) continue;
      final card = offer(
        prompt.name,
        flag,
        tuning,
        () => switch (prompt) {
          HomeDiscoveryPrompt.agent => agent == null ? null : _observed(uid, prompt.name, now, null, agent),
          HomeDiscoveryPrompt.mac => _mac(context, uid, now, tuning, locale),
          HomeDiscoveryPrompt.tasks => _tasks(context, uid, now, tuning, locale),
        },
      );
      if (card != null) return card;
    }
    final day = today - firstDay + 1;
    for (final remote in flags.remote) {
      if (!remote.liveOn(now) || !remote.tuning.scheduled(day, first: 1, every: 1)) continue;
      final card = offer(
        'remote/${remote.id}',
        remote.exposureKey,
        remote.tuning,
        () => _remote(context, uid, now, remote, locale),
      );
      if (card != null) return card;
    }
    return fallback;
  }

  /// A card the server defines. A tap or a dismissal answers it; it returns after its quiet days, if any.
  Widget? _remote(BuildContext context, String uid, DateTime now, HomeRemoteCard card, String locale) {
    final prefs = SharedPreferencesUtil();
    final tuning = card.tuning;
    final title = tuning.titleFor(locale) ?? tuning.titleFor('en');
    if (title == null) return null;
    final name = 'remote/${card.id}';
    final answeredKey = 'homeDiscovery/$name/answeredAt/$uid';
    final answeredAt = prefs.getInt(answeredKey);
    if (answeredAt != 0 && !homeQuietOver(answeredAt, tuning.quietDaysAfterDismiss, now)) return null;
    void answer() {
      unawaited(prefs.saveInt(answeredKey, clock.now().millisecondsSinceEpoch));
      setState(() {});
    }

    return _observed(
      uid,
      name,
      now,
      HomeRemoteCardShown(cardId: card.id),
      HomePromptCardRow(
        key: ValueKey('home_remote_card_${card.id}'),
        icon: switch (card.action) {
          HomeRemoteCardAction.tasks => Icons.task_alt,
          HomeRemoteCardAction.connectAgent => Icons.link,
          HomeRemoteCardAction.url => Icons.open_in_new,
        },
        label: title,
        subtitle: tuning.subtitleFor(locale) ?? tuning.subtitleFor('en'),
        onTap: () {
          const TypedEvents().emit(HomeRemoteCardTapped(cardId: card.id));
          answer();
          switch (card.action) {
            case HomeRemoteCardAction.tasks:
              context.read<HomeProvider>().setIndex(HomeProvider.tasksTab);
            case HomeRemoteCardAction.connectAgent:
              routeToPage(context, const IntegrationsPage(surface: AgentConnectOptionTappedSurface.homeCard));
            case HomeRemoteCardAction.url:
              unawaited((widget.openLink ?? _openLink)(card.link!));
          }
        },
        onDismiss: () {
          const TypedEvents().emit(HomeRemoteCardDismissed(cardId: card.id));
          answer();
        },
      ),
    );
  }

  static Future<void> _openLink(Uri link) => launchUrl(link, mode: LaunchMode.externalApplication);

  Widget? _mac(BuildContext context, String uid, DateTime now, HomeCardTuning tuning, String locale) {
    final prefs = SharedPreferencesUtil();
    final retiredKey = 'homeDiscovery/macRetired/$uid';
    final dismissedAtKey = 'homeDiscovery/macDismissedAt/$uid';
    final onlyPhone = context.select<ConversationProvider?, bool>((provider) {
      final rows = provider?.conversations;
      return rows != null && rows.isNotEmpty && !rows.any((row) => row.source == ConversationSource.desktop);
    });
    if (!onlyPhone) return null;
    // Opening the share sheet retires the card for good; a dismissal can end after the rule's quiet days.
    if (prefs.getBool(retiredKey) && !homeQuietOver(prefs.getInt(dismissedAtKey), tuning.quietDaysAfterDismiss, now)) {
      return null;
    }
    return _observed(
      uid,
      HomeDiscoveryPrompt.mac.name,
      now,
      const HomeMacCardShown(),
      HomePromptCardRow(
        key: _macAnchor,
        icon: Icons.laptop_mac,
        label: tuning.titleFor(locale) ?? context.l10n.getOmiForMac,
        subtitle: tuning.subtitleFor(locale),
        onTap: () async {
          if (_sharingMac) return;
          _sharingMac = true;
          const TypedEvents().emit(const HomeMacCardTapped());
          final opened = await shareOmiForMac(context, anchorKey: _macAnchor);
          _sharingMac = false;
          if (opened) {
            prefs.saveBool(retiredKey, true);
            prefs.saveInt(dismissedAtKey, 0);
          }
          if (mounted) setState(() {});
        },
        onDismiss: () {
          const TypedEvents().emit(const HomeMacCardDismissed());
          unawaited(prefs.saveBool(retiredKey, true));
          unawaited(prefs.saveInt(dismissedAtKey, clock.now().millisecondsSinceEpoch));
          setState(() {});
        },
      ),
    );
  }

  Widget? _tasks(BuildContext context, String uid, DateTime now, HomeCardTuning tuning, String locale) {
    final prefs = SharedPreferencesUtil();
    final tasksKey = 'homeDiscovery/tasksAnsweredAt/$uid';
    final count = context.select<ActionItemsProvider?, int?>((provider) => provider?.unresolvedTaskCount);
    if (count == null ||
        !homeTasksPromptDue(
          count,
          now,
          prefs.getInt(tasksKey),
          minOpen: tuning.minOpenTasks ?? 5,
          quietDays: tuning.quietDaysAfterDismiss ?? 14,
        )) {
      return null;
    }
    return _observed(
      uid,
      HomeDiscoveryPrompt.tasks.name,
      now,
      HomeTasksCardShown(count: count),
      HomePromptCardRow(
        key: const ValueKey('home_tasks_card'),
        icon: Icons.task_alt,
        label: tuning.titleFor(locale)?.replaceAll('{count}', '$count') ?? context.l10n.homeUnresolvedTasks(count),
        subtitle: tuning.subtitleFor(locale)?.replaceAll('{count}', '$count'),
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
      ),
    );
  }

  /// Counts one show per local day once the card is on screen. The agent card emits its own Shown.
  Widget _observed(String uid, String name, DateTime now, RegisteredEvent? shown, Widget child) {
    final prefs = SharedPreferencesUtil();
    final key = 'homeDiscovery/$name/shownDay/$uid';
    final showsKey = 'homeDiscovery/$name/shows/$uid';
    final day = homeDiscoveryLocalDay(now);
    return HomeRowRenderObserver(
      shouldObserve: () => prefs.uid == uid && prefs.getInt(key) != day,
      onComposited: () {
        prefs.saveInt(key, day);
        prefs.saveInt(showsKey, prefs.getInt(showsKey) + 1);
        if (shown != null) const TypedEvents().emit(shown);
      },
      child: child,
    );
  }
}

/// Holds the slot until it is on screen, then shows the card or the Home without it.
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
