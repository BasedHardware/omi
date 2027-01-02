import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/pages/episodes/live_episode_clock.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/sync/audio_pipeline_status.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The device page's numbers: battery, how much Omi heard today, and audio still on the device —
/// or, while audio is moving from the pendant to this phone, how much is still catching up. Upload
/// trouble reads as its own plain status, never as catching up (ruling David 2026-11-29). A dash
/// marks a value that has yet to be confirmed.
class DeviceStatsRow extends StatelessWidget {
  const DeviceStatsRow({
    super.key,
    required this.batteryLevel,
    required this.isCharging,
    required this.heardTodaySeconds,
    required this.onDeviceSeconds,
    this.pipeline = AudioPipelineStatus.calm,
    this.onOpenCatchUp,
    this.uploadsPausedTitle,
    this.showUnknownBattery = false,
    this.batteryStuck = false,
    this.awaitingFirstBatteryReading = false,
    this.onOpenFirstChargeBatteryInfo,
  });

  /// Battery percent, or -1 while the reading is unavailable.
  final int batteryLevel;
  final bool showUnknownBattery;

  /// The pendant's near-empty reading looks stuck; the tile suggests a restart.
  final bool batteryStuck;

  /// True while a newly paired Omi pendant awaits its first reliable reading.
  final bool awaitingFirstBatteryReading;

  /// Opens the first-charge battery explanation sheet when the tile is tapped.
  final VoidCallback? onOpenFirstChargeBatteryInfo;
  final bool isCharging;
  final int heardTodaySeconds;
  final int onDeviceSeconds;

  /// What the audio pipeline is doing ([AudioPipelineStatus]). The third tile reads "Catching up"
  /// only while audio moves from the pendant; "Not uploading" or "Waiting for internet" while phone
  /// audio cannot upload; "Automatic upload off" while it waits for the user's Sync; otherwise On
  /// Device, naming phone audio that is uploading normally.
  final AudioPipelineStatus pipeline;

  /// Opens On the Way. Set only when there is something there to see.
  final VoidCallback? onOpenCatchUp;

