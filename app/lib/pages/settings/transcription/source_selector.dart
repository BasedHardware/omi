// Draws the committed transcription source and its available alternatives.
// Reviewing past phone recordings is a separate action after the switch.
part of '../transcription_settings_page.dart';

extension _TranscriptionSourceSection on _TranscriptionSettingsPageState {
  /// "Omi cloud" and "This phone", then a cloud provider and Omi Parakeet under Advanced.
  Widget _buildSourceSelector() {
    final mode = _sourceBeforeSave ?? _currentMode;
    final l10n = context.l10n;
    final usage = context.watch<UsageProvider>();
    // A free plan at its cap has no cloud minutes to go back to: the resolver would return it to
    // the phone at the next recording, so Omi cloud is not offered until the reset.
    final cloudSpent = mode == TranscriptionMode.onDevice &&
        !_isPaidPlan &&
        SttModeResolver.wantsOnDevice(usage.subscription?.transcriptionAllowance);
    Widget row(TranscriptionMode m, String title, {String? subtitle, Key? key}) => OmiSettingsRow(
          key: key,
          title: title,
          subtitle: subtitle,
          trailing: _pendingMode == m
              ? const OmiSpinner(size: OmiSpinnerSize.small)
              : m == mode
                  ? Icon(Icons.check, color: OmiColors.textPrimary, size: 22)
                  : null,
          showChevron: false,
          onTap: _sourceBeforeSave != null || m == mode || (m == TranscriptionMode.omi && cloudSpent)
              ? null
              : () => unawaited(_selectMode(m)),
        );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const SizedBox(height: OmiSpacing.sm),
        if (switchBackMinutes(usage.subscription,
                pinnedOnPhone:
                    mode == TranscriptionMode.onDevice && PhoneTranscriptionChoice.isPinned(SharedPreferencesUtil()))
            case final minutes?) ...[
          TranscriptionSwitchBackGroup(minutes: minutes, onSwitchBack: () => _selectMode(TranscriptionMode.omi)),
          const SizedBox(height: OmiSpacing.lg),
        ],
        OmiSettingsGroup(
          header: l10n.transcribeWith,
          children: [
            row(TranscriptionMode.omi, l10n.omiCloud,
                subtitle: cloudUsageLine(context, usage.subscription, showSubscriptionUI: usage.showSubscriptionUI),
                key: const Key('transcription_source_omi')),
            row(TranscriptionMode.onDevice, l10n.thisPhone,
                subtitle: mode == TranscriptionMode.onDevice && _phoneReady ? l10n.onDeviceReady : null,
                key: const Key('transcription_source_phone')),
          ],
        ),
        // Switching providers affects future capture only. Keep the separate
        // history decision discoverable beside the selection after it commits.
        if (mode == TranscriptionMode.omi && _sourceBeforeSave == null)
          Selector<SyncProvider?, (bool, int, bool)>(
            selector: (_, sync) => (
              sync?.hasPhoneOnlyPending ?? false,
              sync?.phoneOnlyPendingSeconds ?? 0,
              sync?.canReviewPhoneRecordings ?? false
            ),
            builder: (context, state, _) =>
                state.$1 ? PhoneRecordings(context.read<SyncProvider>()) : const SizedBox.shrink(),
          ),
        if (mode == TranscriptionMode.onDevice) ...[
          const SizedBox(height: OmiSpacing.lg),
          _buildCodecWarning(),
          _buildConfigSection(),
        ],
        const SizedBox(height: OmiSpacing.lg),
        OmiSettingsGroup(
          header: l10n.advanced,
          children: [
            row(TranscriptionMode.omiParakeet, _modeLabel(TranscriptionMode.omiParakeet),
                key: const Key('transcription_source_parakeet')),
            row(TranscriptionMode.cloudProvider, _modeLabel(TranscriptionMode.cloudProvider),
                key: const Key('transcription_source_cloud_provider')),
          ],
        ),
      ],
    );
  }
}
