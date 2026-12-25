// Home's quiet row for a reader whose saved Omi has recorded nothing for 5 days: every paying monthly
// reader and, behind the mobile-home-quiet-owner-row-v2 test, half of every other owner.
// It decides who sees it (unknown answers show nothing) and sends its two Subscription events.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:clock/clock.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/payment.dart' as payment_api;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/episodes/episode_presentation.dart';
import 'package:omi/pages/settings/device_settings.dart';
import 'package:omi/pages/settings/widgets/yearly_switch.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/experiments/home_quiet_owner_row_gate.dart';
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// How long a paying reader's Omi can go without a conversation before Home says so: 5 days unless
/// the tuning payload lengthens it. The copy says 5 days in every locale (quietPayerTitle), so the
/// payload range starts at 5; a shorter wait needs the copy changed with it.
Duration get quietPayerAfter => Duration(days: RetentionKnob.quietRowDays.value);

/// Whether the reader pays for a monthly price: no trial, no discount or prepaid coupon. Null when unknown.
typedef MonthlyPayerLoader = Future<bool?> Function();

/// The yearly-switch answer (backend `utils/yearly_switch.py` `refusal`) checks trial, discount, a
/// renewing status and a paid price before it checks the interval, so these answers all mean a paid,
/// undiscounted, non-trial monthly price. Any other answer, or none, is not proof.
const _paidMonthlyAnswers = {'eligible', 'holdout', 'currency', 'not_offered', 'no_yearly_price', 'no_savings'};

/// True for a paid monthly price, false for anything else (yearly, trial, discounted, free), null unread.
bool? paidMonthlyFromYearlySwitch(wire.GeneratedYearlySwitchResponse? offer) =>
    offer == null ? null : offer.eligible || _paidMonthlyAnswers.contains(offer.reason);

Future<bool?> _loadMonthlyPayer() async => paidMonthlyFromYearlySwitch(await payment_api.getYearlySwitch());

/// The server holds or has deferred audio for this account: the Omi recorded and the recordings are
/// waiting, so "Check your Omi" would be wrong.
bool _serverHoldsAudio(UserSubscriptionResponse response) {
  final held = response.heldAudio;
  final backlog = response.processingBacklog;
  return (held != null && (held.count > 0 || held.seconds > 0)) ||
      response.cloudHeldAudio != null ||
      (backlog != null &&
          (backlog.heldAudioCount > 0 ||
              backlog.heldAudioSeconds > 0 ||
              backlog.deferredConversations > 0 ||
              backlog.deferredSeconds > 0));
}

DateTime? _lastPendantConnection() => PendantAbsence.instance.lastConnectedAt(SharedPreferencesUtil().uid);

/// Home's quiet row for a paying monthly reader whose Omi has recorded nothing for 5 days.
///
/// Shown only when all hold: a paid monthly subscription with subscription UI allowed and no
/// payment issue (that row wins); an Omi pendant is paired and not connected, and the app has not
/// seen it connect within [quietPayerAfter]; the conversation list has loaded, unfiltered, and its
/// newest conversation is older than [quietPayerAfter]; the subscription read shows no audio held or
/// deferred on the server; and nothing is being recorded or is on its way to a conversation (live
/// capture, processing, held recordings, pendant audio waiting to sync). Unknown answers show
/// nothing. The row leaves by itself when a conversation arrives or the Omi connects. Check opens
/// the device page, the one the Home device chip opens for a paired Omi.
///
/// Every other owner in the same situation whose plan is read and is not a paid monthly price (the
/// free plan, or a Stripe plan the yearly-switch answer calls yearly, trial or discounted) is in the
/// `mobile-home-quiet-owner-row-v2` test (see [_QuietOwnerSlot]). A paid plan whose interval the app
/// cannot read (billed by Google Play, set to cancel, not active) is in neither.
class QuietPayerRow extends StatefulWidget {
  const QuietPayerRow({
    super.key,
    this.fallback = const SizedBox.shrink(),
    this.loadMonthlyPayer,
    this.rememberedDevice,
    this.lastPendantConnection,
    this.devicePage,
    this.readOwnerFlag,
    this.assignOwnerArm,
    this.recordOwnerExposure,
  });

  /// The next prompt when this row has nothing to show.
  final Widget fallback;

  /// Tests swap in a fake; defaults to the yearly-switch read.
  final MonthlyPayerLoader? loadMonthlyPayer;

  /// The pairing the app remembers before the device provider has read it; tests swap in a fake.
  final BtDevice Function()? rememberedDevice;

  /// When the app last saw this account's pendant connect, or null; tests swap in a fake.
  /// Defaults to [PendantAbsence.lastConnectedAt].
  final DateTime? Function()? lastPendantConnection;

  /// The page Check opens; tests swap in a plain page. Defaults to [DeviceSettings].
  final Widget Function()? devicePage;

