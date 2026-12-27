// Home's alert card for recordings kept only on this phone (Transcribe Later). The user chose to
// keep this audio on the phone and nothing uploads it on its own, so waiting is normal and is not an
// alert. The card speaks up only when waiting has become a problem the user can fix:
//
// - a send failed and trying again can help;
// - the oldest recording that can still be sent is 45 to 59 days old (the server refuses audio 60
//   days old or older);
// - the phone cannot save audio.
//
// A storage failure takes priority even during uploads or processing. Other alerts wait until
// that work finishes. A failed send and a storage failure are problems: the row stays until they
// are fixed. Old audio alone is a reminder: swiping the row away, like Remind Me in 3 Days in the
// sheet, hides it for 3 days unless a new trigger appears, and never past the day before the oldest
// recording's 60-day limit. Recordings 60 days old or older never bring the row back; the sheet and
// the Activity log list them as too old to transcribe, with Save and Delete. Nothing is deleted on
// its own. The rules are in [phoneOnlyAlert] and [phoneOnlySnoozeUntil], pure functions.

import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';

import 'package:clock/clock.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/pages/activity/on_this_phone_section.dart' show sendableFromPhone;
import 'package:omi/pages/activity/save_phone_audio.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/conversations/sync_pending_work.dart' show openOfflineSyncDetails;
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/app_review_service.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// From this age on, a recording kept on the phone is worth an alert.
const int phoneOnlyWarnAgeDays = 45;

/// Recordings made before this moment never bring back the old-audio row. On this date the unified
/// WAL custody migration (846967bfc48, "unify native phone recordings under WAL custody") turned
/// every older unsent native recording into a held one, so a backlog the person never chose to keep
/// would otherwise all age into the row at once. A fixed historical date, not a rolling window, so it
/// needs no flag. Only the aging trigger and the row's count and "Send before" date ignore these
/// recordings: a failed send or a full phone still shows, and the sheet and the Activity log list
/// them as usual (Transcribe under 60 days, Too old to transcribe after).
final DateTime phoneOnlyAgingBacklogCutoff = DateTime.utc(2026, 10, 22);

/// How long a swipe and Remind Me in 3 Days hide the card.
const Duration phoneOnlySnoozeLength = Duration(days: 3);

/// Why the card shows. The card's copy follows the first one present in this order.
enum PhoneOnlyTrigger { storage, aging, failed }

/// The last Dismiss or Remind: until when, and which triggers were present then.
@immutable
class PhoneOnlySnooze {
  const PhoneOnlySnooze({required this.until, required this.keys});

  final DateTime until;
  final Set<String> keys;

  Map<String, Object> toJson() => {'until': until.millisecondsSinceEpoch, 'keys': keys.toList()};

  static PhoneOnlySnooze? fromJson(String raw) {
    try {
      final value = jsonDecode(raw);
      if (value is! Map || value['until'] is! int || value['keys'] is! List) return null;
      return PhoneOnlySnooze(
        until: DateTime.fromMillisecondsSinceEpoch(value['until'] as int),
        keys: {
          for (final k in value['keys'] as List)
            if (k is String) k
        },
      );
    } catch (_) {
      return null;
    }
  }
}

/// What the card says and the recordings its sheet lists.
@immutable
class PhoneOnlyAlertState {
  const PhoneOnlyAlertState({
    required this.trigger,
    required this.keys,
    required this.recordings,
    this.storageUnknown = false,
  });

  final PhoneOnlyTrigger trigger;

  /// Recording paused because free space could not be read, not because the phone is known full.
  final bool storageUnknown;

  /// One key per trigger instance (`failed:<id>`, `aging:<id>`, `storage:<engaged ms>`): a key not
  /// in the last snooze is a new trigger and brings the card back early.
  final Set<String> keys;

  /// The recordings kept only on this phone that the server still takes (under 60 days old),
  /// oldest first.
  final List<LocalRecording> recordings;

  /// The recordings the row counts: [recordings] without the pre-migration backlog
  /// ([phoneOnlyAgingBacklogCutoff]).
  List<LocalRecording> get counted => [
        for (final r in recordings)
          if (!_inBacklog(r)) r,
      ];

  /// When the oldest counted recording that can still be sent reaches the server's age limit.
  DateTime? get sendBefore {
    for (final r in recordings) {
      if (_canSend(r) && !_inBacklog(r)) return r.startedAt.add(const Duration(days: phoneOnlyMaxAgeDays));
    }
    return null;
  }

