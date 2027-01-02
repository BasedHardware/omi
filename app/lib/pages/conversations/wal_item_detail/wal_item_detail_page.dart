import 'dart:async';

import 'package:flutter/material.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:omi/pages/conversations/recording_display_date.dart';
import 'package:omi/utils/error_message.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:provider/provider.dart';
import 'package:omi/models/playback_state.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/services/wals/raw_audio_export.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/widgets/waveform_section.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/pages/conversations/sync_custody_view_model.dart';
import 'package:omi/pages/conversations/wal_delete_confirmation.dart';
import 'package:omi/pages/conversations/wal_server_delete_copy.dart';
import 'package:omi/pages/conversations/widgets/phone_recordings_picker.dart';

class WalItemDetailPage extends StatefulWidget {
  final Wal wal;

  const WalItemDetailPage({super.key, required this.wal});

  @override
  State<WalItemDetailPage> createState() => _WalItemDetailPageState();
}

class _WalItemDetailPageState extends State<WalItemDetailPage> {
  List<double>? _waveformData;
  bool _isProcessingWaveform = false;
  bool _waveformLoadFailed = false;
  SyncProvider? _syncProvider;

  /// Returns true if WAL is still on device storage (SD card or flash page) and needs transfer
  bool get _needsTransfer => widget.wal.storage == WalStorage.sdcard || widget.wal.storage == WalStorage.flashPage;

  @override
  void initState() {
    super.initState();
    if (!_needsTransfer) {
      _generateWaveform();
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // Save reference to SyncProvider to use safely in dispose()
    _syncProvider = context.read<SyncProvider>();
  }

  @override
  void dispose() {
    // Stop audio playback when exiting the detail page
    if (_syncProvider != null && _syncProvider!.isWalPlaying(widget.wal)) {
      _syncProvider!.toggleWalPlayback(widget.wal);
    }
    super.dispose();
  }

  Future<void> _generateWaveform() async {
    if (!mounted || _isProcessingWaveform) return;

    setState(() {
      _isProcessingWaveform = true;
      _waveformLoadFailed = false;
    });

    try {
      final waveformData = await context.read<SyncProvider>().getWaveformForWal(widget.wal);
      if (!mounted) return;
      _waveformData = waveformData;
      _waveformLoadFailed = waveformData == null;
    } catch (e) {
      // A WAL can disappear from discovery or fail decoding while this page is open.
      // A visualization failure must not strand loading or disable playback/export.
      Logger.debug('WalItemDetailPage: waveform generation failed (${e.runtimeType})');
      if (!mounted) return;
      _waveformData = null;
      _waveformLoadFailed = true;
    } finally {
      if (mounted) setState(() => _isProcessingWaveform = false);
    }
  }

  PlaybackState _getPlaybackState(SyncProvider syncProvider) {
    final isPlaying = syncProvider.isWalPlaying(widget.wal);
    return PlaybackState(
      isPlaying: isPlaying,
      isProcessing: syncProvider.isProcessingAudio && isPlaying,
      canPlayOrShare: syncProvider.canPlayOrShareWal(widget.wal),
      isSynced: widget.wal.status == WalStatus.synced,
      hasError: syncProvider.failedWal?.id == widget.wal.id,
      currentPosition: syncProvider.currentPosition,
      totalDuration: syncProvider.totalDuration,
      playbackProgress: syncProvider.playbackProgress,
    );
  }

  void _showConfirm(String message) {
    if (mounted) OmiFeedback.confirm(context, message);
  }

  void _showError(String message) {
    if (mounted) OmiFeedback.error(context, message);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: OmiPageBar(
        leading: const OmiBackButton(),
        title: Text(context.l10n.recordingDetails),
        actions: [
          OmiIconButton(
            icon: const Icon(Icons.more_horiz),
            label: context.l10n.moreOptions,
            onPressed: () => _showOptionsMenu(context),
          ),
          const SizedBox(width: OmiSpacing.xxs),
        ],
      ),
      backgroundColor: OmiColors.surface0,
      body: _needsTransfer ? _buildDeviceTransferUI() : _buildPlaybackUI(),
    );
  }

  String _formatTransferEta(int seconds) => OmiDuration.compact(seconds, context.l10n);

  List<Widget> _recordingTimeHeader() {
    final start = recordingDisplayDate(widget.wal.timerStart);
    final dates = OmiDateFormat.of(context);
    return [
      Text(start == null ? context.l10n.onTheWayNoDate : dates.date(start), style: OmiType.title1),
      if (start != null) ...[
        const SizedBox(height: 4),
        Text(
          dates.time(start),
          style: Theme.of(context).textTheme.bodyMedium!.copyWith(
                color: OmiColors.textSecondary,
                fontSize: 16,
                fontWeight: FontWeight.w400,
              ),
        ),
      ],
    ];
  }

