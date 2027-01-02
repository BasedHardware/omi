// Timing and thresholds of the app's retention prompts and reminders, changeable without a release.
// The Omi flag store rule `mobile-retention-tuning` may carry a JSON payload for the accounts it
// admits, for example {"quiet_row_days": 7, "low_battery_percent": 15}. Every number has the
// shipped value as its default and an inclusive range; a missing, mistyped or out-of-range value
// keeps the default. Two lists ride in the same payload: the order of Home's prompts and the
// onboarding steps to leave out, each limited to the ids named here. Runbook: app/docs/retention-tuning.md.
import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'package:crypto/crypto.dart';

import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// One tunable number: its payload key, the shipped value and the range a payload may set.
enum RetentionKnob {
  /// Days without a conversation, and without the Omi connecting, before Home's quiet row.
  /// The title says "5 days" in every locale (quietPayerTitle), so a payload can only lengthen it.
  quietRowDays('quiet_row_days', 5, min: 5, max: 30),

  /// Days a remembered pendant stays unconnected before the pendant-stop question.
  pendantAbsenceDays('pendant_absence_days', 3, min: 1, max: 30),

  /// First recording: words heard before Continue appears when no voice sample is being learned.
  firstRecordingMinWords('first_recording_min_words', 15, min: 5, max: 60),

  /// First recording: words that turn Continue on even when the voice bar has not filled.
  firstRecordingFallbackWords('first_recording_fallback_words', 60, min: 20, max: 200),

  /// First recording: seconds of speech that fill the voice bar. The server needs 6.
  firstRecordingVoiceSeconds('first_recording_voice_seconds', 12, min: 6, max: 30),

  /// Pendant battery percent below which the low-battery notification fires.
  lowBatteryPercent('low_battery_percent', 20, min: 5, max: 50),

  /// Days away from Home after which a visit offers the setup reminder again.
  setupReminderReturnDays('setup_reminder_return_days', 30, min: 7, max: 180),

  /// Hours with no recording activity before the sync-stalled alert. An overnight charge is ~12.
  syncStallHours('sync_stall_hours', 24, min: 12, max: 168),

  /// Hours between two sync-stalled notifications while the stall lasts.
  syncStallAlertCooldownHours('sync_stall_alert_cooldown_hours', 24, min: 6, max: 168),

  /// Days behind the store version before the update toast replaces the quiet marker.
  updateToastAfterDays('update_toast_after_days', 2, min: 1, max: 30),

  /// Percent of accounts whose onboarding starts with connecting an Omi, and where nobody new goes past
  /// that step without one (DeviceGateFlow). The rest get today's order, with "Not Now" on Connect. Ask
  /// [RetentionTuning.picks]: the same accounts stay in as the number grows. A share here, not the rule's
  /// rollout, because the rule also carries values meant for everyone. 0 switches it off; a run past
  /// Connect ends in the order it began in.
  onboardingConnectFirst('onboarding_connect_first', 0, min: 0, max: 100),

  /// 1: the omi.me look outside onboarding, in light mode: its page colour, raised pill buttons and the
  /// colour wash behind Home. 0: today's look. Followed while the app runs, like the appearance setting.
  freshLook('fresh_look', 0, min: 0, max: 1);

  const RetentionKnob(this.wireName, this.fallback, {required this.min, required this.max});

  final String wireName;
  final int fallback;
  final int min;
  final int max;

  /// The value for the signed-in account: its payload's when valid, otherwise [fallback].
  int get value => RetentionTuning.value(this);
}

/// One tunable list of ids. Only the ids in [allowed] are ever accepted, so a payload cannot name
/// a prompt or a step this build keeps fixed. No list, or an empty one, is the shipped behaviour.
enum RetentionList {
  /// Home's prompt slot: these prompts are tried in the listed order, then the ones left out in
  /// their shipped order. Payment, a price the server changed, recordings at risk on the phone and
  /// the plan choice always come first and cannot be listed.
  homePromptOrder(
    'home_prompt_order',
    ['voice_profile', 'device_guide', 'new_owner_offer', 'free_minutes', 'locked_row', 'review'],
  ),

  /// Onboarding steps that are not shown. Sign-in, the data notice, the name, every permission,
  /// the language and pairing cannot be listed.
  onboardingSkip('onboarding_skip', ['first_memory', 'device_tutorial', 'about', 'found_omi', 'ai_tools']);

  const RetentionList(this.wireName, this.allowed);

  final String wireName;

  /// Every id a payload may name, in shipped order.
  final List<String> allowed;

  /// The accepted ids for the signed-in account, in payload order; empty without a valid list.
  List<String> get value => RetentionTuning.list(this);
}