  /// Old audio alone is a reminder the reader may swipe away. A failed send or a paused recording
  /// is a problem: the row stays until it is fixed.
  bool get dismissible => keys.every((k) => k.startsWith('aging:'));
}

bool _inBacklog(LocalRecording r) => r.startedAt.isBefore(phoneOnlyAgingBacklogCutoff);

/// Waiting to be sent, or failed where sending again can help.
bool _canSend(LocalRecording r) =>
    r.state == LocalRecordingState.pending || (r.state == LocalRecordingState.failed && r.retryCanHelp);

/// When a Dismiss or Remind at [now] hides the card until: 3 days, cut short so the card is back
/// the day before the oldest recording passes the 60-day limit ([sendBefore]). Null when there is no
/// room left to hide it, because a hidden card then means losing the recording.
DateTime? phoneOnlySnoozeUntil({required DateTime now, DateTime? sendBefore}) {
  var until = now.add(phoneOnlySnoozeLength);
  if (sendBefore != null) {
    final lastCall = sendBefore.subtract(const Duration(days: 1));
    if (lastCall.isBefore(until)) until = lastCall;
  }
  return until.isAfter(now) ? until : null;
}

/// Days until [r] passes the server's age limit, never below 0.
int phoneOnlyDaysLeft(LocalRecording r, DateTime now) {
  final left = phoneOnlyMaxAgeDays - phoneOnlyAgeDays(r, now);
  return left < 0 ? 0 : left;
}

/// Whether the card shows, and why. Null when it stays hidden.
PhoneOnlyAlertState? phoneOnlyAlert({
  required List<LocalRecording> recordings,
  required bool onDeviceActive,
  required DateTime now,
  CaptureStorageAtRisk? storage,
  PhoneOnlySnooze? snooze,
}) {
  // Work on an earlier recording does not protect the one that cannot be saved now.
  final storageBlocked = storage != null && !storage.isEarlyWarning;
  if (!storageBlocked) {
    if (recordings.any((r) => r.isBusy)) return null;
    if (onDeviceActive && recordings.any((r) => r.state == LocalRecordingState.pending)) return null;
  }
  // A recording kept for on-device transcription only is never sent, so it never ages out. One 60
  // days old or older can no longer be sent: it never triggers the card or counts in it.
  final kept = [
    for (final r in recordings)
      if (!r.onDeviceOnly && !phoneOnlyTooOld(r, now)) r,
  ]..sort((a, b) => a.timerStart.compareTo(b.timerStart));
  final keys = <String>{};
  PhoneOnlyTrigger? trigger;
  void add(PhoneOnlyTrigger t, String key) {
    keys.add(key);
    if (trigger == null || t.index < trigger!.index) trigger = t;
  }

  // Keyed by the episode: a phone that frees space and fills again is a new trigger. The episode
  // start is minted again on launch, so a snoozed card comes back after a restart while recording
  // is still paused, which errs on the side of not losing audio.
  if (storageBlocked) {
    add(PhoneOnlyTrigger.storage, 'storage:${storage.engagedAt.millisecondsSinceEpoch}');
  }
  for (final r in kept) {
    if (_canSend(r) && !_inBacklog(r) && phoneOnlyAgeDays(r, now) >= phoneOnlyWarnAgeDays) {
      add(PhoneOnlyTrigger.aging, 'aging:${r.id}');
    }
    if (r.state == LocalRecordingState.failed && r.retryCanHelp) add(PhoneOnlyTrigger.failed, 'failed:${r.id}');
  }
  final shown = trigger;
  if (shown == null) return null;
  if (snooze != null && now.isBefore(snooze.until) && keys.every(snooze.keys.contains)) return null;
  return PhoneOnlyAlertState(
    trigger: shown,
    keys: keys,
    recordings: kept,
    storageUnknown: storage?.reason == 'disk_space_unknown',
  );
}

/// The snooze, per signed-in account, in SharedPreferences.
class PhoneOnlySnoozeStore extends ChangeNotifier {
  PhoneOnlySnoozeStore._();

  static final PhoneOnlySnoozeStore instance = PhoneOnlySnoozeStore._();

  String get _key => 'phoneOnlyAlertSnooze:${SharedPreferencesUtil().uid}';

