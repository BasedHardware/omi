// Reads the Omi rules that keep Home's three discovery cards on, and what each rule's optional JSON
// payload changes about its card. A rule that is on shows its card to every eligible account;
// turning it off restores the previous Home. A missing or malformed payload keeps the built-in card.
// A fourth rule lists cards the server defines itself, for the same slot.
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// What a rule's payload may change. Every field is optional and null keeps the built-in value:
///
///     {"text": {"title": "Ask ChatGPT about your day", "subtitle": {"es": "…"}},
///      "first_day": 2, "every_days": 3, "show_days": [2, 9], "max_shows": 4,
///      "quiet_days_after_dismiss": 30, "min_open_tasks": 5, "percent": 100}
///
/// Days count from 1, the first local day the account saw Home with its pendant. `show_days`
/// replaces `first_day` and `every_days`. A title or subtitle is one string for every language or a
/// map by locale (`pt_BR`, then `pt`); a language it lacks keeps the app's own string. `{count}` in
/// the tasks card's text is the number of open tasks.
class HomeCardTuning {
  const HomeCardTuning({
    this.title,
    this.subtitle,
    this.firstDay,
    this.everyDays,
    this.showDays,
    this.maxShows,
    this.quietDaysAfterDismiss,
    this.minOpenTasks,
    this.percent = 100,
  });

  static const none = HomeCardTuning();

  /// A String, or a Map<String, String> by locale.
  final Object? title;
  final Object? subtitle;
  final int? firstDay;
  final int? everyDays;
  final List<int>? showDays;
  final int? maxShows;
  final int? quietDaysAfterDismiss;
  final int? minOpenTasks;

  /// Share of accounts that get the card; the rest keep Home without it.
  final int percent;

  /// The payload's settings. Throws [FormatException] when any known field is not what it should
  /// be, so one typo never applies half a payload.
  static HomeCardTuning parse(Object? payload) {
    if (payload == null) return none;
    if (payload is String) payload = jsonDecode(payload);
    if (payload is! Map) throw const FormatException('payload is not an object');
    final fields = payload;
    int? whole(String key, int min, int max) {
      final value = fields[key];
      if (value == null) return null;
      if (value is! int || value < min || value > max) throw FormatException('$key out of range');
      return value;
    }

    Object? text(Object? value) {
      bool line(Object? v) => v is String && v.trim().isNotEmpty && v.length <= 160;
      if (value == null || line(value)) return value;
      if (value is Map && value.isNotEmpty && value.entries.every((e) => e.key is String && line(e.value))) {
        return {for (final e in value.entries) e.key as String: e.value as String};
      }
      throw const FormatException('text is not a line or a map of lines by locale');
    }

    final texts = fields['text'];
    if (texts != null && texts is! Map) throw const FormatException('text is not an object');
    final days = fields['show_days'];
    if (days != null && (days is! List || days.isEmpty || days.length > 100 || days.any((d) => d is! int || d < 1))) {
      throw const FormatException('show_days is not a list of day numbers');
    }
    return HomeCardTuning(
      title: text((texts as Map?)?['title']),
      subtitle: text(texts?['subtitle']),
      firstDay: whole('first_day', 1, 3650),
      everyDays: whole('every_days', 1, 3650),
      showDays: (days as List?)?.cast<int>(),
      maxShows: whole('max_shows', 1, 10000),
      quietDaysAfterDismiss: whole('quiet_days_after_dismiss', 0, 3650),
      minOpenTasks: whole('min_open_tasks', 1, 10000),
      percent: whole('percent', 0, 100) ?? 100,
    );
  }

  /// Whether the card owns local day [day] (1 is the first day). [first] and [every] are the
  /// card's own days when the payload names none: the three built-in cards take turns from days 2,
  /// 3 and 4, and a server-defined card is offered every day.
  bool scheduled(int day, {required int first, required int every}) {
    final days = showDays;
    if (days != null) return days.contains(day);
    final from = firstDay ?? first;
    return day >= from && (day - from) % (everyDays ?? every) == 0;
  }

  static String? _line(Object? text, String locale) {
    if (text is String) return text;
    if (text is! Map) return null;
    final tag = locale.replaceAll('-', '_');
    return (text[tag] ?? text[tag.split('_').first]) as String?;
  }

  String? titleFor(String locale) => _line(title, locale);
  String? subtitleFor(String locale) => _line(subtitle, locale);

  /// Stable per rule and account, so the same accounts stay in as [percent] grows.
  bool includes(String key, String uid) {
    if (percent >= 100) return true;
    final bytes = sha256.convert(utf8.encode('$key.percent.v1.$uid')).bytes;
    return ((bytes[0] << 16) | (bytes[1] << 8) | bytes[2]) % 100 < percent;
  }
}