  /// The quiet-owner test's rule read, arm and exposure; tests swap in fakes. Default to [HomeQuietOwnerRowGate].
  final Future<bool?> Function()? readOwnerFlag;
  final String Function(String uid)? assignOwnerArm;
  final void Function(String arm)? recordOwnerExposure;

  static final Map<String, Future<bool?>> _monthlyBySubscription = {};
  static final Map<String, bool?> _monthlyAnswered = {};
  static bool _shownThisSession = false;

  /// Accounts the quiet-owner rule enrolled this app session, and those whose exposure is recorded.
  static final Set<String> _ownerEnrolled = {};
  static final Set<String> _ownerExposed = {};

  @visibleForTesting
  static void resetSession() {
    _monthlyBySubscription.clear();
    _monthlyAnswered.clear();
    _shownThisSession = false;
    _ownerEnrolled.clear();
    _ownerExposed.clear();
  }

  @override
  State<QuietPayerRow> createState() => _QuietPayerRowState();
}

class _QuietPayerRowState extends State<QuietPayerRow> {
  /// The newest conversation the last settled list showed; kept while a refresh is in flight so
  /// the row does not drop out and back on every resume or pull. Null until a first load settles.
  DateTime? _settledNewest;

  @override
  Widget build(BuildContext context) {
    // A Stripe subscription whose monthly price is read below, the free plan (an owner), or nothing:
    // an unread plan, a payment issue (that row wins), audio the server holds or deferred, or a paid
    // plan whose interval the app cannot read.
    final plan = context.select<UsageProvider?, ({String? subscriptionId})?>((usage) {
      final response = usage?.subscription;
      if (response == null || response.paymentIssue != null || _serverHoldsAudio(response)) return null;
      final id = yearlySwitchCandidate(usage);
      if (id != null) return (subscriptionId: id);
      final plan = response.subscription.plan;
      return plan.isPaid || plan.isUnknown ? null : (subscriptionId: null);
    });
    final omiOffline = context.select<DeviceProvider?, bool>((device) {
      if (device == null || device.connectedDevice != null || device.isConnecting) return false;
      final paired = device.pairedDevice;
      final omi = paired != null && paired.id.isNotEmpty
          ? paired
          : (widget.rememberedDevice ?? () => SharedPreferencesUtil().btDevice)();
      return omi.id.isNotEmpty && omi.type == DeviceType.omi;
    });
    final list = context.select<ConversationProvider?, ({bool refreshing, DateTime? newest})>((list) {
      if (list == null ||
          list.conversationsLoadFailed ||
          list.hasActiveSearch ||
          list.showStarredOnly ||
          list.selectedFolderId != null ||
          list.selectedStartDate != null) {
        return (refreshing: false, newest: null);
      }
      if (list.isLoadingConversations) return (refreshing: true, newest: null);
      if (list.conversations.isEmpty) return (refreshing: false, newest: null);
      final first = list.conversations.first;
      return (refreshing: false, newest: first.startedAt ?? first.createdAt);
    });
    if (!list.refreshing) _settledNewest = list.newest;
    final newest = _settledNewest;
    if (plan == null || !omiOffline || newest == null) return widget.fallback;
    final now = clock.now();
    if (now.difference(newest) <= quietPayerAfter) return widget.fallback;
    // It connected recently and still nothing arrived: the owner wore it, so "check your Omi" is wrong.
    final connected = (widget.lastPendantConnection ?? _lastPendantConnection)();
    if (connected != null && now.difference(connected) <= quietPayerAfter) return widget.fallback;
    return _NothingInFlight(row: widget, subscriptionId: plan.subscriptionId);
  }
}

/// The second gate, mounted only once the cheap checks pass: anything being recorded or on its way
/// to a conversation means the reader is not quiet. Only after it clears is the plan interval read.
class _NothingInFlight extends StatelessWidget {
  const _NothingInFlight({required this.row, required this.subscriptionId});

  final QuietPayerRow row;

  /// Null for the free plan, which needs no interval read.
  final String? subscriptionId;

  @override
  Widget build(BuildContext context) {
    // A missing provider is an unknown answer: nothing.
    final capturing = context.select<CaptureProvider?, bool>(
      (capture) =>
          capture == null || EpisodePresentation.streamingSource(capture) != null || capture.isPendantBatchRecording,
    );
    final processing = context.select<ConversationProvider?, bool>(
      (list) => list == null || list.processingConversations.isNotEmpty,
    );
    final held = context.select<LocalRecordingsProvider?, bool>(
      (recordings) => recordings == null || recordings.recordings.isNotEmpty,
    );
    final waitingOnPendant = context.select<SyncProvider?, bool>(
      (sync) => sync == null || sync.missingWalsOnDevice.isNotEmpty,
    );
    // The open v3 conversation is Home's top row and is not in the conversation list.
    final liveWindow = context.select<ConversationsV3Provider?, bool>((v3) => v3 == null || v3.live != null);
    if (capturing || processing || held || waitingOnPendant || liveWindow) return row.fallback;
    final id = subscriptionId;
    if (id == null) return _QuietOwnerSlot(row: row);
    if (QuietPayerRow._monthlyAnswered.containsKey(id)) return _forPlan(QuietPayerRow._monthlyAnswered[id]);
    final monthly = QuietPayerRow._monthlyBySubscription.putIfAbsent(id, () async {
      final answer = await (row.loadMonthlyPayer ?? _loadMonthlyPayer)();
      QuietPayerRow._monthlyAnswered[id] = answer;
      return answer;
    });
    return FutureBuilder<bool?>(
        future: monthly,
        builder: (context, snapshot) =>
            snapshot.connectionState == ConnectionState.done ? _forPlan(snapshot.data) : const SizedBox.shrink());
  }