  String _getStorageLocationLabel(WalStorage storage, BuildContext context) {
    switch (storage) {
      case WalStorage.sdcard:
        return context.l10n.storageLocationSdCard;
      case WalStorage.flashPage:
        return context.l10n.storageLocationLimitlessPendant;
      case WalStorage.disk:
        return context.l10n.storageLocationPhone;
      case WalStorage.mem:
        return context.l10n.storageLocationPhoneMemory;
    }
  }

  Widget _buildDeviceTransferUI() {
    final isFlashPage = widget.wal.storage == WalStorage.flashPage;
    final storageLabel =
        isFlashPage ? context.l10n.storageLocationLimitlessPendant : context.l10n.storageLocationSdCard;
    final storageIcon = isFlashPage ? Icons.memory : Icons.sd_card;
    final storageColor = isFlashPage ? Colors.teal : OmiColors.textSecondary;

    return Consumer<SyncProvider>(
      builder: (context, syncProvider, child) {
        final currentWal = syncProvider.getWalById(widget.wal.id) ?? widget.wal;
        final isTransferring = currentWal.isSyncing;
        final double? transferProgress = currentWal.deviceDownloadFraction?.clamp(0.0, 1.0);
        final transferSpeedKBps = currentWal.syncSpeedKBps;
        final transferEtaSeconds = currentWal.syncEtaSeconds;

        if (currentWal.storage != WalStorage.sdcard && currentWal.storage != WalStorage.flashPage) {
          // WAL has been transferred, pop back to refresh
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (mounted) {
              omiPop(context);
            }
          });
          return const OmiLoadingState();
        }

        return Column(
          children: [
            // Title section
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 16),
              child: Column(
                children: [
                  ..._recordingTimeHeader(),
                  const SizedBox(height: 8),
                  // Storage notice
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                    decoration: BoxDecoration(
                      color: storageColor.withValues(alpha: 0.15),
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(storageIcon, color: storageColor, size: 14),
                        const SizedBox(width: 6),
                        Text(
                          context.l10n.storedOnDevice(storageLabel),
                          style: TextStyle(color: storageColor, fontSize: 12, fontWeight: FontWeight.w500),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),

            // Center content - Transfer UI
            Expanded(
              child: Center(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.symmetric(horizontal: 40),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      // SD Card icon
                      Container(
                        width: 120,
                        height: 120,
                        decoration: BoxDecoration(color: OmiColors.surface1, shape: BoxShape.circle),
                        child: Center(
                          child: Icon(
                            isTransferring ? Icons.downloading : Icons.sd_card,
                            size: 56,
                            color: OmiColors.textPrimary,
                          ),
                        ),
                      ),
                      const SizedBox(height: 32),

                      // Status text
                      Text(
                        isTransferring ? context.l10n.transferring : context.l10n.transferRequired,
                        style: Theme.of(
                          context,
                        ).textTheme.titleLarge!.copyWith(fontSize: 22, fontWeight: FontWeight.w600),
                      ),
                      const SizedBox(height: 12),
                      Text(
                        isTransferring
                            ? context.l10n.downloadingAudioFromSdCard
                            : context.l10n.transferRequiredDescription,
                        style: Theme.of(
                          context,
                        ).textTheme.bodyMedium!.copyWith(color: OmiColors.textSecondary, fontSize: 14),
                        textAlign: TextAlign.center,
                      ),

                      // Progress indicator
                      if (isTransferring) ...[
                        const SizedBox(height: 32),
                        ClipRRect(
                          borderRadius: BorderRadius.circular(4),
                          child: LinearProgressIndicator(
                            value: transferProgress,
                            backgroundColor: OmiColors.surface3,
                            color: OmiColors.accent,
                            minHeight: 6,
                          ),
                        ),
                        const SizedBox(height: 12),
                        Wrap(
                          alignment: WrapAlignment.center,
                          spacing: 16,
                          runSpacing: 4,
                          children: [
                            Text(
                              transferProgress != null ? '${(transferProgress * 100).toInt()}%' : context.l10n.unknown,
                              style:
                                  TextStyle(color: OmiColors.textSecondary, fontSize: 14, fontWeight: FontWeight.w500),
                            ),
                            if (transferSpeedKBps != null && transferSpeedKBps > 0)
                              Text(
                                '${transferSpeedKBps.toStringAsFixed(1)} KB/s',
                                style: TextStyle(color: OmiColors.textSecondary, fontSize: 14),
                              ),
                          ],
                        ),
                        if (transferEtaSeconds != null && transferEtaSeconds > 0) ...[
                          const SizedBox(height: 8),
                          Text(
                            context.l10n.etaLabel(_formatTransferEta(transferEtaSeconds)),
                            style: TextStyle(color: OmiColors.textSecondary, fontSize: 13),
                          ),
                        ],
                      ],
                    ],
                  ),
                ),
              ),
            ),

            // Transfer button
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 40, vertical: 42),
              child: isTransferring
                  ? OmiButton.secondary(
                      label: context.l10n.cancelTransfer,
                      icon: Icons.close,
                      expand: true,
                      onPressed: _handleCancelTransfer,
                    )
                  : OmiButton(
                      label: context.l10n.transferToPhone,
                      icon: Icons.download,
                      expand: true,
                      onPressed: _handleTransferToPhone,
                    ),
            ),
          ],
        );
      },
    );
  }

  Widget _buildPlaybackUI() {
    return Consumer<SyncProvider>(
      builder: (context, syncProvider, child) {
        final playbackState = _getPlaybackState(syncProvider);
        final isPlaying = playbackState.isPlaying;

        return Column(
          children: [
            // Title section
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 16),
              child: Column(
                children: [
                  ..._recordingTimeHeader(),
                  const SizedBox(height: 8),
                  // Privacy notice
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                    decoration: BoxDecoration(
                      color: OmiColors.surface2,
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(Icons.security, color: OmiColors.textSecondary, size: 14),
                        const SizedBox(width: 6),
                        Text(
                          context.l10n.privateAndSecureOnDevice,
                          style: TextStyle(color: OmiColors.textSecondary, fontSize: 12, fontWeight: FontWeight.w500),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),

            // Waveform section - dominant space
            Expanded(
              flex: 6,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 24),
                child: _waveformLoadFailed
                    ? Center(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(context.l10n.errorLoadingAudio, style: OmiType.body),
                            const SizedBox(height: OmiSpacing.sm),
                            OmiButton.secondary(
                              key: const Key('wal-waveform-retry'),
                              label: context.l10n.tryAgain,
                              onPressed: _generateWaveform,
                            ),
                          ],
                        ),
                      )
                    : WaveformSection(
                        seconds: widget.wal.seconds,
                        waveformData: _waveformData,
                        isProcessingWaveform: _isProcessingWaveform,
                        playbackState: playbackState,
                        isPlaying: isPlaying,
                      ),
              ),
            ),

            // Timer display
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 24),
              child: Consumer<SyncProvider>(
                builder: (context, syncProvider, child) {
                  final currentPos = isPlaying ? playbackState.currentPosition : Duration.zero;
                  return Text(
                    _formatDuration(currentPos),
                    style: Theme.of(
                      context,
                    ).textTheme.titleLarge!.copyWith(fontSize: 48, fontWeight: FontWeight.w300, letterSpacing: 2),
                  );
                },
              ),
            ),

            // Controls section
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 40, vertical: 16),
              child: Row(
                mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                children: [
                  _buildControlButton(
                    icon: FontAwesomeIcons.backward,
                    onPressed: playbackState.canPlayOrShare && isPlaying
                        ? () => _handleSkipBackward(context.read<SyncProvider>())
                        : null,
                    size: 60,
                  ),
                  _buildControlButton(
                    icon: playbackState.isProcessing
                        ? FontAwesomeIcons.hourglass
                        : (isPlaying ? FontAwesomeIcons.pause : FontAwesomeIcons.play),
                    size: 80,
                    backgroundColor: Theme.of(context).colorScheme.secondary,
                    iconColor: Colors.white,
                    onPressed: playbackState.canPlayOrShare && !playbackState.isProcessing
                        ? () => _handlePlayPause(context.read<SyncProvider>())
                        : null,
                  ),
                  _buildControlButton(
                    icon: FontAwesomeIcons.forward,
                    onPressed: playbackState.canPlayOrShare && isPlaying
                        ? () => _handleSkipForward(context.read<SyncProvider>())
                        : null,
                    size: 60,
                  ),
                ],
              ),
            ),

            // Listen first, then send just this recording (on-device audio never transcribed).
            if (syncProvider.phoneReviewCandidate(widget.wal.id) case final candidate?)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 40),
                child: OmiButton.secondary(
                  key: const Key('wal_send_to_cloud'),
                  label: context.l10n.syncSendToCloud,
                  icon: Icons.cloud_upload_outlined,
                  expand: true,
                  onPressed: () =>
                      unawaited(sendPhoneRecordingsToCloud(context, syncProvider, [candidate], recordings: 1)),
                ),
              ),

            _buildCustody(syncProvider),
            const SizedBox(height: 32),
          ],
        );
      },
    );
  }

  /// Why this recording is not done, and what the user can do. The original file is always
  /// offered: it does not need to decode.
  Widget _buildCustody(SyncProvider sync) {
    final l = context.l10n;
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final problem = custodyProblem(shownCustodyOf(sync, widget.wal), l, nowSeconds: now);
    final retry = canRetryRecording(sync, widget.wal);
    final raw = canExportRawAudio(widget.wal);
    if (problem == null && !retry && !raw) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.fromLTRB(24, 16, 24, 0),
      child: Column(children: [
        if (problem != null) ...[
          Text(problem.status, style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600)),
          const SizedBox(height: 4),
          Text(problem.detail,
              textAlign: TextAlign.center, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
          const SizedBox(height: 12),
        ],
        Wrap(alignment: WrapAlignment.center, spacing: 8, runSpacing: 8, children: [
          if (retry)
            OmiButton.secondary(
              key: const Key('wal_retry'),
              label: l.retry,
              icon: Icons.refresh,
              onPressed: () => retryRecording(sync, widget.wal),
            ),
          if (raw)
            RawExportAction(
                files: [widget.wal],
                button: OmiButton.secondary(
                  key: const Key('wal_export_raw'),
                  label: l.exportRawFile,
                  icon: Icons.ios_share_rounded,
                  onPressed: () => exportRawWithFeedback(context, [widget.wal]),
                )),
        ]),
      ]),
    );
  }

  /// The playback position ("3:38", "1:02:05"); never drops the hours (tokens audit #20).
  String _formatDuration(Duration duration) => OmiDuration.offset(duration.inSeconds);

  Widget _buildControlButton({
    required FaIconData icon,
    VoidCallback? onPressed,
    double size = 48,
    Color? backgroundColor,
    Color? iconColor,
  }) {
    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(
        color: backgroundColor ?? Theme.of(context).colorScheme.surface,
        shape: BoxShape.circle,
      ),
      child: IconButton(
        onPressed: onPressed,
        icon: FaIcon(icon, color: iconColor ?? Colors.white, size: size * 0.4),
      ),
    );
  }

  Future<void> _handleTransferToPhone() async {
    if (!mounted) return;

    try {
      final syncProvider = context.read<SyncProvider>();
      await syncProvider.transferWalToPhone(widget.wal);

      if (mounted) {
        _showConfirm(context.l10n.transferCompleteMessage);
        omiPop(context);
      }
    } catch (e) {
      if (mounted) {
        _showError(context.l10n.transferFailedMessage(readableError(e)));
      }
    }
  }

  void _handleCancelTransfer() {
    final syncProvider = context.read<SyncProvider>();
    syncProvider.cancelSync();
    if (mounted) OmiFeedback.info(context, context.l10n.transferCancelled);
    // Pop back since the WAL state will change
    omiPop(context);
  }

  Future<void> _handlePlayPause(SyncProvider syncProvider) async {
    await syncProvider.toggleWalPlayback(widget.wal);
  }

  Future<void> _handleSkipBackward(SyncProvider syncProvider) async {
    await syncProvider.skipBackward();
  }

  Future<void> _handleSkipForward(SyncProvider syncProvider) async {
    await syncProvider.skipForward();
  }

  void _showOptionsMenu(BuildContext context) {
    final syncProvider = context.read<SyncProvider>();
    final currentWal = syncProvider.getWalById(widget.wal.id) ?? widget.wal;
    final isTransferring = currentWal.isSyncing;

    showOmiSheet<void>(
      context: context,
      padding: const EdgeInsets.fromLTRB(OmiSpacing.md, 0, OmiSpacing.md, OmiSpacing.md),
      builder: (sheetContext) => OmiSettingsGroup(
        children: [
          OmiSettingsRow(
            leading: const Icon(Icons.info_outline),
            title: context.l10n.recordingInfo,
            showChevron: false,
            onTap: () {
              Navigator.pop(sheetContext);
              _showFileDetailsDialog(context);
            },
          ),
          if (_needsTransfer)
            OmiSettingsRow(
              leading: const Icon(Icons.download),
              title: isTransferring ? context.l10n.transferInProgress : context.l10n.transferToPhone,
              showChevron: false,
              onTap: isTransferring
                  ? null
                  : () {
                      Navigator.pop(sheetContext);
                      _handleTransferToPhone();
                    },
            )
          else
            OmiSettingsRow(
              leading: const Icon(Icons.ios_share_rounded),
              title: context.l10n.shareRecording,
              showChevron: false,
              onTap: () {
                Navigator.pop(sheetContext);
                _handleShare(context.read<SyncProvider>());
              },
            ),
          OmiSettingsRow(
            leading: const Icon(Icons.delete_outline),
            title: context.l10n.deleteRecording,
            isDestructive: !isTransferring,
            showChevron: false,
            onTap: isTransferring
                ? null
                : () {
                    Navigator.pop(sheetContext);
                    _showDeleteDialog(context);
                  },
          ),
        ],
      ),
    );
  }

  void _showDeleteDialog(BuildContext context) async {
    final copy =
        walDeleteConfirmation(context.l10n, [widget.wal], notUploadedMessage: context.l10n.deleteRecordingConfirmation);
    final confirmed = await showOmiConfirm(
      context,
      title: copy.title,
      message: copy.message,
      confirmLabel: context.l10n.delete,
      destructive: true,
    );

    if (confirmed && context.mounted) {
      final result = await context.read<SyncProvider>().deleteWal(widget.wal);
      if (!context.mounted) return;
      showWalServerDeleteNotice(context, result, context.l10n);
      omiPop(context);
    }
  }

  Future<void> _handleShare(SyncProvider syncProvider) async {
    try {
      await syncProvider.shareWalAsWav(widget.wal);
    } catch (e) {
      Logger.error('AudioPlayerUtils: Failed to share WAL audio: $e');
      if (mounted) {
        OmiFeedback.error(context, context.l10n.audioPlaybackFailed);
      }
    }
  }

  void _showFileDetailsDialog(BuildContext context) {
    final recordingDate = recordingDisplayDate(widget.wal.timerStart);
    final estimatedSize = _estimateFileSize();

    showDialog<void>(
      context: context,
      builder: (dialogContext) => OmiAlertDialog(
        content: Material(
          type: MaterialType.transparency,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Center(
                child: Padding(
                  padding: const EdgeInsets.only(bottom: 16.0),
                  child: Image.asset(DeviceUtils.getDeviceImagePath(deviceName: widget.wal.deviceModel), height: 60),
                ),
              ),
              _buildDetailRow(context.l10n.recordingIdLabel, widget.wal.id),
              _buildDetailRow(
                context.l10n.dateTimeLabel,
                recordingDate == null ? context.l10n.onTheWayNoDate : OmiDateFormat.of(context).dateTime(recordingDate),
              ),
              _buildDetailRow(context.l10n.durationLabel, OmiDuration.long(widget.wal.seconds, context.l10n)),
              _buildDetailRow(context.l10n.audioFormatLabel, widget.wal.codec.toFormattedString()),
              _buildDetailRow(context.l10n.storageLocationLabel, _getStorageLocationLabel(widget.wal.storage, context)),
              _buildDetailRow(context.l10n.estimatedSizeLabel, estimatedSize),
              _buildDetailRow(context.l10n.deviceModelLabel, widget.wal.deviceModel ?? context.l10n.unknownDevice),
              if (widget.wal.device.isNotEmpty && widget.wal.device != "phone")
                _buildDetailRow(context.l10n.deviceIdLabel, widget.wal.device),
              _buildDetailRow(
                context.l10n.statusLabel,
                widget.wal.serverHeld
                    ? context.l10n.transcriptionUnavailable
                    : widget.wal.syncDisplayState == WalSyncDisplayState.synced
                        ? context.l10n.statusProcessed
                        : context.l10n.statusUnprocessed,
              ),
            ],
          ),
        ),
        actions: [
          OmiDialogAction(
            label: context.l10n.close,
            isDefault: true,
            onPressed: () => Navigator.of(dialogContext).pop(),
          ),
        ],
      ),
    );
  }

  Widget _buildDetailRow(String label, String value) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6.0),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
          const SizedBox(height: 2),
          Text(value, style: Theme.of(context).textTheme.bodyMedium),
        ],
      ),
    );
  }

  String _estimateFileSize() {
    final totalBytes = widget.wal.codec.estimatedRecordingBytes(
      seconds: widget.wal.seconds,
      sampleRate: widget.wal.sampleRate,
      channels: widget.wal.channel,
    );
    return _formatBytes(totalBytes);
  }

  String _formatBytes(int bytes) {
    if (bytes < 1024) return '$bytes B';
    if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
    if (bytes < 1024 * 1024 * 1024) return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
    return '${(bytes / (1024 * 1024 * 1024)).toStringAsFixed(1)} GB';
  }
}