/// Where a server-defined card may lead: one of the app's own places, or a page on omi.me.
enum HomeRemoteCardAction { tasks, connectAgent, url }

/// One card the server defines, from the list in the [HomeDiscoveryPromptGate.remoteFlag] payload:
///
///     {"cards": [{"id": 7, "text": {"title": "New: ask Omi in ChatGPT"}, "action": "connect_agent",
///                 "start": "2026-12-22", "end": "2027-01-05", "max_shows": 3, "percent": 50}]}
///
/// `id` is a whole number that never changes for a card; `text.title` is required; `action` is
/// `tasks`, `connect_agent` or an https link on omi.me. `start` and `end` are local dates,
/// both included. The other fields are [HomeCardTuning]'s. Offered every day unless it says otherwise.
class HomeRemoteCard {
  const HomeRemoteCard({
    required this.id,
    required this.tuning,
    required this.action,
    this.link,
    this.start,
    this.end,
  });

  final int id;
  final HomeCardTuning tuning;
  final HomeRemoteCardAction action;
  final Uri? link;
  final DateTime? start;
  final DateTime? end;

  /// The name its exposure is counted under when it holds some accounts out.
  String get exposureKey => '${HomeDiscoveryPromptGate.remoteFlag}.$id';

  bool liveOn(DateTime now) {
    final today = DateTime(now.year, now.month, now.day);
    return !(start?.isAfter(today) ?? false) && !(end?.isBefore(today) ?? false);
  }

  /// One entry. Throws [FormatException] when any part of it is not what it should be.
  static HomeRemoteCard parse(Object? entry) {
    if (entry is! Map) throw const FormatException('card is not an object');
    final id = entry['id'];
    if (id is! int || id < 1) throw const FormatException('id is not a positive whole number');
    final tuning = HomeCardTuning.parse(entry);
    if (tuning.title == null) throw const FormatException('a card needs text.title');
    DateTime? day(String key) {
      final value = entry[key];
      if (value == null) return null;
      final match = value is String ? RegExp(r'^(\d{4})-(\d{2})-(\d{2})$').firstMatch(value) : null;
      if (match == null) throw FormatException('$key is not a YYYY-MM-DD date');
      return DateTime(int.parse(match[1]!), int.parse(match[2]!), int.parse(match[3]!));
    }

    final action = entry['action'];
    final link = action is String && action.startsWith('https://') ? Uri.tryParse(action) : null;
    final kind = switch (action) {
      'tasks' => HomeRemoteCardAction.tasks,
      'connect_agent' => HomeRemoteCardAction.connectAgent,
      _ when link != null && (link.host == 'omi.me' || link.host.endsWith('.omi.me')) => HomeRemoteCardAction.url,
      _ => throw const FormatException('action is not an allowed place'),
    };
    return HomeRemoteCard(
      id: id,
      tuning: tuning,
      action: kind,
      link: kind == HomeRemoteCardAction.url ? link : null,
      start: day('start'),
      end: day('end'),
    );
  }
}

class HomeDiscoveryFlags {
  const HomeDiscoveryFlags({
    required this.agent,
    required this.mac,
    required this.tasks,
    this.agentTuning = HomeCardTuning.none,
    this.macTuning = HomeCardTuning.none,
    this.tasksTuning = HomeCardTuning.none,
    this.remote = const [],
  });

  final bool agent;
  final bool mac;
  final bool tasks;
  final HomeCardTuning agentTuning;
  final HomeCardTuning macTuning;
  final HomeCardTuning tasksTuning;

  /// Server-defined cards, in the order the rule lists them. Empty while the rule is off.
  final List<HomeRemoteCard> remote;
}

abstract final class HomeDiscoveryPromptGate {
  static const agentFlag = _AgentPrompt.enabledFlag;
  static const macFlag = _MacPrompt.enabledFlag;
  static const tasksFlag = _TasksPrompt.enabledFlag;
  static const remoteFlag = _RemoteCards.enabledFlag;

  // Debug builds without a flag store: OMI_HOME_*_CARD=1 turns a rule on, *_PAYLOAD is its JSON payload.
  static const _debugAgent = String.fromEnvironment('OMI_HOME_AI_CARD') == '1';
  static const _debugMac = String.fromEnvironment('OMI_HOME_MAC_CARD') == '1';
  static const _debugTasks = String.fromEnvironment('OMI_HOME_TASKS_CARD') == '1';
  static const _debugPayloads = {
    agentFlag: String.fromEnvironment('OMI_HOME_AI_CARD_PAYLOAD'),
    macFlag: String.fromEnvironment('OMI_HOME_MAC_CARD_PAYLOAD'),
    tasksFlag: String.fromEnvironment('OMI_HOME_TASKS_CARD_PAYLOAD'),
    remoteFlag: String.fromEnvironment('OMI_HOME_CARDS_PAYLOAD'),
  };