/// Why a payload, or one value in it, was refused and the default kept.
enum RetentionTuningFault {
  /// The payload is not a JSON object, a number is not a whole number, a list is not a list of
  /// ids, or an id is listed twice.
  malformed('malformed'),

  /// A whole number outside the knob's range, or an id a list does not allow.
  outOfRange('out_of_range');

  const RetentionTuningFault(this.wireName);
  final String wireName;
}

/// A refused tuning payload or value, as the shared fallback fields.
class RetentionTuningFallbackEvent extends FallbackEvent {
  const RetentionTuningFallbackEvent(this.fault);
  final RetentionTuningFault fault;
  @override
  Map<String, String> toFields() => {
        'component': 'remote_tuning',
        'area': 'remote_tuning',
        'from': 'none',
        'to': 'none',
        'reason': fault.wireName,
        'outcome': ApiFallbackOutcome.degraded.name,
      };
}

typedef RetentionTuningParse = ({
  Map<RetentionKnob, int> values,
  Map<RetentionList, List<String>> lists,
  Set<RetentionTuningFault> faults,
});

abstract final class RetentionTuning {
  static const flag = 'mobile-retention-tuning';

  /// The last payload the store answered for one account, kept so a cold start applies it before
  /// the first flag read lands. Holds a one-way account digest and the payload only.
  static const cacheKey = 'retention_tuning_payload';
  static const maxPayloadChars = 2048;

  /// Whether the signed-in account is in the share that a percent [knob] names. A permanent place per
  /// account and knob, so raising the number only adds accounts.
  /// [whileLoading] lets an assigned onboarding plan choose the order until the first tuning
  /// answer for this account. A cached answer or a fresh rollback always takes precedence.
  static bool picks(RetentionKnob knob, {bool whileLoading = false}) {
    final share = knob.value;
    final uid = SharedPreferencesUtil().uid;
    if (uid.isEmpty) return false;
    if (_raw == null && _toldFor != uid && _consent) return whileLoading;
    if (share <= 0) return false;
    final digest = sha256.convert(utf8.encode('${knob.wireName}:$uid')).bytes;
    return ((digest[0] << 16) + (digest[1] << 8) + digest[2]) % 100 < share;
  }

  /// The accepted values in [payload]; knobs it leaves out, or sets wrongly, are absent.
  /// No payload at all is the normal case and is not a fault. Unknown keys are ignored: a newer
  /// build may read them.
  static RetentionTuningParse parse(Object? payload) {
    if (payload == null) return (values: const {}, lists: const {}, faults: const {});
    if (payload is String) {
      try {
        payload = jsonDecode(payload);
      } catch (_) {
        return _refused;
      }
    }
    if (payload is! Map) return _refused;
    final values = <RetentionKnob, int>{};
    final faults = <RetentionTuningFault>{};
    for (final knob in RetentionKnob.values) {
      if (!payload.containsKey(knob.wireName)) continue;
      final value = payload[knob.wireName];
      if (value is! int) {
        faults.add(RetentionTuningFault.malformed);
      } else if (value < knob.min || value > knob.max) {
        faults.add(RetentionTuningFault.outOfRange);
      } else {
        values[knob] = value;
      }
    }
    final lists = <RetentionList, List<String>>{};
    for (final list in RetentionList.values) {
      if (!payload.containsKey(list.wireName)) continue;
      final value = payload[list.wireName];
      if (value is! List) {
        faults.add(RetentionTuningFault.malformed);
        continue;
      }
      // Each id stands alone: a wrong one is dropped and the rest of the list still applies.
      final ids = <String>[];
      for (final id in value) {
        if (id is! String || ids.contains(id)) {
          faults.add(RetentionTuningFault.malformed);
        } else if (!list.allowed.contains(id)) {
          faults.add(RetentionTuningFault.outOfRange);
        } else {
          ids.add(id);
        }
      }
      if (ids.isNotEmpty) lists[list] = List.unmodifiable(ids);
    }
    return (values: values, lists: lists, faults: faults);
  }

  static const RetentionTuningParse _refused = (values: {}, lists: {}, faults: {RetentionTuningFault.malformed});

  static Map<RetentionKnob, int>? _values;
  static Map<RetentionList, List<String>> _lists = const {};
  static String? _owner;
  static bool _consent = true;
  static String? _raw;

  /// The account [changes] last spoke for.
  static String? _toldFor;
  static bool _started = false;

  /// Moves when a fresh answer from the store changed something, for a screen that must follow it while open.
  static final ValueNotifier<int> changes = ValueNotifier(0);

  static int value(RetentionKnob knob) {
    final uid = SharedPreferencesUtil().uid;
    final consent = AnalyticsManager.trackingEnabled;
    if (_values == null || _owner != uid || _consent != consent) _restore(uid, consent);
    return _values?[knob] ?? knob.fallback;
  }