  PhoneOnlySnooze? read() {
    final raw = SharedPreferencesUtil().getString(_key);
    return raw.isEmpty ? null : PhoneOnlySnooze.fromJson(raw);
  }

  /// Hides the card for [keys] until [until] (from [phoneOnlySnoozeUntil]).
  Future<void> snooze(Set<String> keys, {required DateTime until}) async {
    final value = PhoneOnlySnooze(until: until, keys: keys);
    await SharedPreferencesUtil().saveString(_key, jsonEncode(value.toJson()));
    notifyListeners();
  }
}

/// Reads the live inputs for [phoneOnlyAlert]. Callers rebuild on [phoneOnlyAlertListenable]; the
/// recordings are selected by what the rules read, so playback progress does not rebuild Home.
PhoneOnlyAlertState? currentPhoneOnlyAlert(BuildContext context) {
  context.select<LocalRecordingsProvider?, String>((p) => [
        for (final r in p?.recordings ?? const <LocalRecording>[])
          '${r.id}|${r.state.name}|${r.retryCanHelp}|${r.onDeviceOnly}',
      ].join(','));
  final recordings = context.read<LocalRecordingsProvider?>()?.recordings ?? const <LocalRecording>[];
  return phoneOnlyAlert(
    recordings: recordings,
    onDeviceActive: OnDeviceTranscriptionController.instance.isActive,
    storage: CaptureWedgeMonitor.instance.storageAtRisk,
    now: clock.now(),
    snooze: PhoneOnlySnoozeStore.instance.read(),
  );
}

/// Everything besides the recordings list that can change the card. Built from the current
/// instances on each read: the monitor and controller singletons can be replaced (and the old ones
/// disposed), so a merge captured once would keep listening to a disposed notifier.
Listenable get phoneOnlyAlertListenable => Listenable.merge([
      CaptureWedgeMonitor.instance,
      OnDeviceTranscriptionController.instance,
      PhoneOnlySnoozeStore.instance,
    ]);

/// The card: one Home row (tile, title, one status line, chevron); the whole row opens the sheet (or,
/// for a full phone with nothing kept on it, Offline Sync's phone storage). Old audio alone swipes
/// away; a failed send or a paused recording does not.
class PhoneOnlyAlertCard extends StatefulWidget {
  const PhoneOnlyAlertCard({super.key, required this.alert, this.snoozeStore});

  final PhoneOnlyAlertState alert;

  /// Injectable for tests; defaults to [PhoneOnlySnoozeStore.instance].
  final PhoneOnlySnoozeStore? snoozeStore;

  @override
  State<PhoneOnlyAlertCard> createState() => _PhoneOnlyAlertCardState();
}

class _PhoneOnlyAlertCardState extends State<PhoneOnlyAlertCard> {
  String? _shownFor;

  PhoneOnlySnoozeStore get _store => widget.snoozeStore ?? PhoneOnlySnoozeStore.instance;

  void _dismiss(DateTime until) {
    OmiHaptics.selection();
    PlatformManager.instance.analytics.phoneOnlyAlertDismissed(trigger: widget.alert.trigger.name, via: 'swipe');
    unawaited(_store.snooze(widget.alert.keys, until: until));
  }

  Future<void> _open() async {
    OmiHaptics.selection();
    PlatformManager.instance.analytics.phoneOnlyAlertTapped(trigger: widget.alert.trigger.name);
    if (widget.alert.recordings.isEmpty) {
      final sync = context.read<SyncProvider?>();
      if (sync != null) openOfflineSyncDetails(context, sync, phoneLocal: true);
      return;
    }
    await showPhoneOnlySheet(
      context,
      keys: widget.alert.keys,
      trigger: widget.alert.trigger,
      sendBefore: widget.alert.sendBefore,
      snoozeStore: _store,
    );
  }