  /// A paid monthly price keeps the row; any other answer is an owner in the test; none is nothing.
  Widget _forPlan(bool? monthly) => switch (monthly) {
        true => _QuietRow(devicePage: row.devicePage),
        false => _QuietOwnerSlot(row: row),
        null => row.fallback,
      };
}

/// The `mobile-home-quiet-owner-row-v2` test at its opportunity: an owner who is not paying monthly, signed
/// in, with the Home tab selected in the foreground. The rule is read there; an on answer holds for the
/// app session, an off, failed or late one shows nothing and is read again at the next opportunity.
/// Both arms record the exposure once per app session; the test arm shows the same row, control
/// shows nothing (today's Home).
class _QuietOwnerSlot extends StatefulWidget {
  const _QuietOwnerSlot({required this.row});

  final QuietPayerRow row;

  @override
  State<_QuietOwnerSlot> createState() => _QuietOwnerSlotState();
}

class _QuietOwnerSlotState extends State<_QuietOwnerSlot> with WidgetsBindingObserver {
  bool _foreground = switch (WidgetsBinding.instance.lifecycleState) {
    null || AppLifecycleState.resumed => true,
    _ => false,
  };
  bool _onHome = false;
  String? _readFor;
  bool _reading = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final foreground = state == AppLifecycleState.resumed;
    if (_foreground == foreground) return;
    setState(() {
      _foreground = foreground;
      if (foreground) _readFor = null;
    });
  }

  @override
  Widget build(BuildContext context) {
    final uid = SharedPreferencesUtil().uid;
    final index = context.select<HomeProvider?, int?>((home) => home?.selectedIndex);
    _onHome = (index == null || index == HomeProvider.homeTab) && (ModalRoute.isCurrentOf(context) ?? true);
    if (uid.isEmpty) return widget.row.fallback;
    if (!QuietPayerRow._ownerEnrolled.contains(uid)) {
      if (_onHome && _foreground && _readFor != uid) {
        _readFor = uid;
        _reading = true;
        unawaited((widget.row.readOwnerFlag ?? HomeQuietOwnerRowGate.read)().then((on) {
          if (on == true) QuietPayerRow._ownerEnrolled.add(uid);
          if (mounted && _readFor == uid) setState(() => _reading = false);
        }));
      }
      return _reading ? const SizedBox.shrink() : widget.row.fallback;
    }
    final arm = (widget.row.assignOwnerArm ?? HomeQuietOwnerRowGate.arm)(uid);
    if (_onHome && _foreground && !QuietPayerRow._ownerExposed.contains(uid)) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted || !_onHome || !_foreground || SharedPreferencesUtil().uid != uid) return;
        if (QuietPayerRow._ownerExposed.add(uid)) (widget.row.recordOwnerExposure ?? HomeQuietOwnerRowGate.record)(arm);
      });
    }
    return arm == 'test' ? _QuietRow(devicePage: widget.row.devicePage, owner: true) : widget.row.fallback;
  }
}

class _QuietRow extends StatefulWidget {
  const _QuietRow({this.devicePage, this.owner = false});

  final Widget Function()? devicePage;

  /// An owner in the quiet-owner test rather than a paying monthly reader; both events carry it.
  final bool owner;

  @override
  State<_QuietRow> createState() => _QuietRowState();
}

class _QuietRowState extends State<_QuietRow> {
  @override
  void initState() {
    super.initState();
    if (!QuietPayerRow._shownThisSession) {
      QuietPayerRow._shownThisSession = true;
      const TypedEvents().emit(SubscriptionQuietRowShown(ownerAudience: widget.owner ? 1 : null));
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return HomeRowShell(
      key: const ValueKey('quiet_payer_row'),
      tile: HomeRowTile(child: Icon(Icons.sensors_off_outlined, size: 20, color: OmiColors.textPrimary)),
      title: l10n.quietPayerTitle,
      subtitle: l10n.quietPayerMessage,
      trailing: HomeRowShell.chevron(),
      semanticsHint: l10n.quietPayerCheck,
      onTap: () {
        const TypedEvents().emit(SubscriptionQuietRowTapped(ownerAudience: widget.owner ? 1 : null));
        routeToPage(context, widget.devicePage?.call() ?? const DeviceSettings());
      },
    );
  }
}