  /// Payloads already reported as malformed, so a bad one counts once and not on every refresh.
  static final _reported = <String>{};

  /// The built-in card for a payload that cannot be used, reported once as a fallback.
  @visibleForTesting
  static HomeCardTuning tuning(String key, Object? payload, {void Function()? onMalformed}) {
    try {
      return HomeCardTuning.parse(payload);
    } catch (_) {
      _report(key, payload, onMalformed);
      return HomeCardTuning.none;
    }
  }

  static void _report(String key, Object? payload, void Function()? onMalformed) {
    if (!_reported.add('$key:$payload')) return;
    (onMalformed ??
        () => recordFallback(
              const ApiFallbackEvent(reason: ApiFallbackReason.error, outcome: ApiFallbackOutcome.recovered),
            ))();
  }

  /// The cards in the list rule's payload. An entry that cannot be used, or that repeats an id, is
  /// left out and reported once; the rest stay. A payload that is not a list of cards gives none.
  @visibleForTesting
  static List<HomeRemoteCard> remoteCards(Object? payload, {void Function()? onMalformed}) {
    if (payload == null) return const [];
    Object? decoded = payload;
    try {
      if (decoded is String) decoded = jsonDecode(decoded);
    } catch (_) {
      decoded = null;
    }
    final entries = decoded is Map ? decoded['cards'] : null;
    if (entries is! List) {
      _report(remoteFlag, payload, onMalformed);
      return const [];
    }
    final cards = <HomeRemoteCard>[];
    for (final entry in entries.take(20)) {
      try {
        final card = HomeRemoteCard.parse(entry);
        if (cards.any((other) => other.id == card.id)) throw const FormatException('id repeats');
        cards.add(card);
      } catch (_) {
        _report(remoteFlag, entry, onMalformed);
      }
    }
    return cards;
  }

  /// Counts an account for a rule that holds some accounts out, with the side it landed on.
  static void recordExposure(String key, String arm) => AnalyticsManager().recordFeatureFlagExposure(key, arm);

  /// The three rules, or null when the read failed or ran late.
  static Future<HomeDiscoveryFlags?> read() async {
    if (kDebugMode && (_debugAgent || _debugMac || _debugTasks || _debugPayloads[remoteFlag]!.isNotEmpty)) {
      HomeCardTuning debug(String key) => tuning(key, _debugPayloads[key]!.isEmpty ? null : _debugPayloads[key]);
      return HomeDiscoveryFlags(
        agent: _debugAgent,
        mac: _debugMac,
        tasks: _debugTasks,
        agentTuning: debug(agentFlag),
        macTuning: debug(macFlag),
        tasksTuning: debug(tasksFlag),
        remote: remoteCards(_debugPayloads[remoteFlag]!.isEmpty ? null : _debugPayloads[remoteFlag]),
      );
    }
    if (!AnalyticsManager.trackingEnabled) return const HomeDiscoveryFlags(agent: false, mac: false, tasks: false);
    final analytics = AnalyticsManager();
    try {
      if (!await analytics.reloadFeatureFlags().timeout(const Duration(seconds: 5))) return null;
      Future<HomeCardTuning> card(String key) async => tuning(key, await analytics.getFeatureFlagPayload(key));
      return HomeDiscoveryFlags(
        agent: analytics.isBooleanFeatureEnabledCached(agentFlag),
        mac: analytics.isBooleanFeatureEnabledCached(macFlag),
        tasks: analytics.isBooleanFeatureEnabledCached(tasksFlag),
        agentTuning: await card(agentFlag),
        macTuning: await card(macFlag),
        tasksTuning: await card(tasksFlag),
        remote: remoteCards(await analytics.getFeatureFlagPayload(remoteFlag)),
      );
    } catch (_) {
      return null;
    }
  }
}

abstract final class _AgentPrompt {
  static const enabledFlag = 'mobile-home-ai-card';
}

abstract final class _MacPrompt {
  static const enabledFlag = 'mobile-home-mac-card';
}

abstract final class _TasksPrompt {
  static const enabledFlag = 'mobile-home-tasks-card';
}

abstract final class _RemoteCards {
  static const enabledFlag = 'mobile-home-cards';
}