  @override
  Widget build(BuildContext context) {
    final alert = widget.alert;
    // omi-perf-allow: sort-in-build -- one key per trigger, a handful at most
    final shownFor = (alert.keys.toList()..sort()).join(',');
    if (_shownFor != shownFor) {
      _shownFor = shownFor;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _shownFor == shownFor) {
          PlatformManager.instance.analytics.phoneOnlyAlertShown(trigger: alert.trigger.name);
        }
      });
    }
    final l10n = context.l10n;
    final dates = OmiDateFormat.of(context);
    // Near the oldest recording's limit there is no room left to hide it: a hidden row would mean
    // losing the recording.
    final snoozeUntil = alert.dismissible ? phoneOnlySnoozeUntil(now: clock.now(), sendBefore: alert.sendBefore) : null;
    final (IconData icon, String title, String subtitle) = switch (alert.trigger) {
      PhoneOnlyTrigger.storage => (
          Icons.sd_storage_outlined,
          // A failed free-space read is not a full phone.
          alert.storageUnknown ? l10n.activityAttentionStorageUnknownTitle : l10n.phoneOnlyCannotSave,
          alert.storageUnknown ? l10n.phoneOnlyRecordingPaused : l10n.phoneOnlyFreeSpace
        ),
      PhoneOnlyTrigger.aging => (
          Icons.smartphone_rounded,
          l10n.phoneOnlyCardTitle(alert.counted.length),
          l10n.phoneOnlySendBefore(dates.monthDay(alert.sendBefore!)),
        ),
      PhoneOnlyTrigger.failed => (
          Icons.priority_high_rounded,
          l10n.homeRecordingCouldNotSend,
          l10n.phoneOnlyTapToTryAgain
        ),
    };
    return HomeRowShell(
      key: const ValueKey('phone_only_alert_card'),
      tile: HomeRowTile(child: Icon(icon, size: 20, color: OmiColors.warning)),
      title: title,
      titleMaxLines: alert.trigger == PhoneOnlyTrigger.storage ? null : 1,
      subtitle: subtitle,
      subtitleMaxLines: alert.trigger == PhoneOnlyTrigger.storage ? null : 1,
      semanticsLabel: '$title, $subtitle',
      trailing: HomeRowShell.chevron(),
      onTap: _open,
      onDismiss: snoozeUntil == null ? null : () => _dismiss(snoozeUntil),
      dismissLabel: l10n.dismiss,
    );
  }
}

/// The sheet behind the card: every recording kept only on this phone with play, when it was
/// recorded, its length, the days left before the 60-day limit (or that it is too old to transcribe)
/// and Save, then Transcribe All, Save All and Remind Me in 3 Days. A recording too old to transcribe
/// also offers Delete, with the usual confirm; Transcribe All skips it.
Future<void> showPhoneOnlySheet(
  BuildContext context, {
  required Set<String> keys,
  required PhoneOnlyTrigger trigger,
  DateTime? sendBefore,
  PhoneOnlySnoozeStore? snoozeStore,
}) {
  return showOmiSheet<void>(
    context: context,
    title: context.l10n.phoneOnlySheetTitle,
    builder: (sheetContext) => _PhoneOnlySheetBody(
      keys: keys,
      trigger: trigger,
      sendBefore: sendBefore,
      snoozeStore: snoozeStore ?? PhoneOnlySnoozeStore.instance,
    ),
  );
}

class _PhoneOnlySheetBody extends StatefulWidget {
  const _PhoneOnlySheetBody({required this.keys, required this.trigger, this.sendBefore, required this.snoozeStore});

  final Set<String> keys;
  final PhoneOnlyTrigger trigger;
  final DateTime? sendBefore;
  final PhoneOnlySnoozeStore snoozeStore;

  @override
  State<_PhoneOnlySheetBody> createState() => _PhoneOnlySheetBodyState();
}

class _PhoneOnlySheetBodyState extends State<_PhoneOnlySheetBody> {
  bool _sending = false;

  /// What a running save covers: one recording's id, or [_allSaving] for Save All. One at a time.
  String? _saving;
  static const _allSaving = '*';

  /// One at a time, as the Activity log's Transcribe All does: out of allowance or a busy server
  /// stops the rest, which would only fail the same way.
  Future<void> _transcribeAll(LocalRecordingsProvider provider, List<LocalRecording> recordings) async {
    if (_sending) return;
    setState(() => _sending = true);
    final outcomes = <LocalUploadOutcome>[];
    for (final r in recordings) {
      final outcome = await provider.upload(r);
      outcomes.add(outcome);
      // Out of allowance, a busy server or the edge throttle would refuse the rest the same way.
      if (outcome == LocalUploadOutcome.fairUseLimited ||
          outcome == LocalUploadOutcome.backendBusy ||
          outcome == LocalUploadOutcome.planRefused ||
          outcome == LocalUploadOutcome.busy) {
        break;
      }
    }
    if (!mounted) return;
    setState(() => _sending = false);
    final l = context.l10n;
    if (outcomes.contains(LocalUploadOutcome.fairUseLimited)) {
      OmiFeedback.error(context, l.fairUseBudgetExhausted);
    } else if (outcomes.contains(LocalUploadOutcome.planRefused)) {
      OmiFeedback.error(context, l.phoneKeptAudioUnsupported);
    } else if (outcomes.contains(LocalUploadOutcome.backendBusy) || outcomes.contains(LocalUploadOutcome.busy)) {
      AppReviewService().recordBadExperience(AppReviewBadExperience.captureFailure);
      OmiFeedback.error(context, l.msgUploadFileFailed);
    } else if (outcomes.contains(LocalUploadOutcome.failed)) {
      AppReviewService().recordBadExperience(AppReviewBadExperience.captureFailure);
      OmiFeedback.error(context, l.anErrorOccurredTryAgain);
    } else {
      Navigator.of(context).maybePop();
    }
  }