  /// The server cooldown's title, as Offline Sync shows it, while uploads are paused. Phone
  /// audio then reads as paused, not uploading; transfers, failures and offline keep their tiles.
  final String? uploadsPausedTitle;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    // The light secondary label blends into the page at only 3.3:1.
    final pauseColor =
        uploadsPausedTitle != null && Theme.of(context).brightness == Brightness.light ? OmiColors.textTertiary : null;
    final firstChargeHint = batteryLevel < 0 && awaitingFirstBatteryReading;
    final batteryTile = (batteryLevel >= 0 || showUnknownBattery)
        ? firstChargeHint
            ? _StatTile(
                key: const Key('device_stat_battery'),
                label: isCharging ? l10n.batteryChargingFirstReading : l10n.batteryAfterFirstCharge,
                value: '',
                onTap: onOpenFirstChargeBatteryInfo,
              )
            : _StatTile(
                key: const Key('device_stat_battery'),
                label: l10n.battery,
                value: batteryLevel >= 0 ? '$batteryLevel%' : '—',
                semanticValue: batteryLevel < 0 ? l10n.unknown : null,
                caption: isCharging
                    ? l10n.charging
                    : batteryStuck
                        ? l10n.batteryRestartToRefresh
                        : null,
              )
        : null;
    final tiles = <Widget>[
      if (batteryTile != null && !firstChargeHint) batteryTile,
      _StatTile(
        key: const Key('device_stat_heard_today'),
        label: l10n.deviceHeardToday,
        value: OmiDuration.compact(_minutes(heardTodaySeconds), l10n),
      ),
      switch (pipeline.state) {
        AudioPipelineState.catchingUp => _StatTile(
            key: const Key('device_stat_catching_up'),
            label: l10n.deviceCatchingUp,
            value: pipeline.deviceSeconds > 0 ? OmiDuration.compact(_minutes(pipeline.deviceSeconds), l10n) : '—',
            caption: l10n.deviceCatchUpFromOmi,
            onTap: onOpenCatchUp,
          ),
        AudioPipelineState.notUploading => _StatTile(
            key: const Key('device_stat_not_uploading'),
            label: l10n.deviceNotUploading,
            value: OmiDuration.compact(_minutes(pipeline.phoneSeconds), l10n),
            caption: l10n.deviceSafeOnPhone,
            // The pendant transfer still runs; the failure never hides it, nor it the failure.
            secondCaption: pipeline.transferring ? l10n.deviceAlsoCatchingUp : null,
            onTap: onOpenCatchUp,
          ),
        AudioPipelineState.waitingForInternet => _StatTile(
            key: const Key('device_stat_waiting_internet'),
            label: l10n.syncCardWaitingInternet,
            value: OmiDuration.compact(_minutes(pipeline.phoneSeconds), l10n),
            caption: l10n.deviceSafeOnPhone,
            onTap: onOpenCatchUp,
          ),
        // The app will not start these uploads: the tile says so, as On the Way (which it opens) does.
        AudioPipelineState.autoUploadOff => _StatTile(
            key: const Key('device_stat_auto_upload_off'),
            label: l10n.syncStatusAutoUploadOff,
            value: OmiDuration.compact(_minutes(pipeline.phoneSeconds), l10n),
            onTap: onOpenCatchUp,
          ),
        // Nothing on the pendant: the phone's normal uploads are the figure, not "On Device 0s".
        AudioPipelineState.uploading when onDeviceSeconds <= 0 => _StatTile(
            key: const Key('device_stat_uploading'),
            // Paused, the amount is recordings, not a countdown; the pause reads after it.
            label: uploadsPausedTitle != null ? l10n.recordings : l10n.onTheWayDayUploading,
            value: OmiDuration.compact(_minutes(pipeline.phoneSeconds), l10n),
            semanticValue: uploadsPausedTitle != null ? OmiDuration.long(_minutes(pipeline.phoneSeconds), l10n) : null,
            caption: uploadsPausedTitle,
            captionColor: pauseColor,
            onTap: onOpenCatchUp,
          ),
        AudioPipelineState.uploading || AudioPipelineState.onDevice || AudioPipelineState.calm => _StatTile(
            key: const Key('device_stat_on_device'),
            label: l10n.onDevice,
            value: OmiDuration.compact(_minutes(onDeviceSeconds), l10n),
            caption: onDeviceSeconds > 0 ? l10n.deviceToSync : null,
            secondCaption: pipeline.state != AudioPipelineState.uploading
                ? null
                : uploadsPausedTitle != null
                    ? '${l10n.recordings} ${OmiDuration.compact(_minutes(pipeline.phoneSeconds), l10n)} · $uploadsPausedTitle'
                    : l10n.deviceUploadingQueue(OmiDuration.compact(_minutes(pipeline.phoneSeconds), l10n)),
            secondCaptionColor: pipeline.state == AudioPipelineState.uploading ? pauseColor : null,
            secondCaptionSemantics: pipeline.state == AudioPipelineState.uploading && uploadsPausedTitle != null
                ? '${l10n.recordings}, ${OmiDuration.long(_minutes(pipeline.phoneSeconds), l10n)}, $uploadsPausedTitle'
                : null,
            onTap: onOpenCatchUp,
          ),
      },
    ];
    // One plain line, battery · on device: no boxes, so the numbers read as text.
    // When the first-charge battery hint is active it takes its own full line above
    // the remaining stats so no separator dot is stranded after the chevron.
    final statWrap = Wrap(
      spacing: OmiSpacing.xs,
      runSpacing: OmiSpacing.xxs,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        for (var i = 0; i < tiles.length; i++) ...[
          if (i > 0) Text('·', style: OmiType.subhead.copyWith(color: OmiColors.textTertiary)),
          tiles[i],
        ],
      ],
    );
    if (!firstChargeHint || batteryTile == null) return statWrap;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        batteryTile,
        statWrap,
      ],
    );
  }

  static int _minutes(int seconds) => seconds < 60 ? seconds : (seconds ~/ 60) * 60;
}

class _StatTile extends StatelessWidget {
  const _StatTile({
    super.key,
    required this.label,
    required this.value,
    this.semanticValue,
    this.caption,
    this.secondCaption,
    this.secondCaptionSemantics,
    this.captionColor,
    this.secondCaptionColor,
    this.onTap,
  });

  final String label;
  final String value;
  final String? semanticValue;
  final String? caption;

  /// A second caption after the first, in the same style.
  final String? secondCaption;

  /// What a screen reader says for [secondCaption] when it holds a compact amount.
  final String? secondCaptionSemantics;
  final Color? captionColor;
  final Color? secondCaptionColor;