  static List<String> list(RetentionList list) {
    final uid = SharedPreferencesUtil().uid;
    final consent = AnalyticsManager.trackingEnabled;
    if (_values == null || _owner != uid || _consent != consent) _restore(uid, consent);
    return _lists[list] ?? const [];
  }

  static String _digest(String uid) => sha256.convert(utf8.encode('retention-tuning:$uid')).toString();

  /// Loads what the store last answered for [uid] on this phone. Without tracking consent the
  /// flag store is never read, so a saved answer could never be withdrawn: defaults apply.
  static void _restore(String uid, bool consent) {
    _owner = uid;
    _consent = consent;
    _values = const {};
    _lists = const {};
    _raw = null;
    if (uid.isEmpty || !consent) return;
    try {
      final saved = SharedPreferencesUtil().getString(cacheKey);
      if (saved.isEmpty) return;
      final decoded = jsonDecode(saved);
      if (decoded is! Map || decoded['o'] != _digest(uid)) return;
      _raw = jsonEncode(decoded['p']);
      final parsed = parse(decoded['p']);
      _values = parsed.values;
      _lists = parsed.lists;
    } catch (_) {}
  }

  /// Takes the store's fresh answer for the signed-in account; null means no payload reaches it.
  /// A refused payload or value is reported once per payload, not on every read.
  static void apply(Object? payload, {void Function(FallbackEvent event)? report}) {
    final uid = SharedPreferencesUtil().uid;
    if (uid.isEmpty) return;
    if (_values == null || _owner != uid || _consent != AnalyticsManager.trackingEnabled) {
      _restore(uid, AnalyticsManager.trackingEnabled);
    }
    // The app on screen may still be drawn with the previous account's answer.
    final otherAccount = _toldFor != uid;
    _toldFor = uid;
    String? raw;
    try {
      raw = payload == null ? null : jsonEncode(payload);
    } catch (_) {
      raw = '';
    }
    if (raw == _raw) {
      if (otherAccount) changes.value++;
      return;
    }
    final fits = raw == null || (raw.isNotEmpty && raw.length <= maxPayloadChars);
    final parsed = fits ? parse(payload) : _refused;
    _values = parsed.values;
    _lists = parsed.lists;
    _raw = raw;
    for (final fault in parsed.faults) {
      (report ?? recordFallback)(RetentionTuningFallbackEvent(fault));
    }
    final prefs = SharedPreferencesUtil();
    unawaited((raw == null || !fits
            ? prefs.remove(cacheKey)
            : prefs.saveString(cacheKey, jsonEncode({'o': _digest(uid), 'p': payload})))
        .catchError((Object _) => false));
    changes.value++;
  }

  /// Follows the flag store for the app's lifetime: one read when an account's analytics identity
  /// settles, and again after every flag refresh any other reader triggers.
  static void start() {
    if (_started) return;
    _started = true;
    final analytics = AnalyticsManager();
    AnalyticsManager.settledIdentity.addListener(_onIdentity);
    analytics.featureFlagRefreshes.addListener(_onRefresh);
    _onIdentity();
  }

  static void _onIdentity() {
    if (AnalyticsManager.settledIdentity.value != null) unawaited(refresh());
  }

  /// Asks the store again. A successful reload notifies featureFlagRefreshes, which reads the payload.
  static Future<void> refresh() => AnalyticsManager().reloadFeatureFlags().catchError((Object _) => false);

  // The key is spelled out, not read from [flag], so the flag registry check finds this read.
  static Future<Object?> _storePayload() => AnalyticsManager().getFeatureFlagPayload('mobile-retention-tuning');

  static void _onRefresh() => unawaited(readNow().catchError((Object _) {}));

  /// Reads the payload from the loaded flag snapshot. A null answer counts as "no payload for this
  /// account" only while that same signed-in account still owns the settled identity.
  @visibleForTesting
  static Future<void> readNow({
    Future<Object?> Function()? readPayload,
    String? Function()? settledIdentity,
    void Function(FallbackEvent event)? report,
  }) async {
    final uid = SharedPreferencesUtil().uid;
    if (uid.isEmpty) return;
    final payload = await (readPayload ?? _storePayload)();
    final settled = (settledIdentity ?? () => AnalyticsManager().settledDistinctId)();
    if (SharedPreferencesUtil().uid != uid || settled != uid) return;
    apply(payload, report: report);
  }

  @visibleForTesting
  static void resetForTesting() {
    _values = null;
    _lists = const {};
    _owner = null;
    _raw = null;
    _toldFor = null;
    _consent = true;
  }
}