  /// Saves [recordings]' audio (WAV files in one share sheet). The WAVs are built off the UI
  /// isolate; the button shows progress meanwhile. Saving never changes the recordings.
  Future<void> _save(LocalRecordingsProvider provider, List<LocalRecording> recordings, {required bool all}) async {
    if (_saving != null) return;
    setState(() => _saving = all ? _allSaving : recordings.single.id);
    await savePhoneAudio(context, provider, recordings, source: all ? 'all' : 'row');
    if (mounted) setState(() => _saving = null);
  }

  Future<void> _delete(LocalRecordingsProvider provider, LocalRecording r) async {
    final l10n = context.l10n;
    // The file on this phone may be the only copy of the audio: deleting cannot be undone.
    final confirmed = await showOmiConfirm(
      context,
      title: l10n.deleteRecording,
      message: l10n.thisCannotBeUndone,
      confirmLabel: l10n.delete,
      destructive: true,
    );
    if (confirmed) await provider.delete(r);
  }

  void _remind(DateTime until) {
    PlatformManager.instance.analytics.phoneOnlyAlertDismissed(trigger: widget.trigger.name, via: 'remind');
    unawaited(widget.snoozeStore.snooze(widget.keys, until: until));
    Navigator.of(context).maybePop();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final provider = context.watch<LocalRecordingsProvider?>();
    final now = clock.now();
    final recordings = [
      for (final r in provider?.recordings ?? const <LocalRecording>[])
        if (!r.isBusy && !r.onDeviceOnly) r,
      // omi-perf-allow: sort-in-build -- recordings kept on the phone, tens at most, sheet-only
    ]..sort((a, b) => a.timerStart.compareTo(b.timerStart));
    final onDevice = OnDeviceTranscriptionController.instance.isActive;
    final sendable = [
      for (final r in recordings)
        if (sendableFromPhone(r, onDeviceActive: onDevice, now: now)) r,
    ];
    final savable = [
      for (final r in recordings)
        if (provider?.canPlay(r) ?? false) r,
    ];
    final dates = OmiDateFormat.of(context);
    // Remind Me in 3 Days only when it can keep that promise before the oldest recording's limit.
    final remindUntil = phoneOnlySnoozeUntil(now: now, sendBefore: widget.sendBefore);
    final canRemind = remindUntil != null && !remindUntil.isBefore(now.add(phoneOnlySnoozeLength));
    return SingleChildScrollView(
      child: Padding(
        padding: const EdgeInsets.only(bottom: OmiSpacing.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(l10n.phoneOnlySheetBody, style: OmiType.body.copyWith(color: OmiColors.textSecondary)),
            const SizedBox(height: OmiSpacing.md),
            if (recordings.isNotEmpty)
              Material(
                color: OmiColors.surface2,
                borderRadius: OmiRadius.mdAll,
                clipBehavior: Clip.antiAlias,
                child: Column(
                  children: [
                    for (var i = 0; i < recordings.length; i++) ...[
                      if (i > 0) Divider(height: 1, thickness: 1, indent: 62, color: OmiColors.surface3),
                      _SheetRecordingRow(
                        key: ValueKey('phone_only_row_${recordings[i].id}'),
                        recording: recordings[i],
                        playing: provider?.isPlaying(recordings[i]) ?? false,
                        when: '${dates.weekdayDate(recordings[i].startedAt)} · ${dates.time(recordings[i].startedAt)}',
                        daysLeft: phoneOnlyDaysLeft(recordings[i], now),
                        tooOld: phoneOnlyTooOld(recordings[i], now),
                        onPlay: provider == null ? null : () => provider.togglePlayback(recordings[i]),
                        saving: _saving == recordings[i].id,
                        onSave: provider == null || _saving != null || !savable.contains(recordings[i])
                            ? null
                            : () => _save(provider, [recordings[i]], all: false),
                        onDelete: provider == null ? null : () => _delete(provider, recordings[i]),
                      ),
                    ],
                  ],
                ),
              ),
            const SizedBox(height: OmiSpacing.md),
            OmiButton(
              key: const ValueKey('phone_only_transcribe_all'),
              label: sendable.length == 2 ? l10n.phoneOnlyTranscribeBoth : l10n.phoneOnlyTranscribeAll,
              pill: true,
              expand: true,
              isLoading: _sending,
              onPressed:
                  sendable.isEmpty || _sending || provider == null ? null : () => _transcribeAll(provider, sendable),
            ),
            if (savable.length >= 2) ...[
              const SizedBox(height: OmiSpacing.xs),
              OmiButton.secondary(
                key: const ValueKey('phone_only_save_all'),
                label: l10n.phoneOnlySaveAll,
                pill: true,
                expand: true,
                isLoading: _saving == _allSaving,
                onPressed: _saving != null || provider == null ? null : () => _save(provider, savable, all: true),
              ),
            ],
            if (canRemind) ...[
              const SizedBox(height: OmiSpacing.xs),
              OmiButton.tertiary(
                key: const ValueKey('phone_only_remind'),
                label: l10n.phoneOnlyRemindLater,
                pill: true,
                expand: true,
                onPressed: () => _remind(remindUntil),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _SheetRecordingRow extends StatelessWidget {
  const _SheetRecordingRow({
    super.key,
    required this.recording,
    required this.playing,
    required this.when,
    required this.daysLeft,
    required this.tooOld,
    required this.onPlay,
    required this.saving,
    required this.onSave,
    required this.onDelete,
  });

  final LocalRecording recording;
  final bool playing;
  final String when;
  final int daysLeft;

  /// Past the server's age limit: it says so and offers Delete beside Save.
  final bool tooOld;
  final VoidCallback? onPlay;

  /// Its WAV is being built for the share sheet.
  final bool saving;

  /// Null while another save runs or when it has no audio on this phone.
  final VoidCallback? onSave;
  final VoidCallback? onDelete;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final urgent = daysLeft <= phoneOnlyMaxAgeDays - phoneOnlyWarnAgeDays;
    return Padding(
      padding: const EdgeInsetsDirectional.fromSTEB(OmiSpacing.xs, OmiSpacing.xs, OmiSpacing.xxs, OmiSpacing.xs),
      child: Row(
        children: [
          OmiIconButton.filled(
            icon: Icon(playing ? Icons.pause_rounded : Icons.play_arrow_rounded, size: 18),
            label: playing ? l10n.pause : l10n.play,
            onPressed: onPlay,
          ),
          const SizedBox(width: OmiSpacing.xs),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(when, style: OmiType.body.copyWith(fontWeight: FontWeight.w600)),
                const SizedBox(height: 2),
                Text(
                  tooOld ? l10n.phoneOnlyTooOld : l10n.phoneOnlyDaysLeft(daysLeft),
                  style: OmiType.footnote.copyWith(
                    color: !tooOld && urgent ? OmiColors.warning : OmiColors.textSecondary,
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(width: OmiSpacing.xs),
          Text(
            OmiDuration.compact(recording.seconds, l10n),
            style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
          ),
          saving
              ? const SizedBox.square(
                  key: ValueKey('phone_only_saving'),
                  dimension: kOmiMinTapTarget,
                  child: Center(child: OmiSpinner(size: OmiSpinnerSize.small)),
                )
              : OmiIconButton(
                  key: ValueKey('phone_only_save_${recording.id}'),
                  icon: const Icon(Icons.file_download_outlined, size: 20),
                  label: l10n.phoneOnlySaveAudio,
                  color: OmiColors.textSecondary,
                  onPressed: onSave,
                ),
          if (tooOld)
            OmiIconButton(
              key: ValueKey('phone_only_delete_${recording.id}'),
              icon: const Icon(Icons.delete_outline_rounded, size: 20),
              label: l10n.deleteRecording,
              isDestructive: true,
              onPressed: onDelete,
            ),
        ],
      ),
    );
  }
}