  /// A tappable tile ends its caption with a chevron; the whole line is the target.
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final captionStyle = OmiType.subhead.copyWith(color: captionColor ?? OmiColors.textSecondary);
    // Wraps rather than overflows when a caption is long or the text size is large.
    final content = Wrap(
      crossAxisAlignment: WrapCrossAlignment.center,
      spacing: OmiSpacing.xxs,
      children: [
        Text(label, style: captionStyle),
        if (value.isNotEmpty) Text(value, style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600)),
        if (caption != null) Text(caption!, style: captionStyle),
        if (secondCaption != null) Text(secondCaption!, style: captionStyle.copyWith(color: secondCaptionColor)),
        if (onTap != null)
          Icon(
            Icons.chevron_right,
            size: MediaQuery.textScalerOf(context).scale(captionStyle.fontSize!),
            color: OmiColors.textTertiary,
          ),
      ],
    );
    return Semantics(
      label: [
        label,
        if ((semanticValue ?? value).isNotEmpty) semanticValue ?? value,
        if (caption != null) caption!,
        if (secondCaption != null) secondCaptionSemantics ?? secondCaption!
      ].join(', '),
      button: onTap != null,
      excludeSemantics: true,
      onTap: onTap,
      child: onTap == null
          ? content
          : InkWell(
              onTap: onTap,
              child: ConstrainedBox(
                constraints: const BoxConstraints(minWidth: 44, minHeight: 44),
                child: Align(widthFactor: 1, heightFactor: 1, child: content),
              ),
            ),
    );
  }
}

/// Right now: the live episode this device is feeding. Offline audio catching up is the stat
/// row's Catching up tile, not a row here.
class DeviceRightNowGroup extends StatelessWidget {
  const DeviceRightNowGroup({
    super.key,
    this.liveTitle,
    this.liveLength,
    this.liveLengthNow,
    this.liveSubtitle,
    this.liveProblem = false,
    this.onFixProblem,
    this.onOpenLive,
  });

  final String? liveTitle;
  final String? liveLength;

  /// The running length read fresh each second; only the live row re-renders, not the page.
  final String Function(DateTime now)? liveLengthNow;

  /// A fixed subtitle instead of a running length: "Connecting…" while the pendant's
  /// audio is still being verified, or the failure sentence when [liveProblem] is set.
  final String? liveSubtitle;

  /// The live row is a failure the reader can act on ([onFixProblem]); no length, no clock.
  final bool liveProblem;
  final VoidCallback? onFixProblem;

  final VoidCallback? onOpenLive;

  bool get hasContent => liveTitle != null;

  Widget _liveRow(String subtitle) => OmiSettingsRow(
        key: const Key('device_right_now_live'),
        leading: const OmiLiveDot(size: 8),
        title: liveTitle!,
        subtitle: subtitle,
        onTap: onOpenLive,
      );

  /// The pendant owes audio: the row names the failure and its tap is the fix.
  Widget _problemRow() => OmiSettingsRow(
        key: const Key('device_right_now_no_audio'),
        leading: Icon(Icons.warning_amber_rounded, color: OmiColors.warning),
        title: liveTitle!,
        subtitle: liveSubtitle,
        onTap: onFixProblem,
      );

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return OmiSettingsGroup(
      header: l10n.deviceRightNow,
      children: [
        if (liveTitle != null)
          liveProblem
              ? _problemRow()
              : liveSubtitle != null
                  ? _liveRow(liveSubtitle!)
                  : liveLengthNow == null
                      ? _liveRow(l10n.deviceLiveEpisode(liveLength ?? ''))
                      : LiveEpisodeClock(
                          clock: DateTime.now,
                          builder: (context, now) => _liveRow(l10n.deviceLiveEpisode(liveLengthNow!(now))),
                        ),
      ],
    );
  }
}

/// Controls: pause and resume recording on this device.
class DeviceControlsGroup extends StatelessWidget {
  const DeviceControlsGroup({super.key, required this.paused, required this.onToggle});

  final bool paused;
  final VoidCallback? onToggle;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return OmiSettingsGroup(
      header: l10n.deviceControls,
      children: [
        OmiSettingsRow(
          key: const Key('device_pause_recording'),
          leading: FaIcon(paused ? FontAwesomeIcons.play : FontAwesomeIcons.pause),
          title: paused ? l10n.resumeRecording : l10n.pauseRecording,
          showChevron: false,
          onTap: onToggle,
        ),
      ],
    );
  }
}
