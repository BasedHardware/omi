import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/experiments/orphan_audio_reclaim.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/error_message.dart';
import 'package:omi/utils/l10n_extensions.dart';

// An upgraded phone counts from confirmation, without a low-space shortcut.
// It has not selected the new recent-audio policy even when both say seven days.
bool get _upgradeRule => AnalyticsManager().resolvedCachedBoolean(ExistingSyncedAudioRetention.killSwitchFlag) == false;
bool get _useThirtyDays => AnalyticsManager().isBooleanFeatureEnabledCached(LocalAudioRetention.killSwitchFlag);

bool get usesLegacyAudioRemoval {
  final prefs = SharedPreferencesUtil();
  return !prefs.unlimitedLocalStorageEnabled &&
      prefs.localAudioRetention != SharedPreferencesUtil.localAudioRecent &&
      !_upgradeRule;
}

String? _currentUpgradeLabel(AppLocalizations l10n) {
  final prefs = SharedPreferencesUtil();
  if (prefs.unlimitedLocalStorageEnabled || prefs.localAudioRetention == SharedPreferencesUtil.localAudioRecent) {
    return null;
  }
  if (_upgradeRule) return l10n.localAudioKeepDays(LocalAudioRetention.defaultDays);
  return prefs.autoRemoveSyncedCopies
      ? l10n.localAudioKeepDays(prefs.autoRemoveSyncedCopiesDays)
      : l10n.localAudioKeepUntilDeleted;
}

String keepAudioOnPhoneValue(AppLocalizations l10n) {
  if (SharedPreferencesUtil().unlimitedLocalStorageEnabled) return l10n.localAudioKeepAlways;
  return _currentUpgradeLabel(l10n) ?? (_useThirtyDays ? l10n.localAudioKeepDays(30) : l10n.localAudioKeepRecent);
}

class LocalStoragePage extends StatefulWidget {
  const LocalStoragePage({super.key});

  @override
  State<LocalStoragePage> createState() => _LocalStoragePageState();
}

class _LocalStoragePageState extends State<LocalStoragePage> {
  bool _isSaving = false;

  Future<void> _choose({required bool always}) async {
    final l10n = context.l10n;
    final prefs = SharedPreferencesUtil();
    if (always == prefs.unlimitedLocalStorageEnabled &&
        (always || prefs.localAudioRetention == SharedPreferencesUtil.localAudioRecent)) {
      return;
    }
    final thirty = _useThirtyDays;
    final confirmed = always
        ? await showOmiConfirm(
            context,
            title: l10n.privacyNotice,
            message: l10n.recordingsMayCaptureOthers,
            confirmLabel: l10n.enable,
          )
        // Switching may immediately remove eligible copies.
        : await showOmiConfirm(
            context,
            title: thirty ? l10n.localAudioKeepDays(30) : l10n.localAudioKeepRecentConfirmTitle,
            message: thirty ? l10n.autoRemoveSyncedCopiesDays(30) : l10n.localAudioKeepRecentConfirmMessage,
            confirmLabel: thirty ? l10n.confirm : l10n.localAudioKeepRecentConfirmAction,
            destructive: true,
          );
    if (!confirmed || !mounted || (!always && thirty != _useThirtyDays)) return;

    setState(() => _isSaving = true);
    try {
      prefs.unlimitedLocalStorageEnabled = always;
      // Choosing Last 7 days opts an upgraded install into the new policy.
      if (!always) prefs.localAudioRetention = SharedPreferencesUtil.localAudioRecent;
      final sync = context.read<SyncProvider>();
      sync.refreshWals();
      if (!always) await sync.applySyncedCopyRetention();
      if (!mounted) return;
      setState(() => _isSaving = false);
      OmiFeedback.confirm(
          context,
          always
              ? l10n.localStorageEnabled
              : thirty
                  ? l10n.localAudioKeepDays(30)
                  : l10n.localStorageDisabled);
    } catch (e) {
      if (!mounted) return;
      setState(() => _isSaving = false);
      OmiFeedback.error(context, l10n.failedToUpdateSettings(readableError(e)));
    }
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: AnalyticsManager().featureFlagRefreshes,
        builder: (context, _) => _settings(context),
      );

  Widget _settings(BuildContext context) {
    final l10n = context.l10n;
    final prefs = SharedPreferencesUtil();
    final always = prefs.unlimitedLocalStorageEnabled;
    final current = _currentUpgradeLabel(l10n);
    final thirty = _useThirtyDays;
    final recent = prefs.localAudioRecentPolicy;
    Widget? check(bool selected) => selected ? Icon(Icons.check, color: OmiColors.accent) : null;

    return Scaffold(
      appBar: AppBar(leading: const OmiBackButton(), title: Text(l10n.storeAudioOnPhone)),
      body: ListView(
        padding: const EdgeInsets.all(OmiSpacing.md),
        children: [
          OmiSettingsGroup(
            footer: thirty ? null : l10n.storeAudioDescription,
            children: [
              // An upgraded install's current behaviour, read-only, until it picks one of the two.
              if (current != null)
                OmiSettingsRow(
                  key: const Key('keep_audio_current'),
                  leading: const FaIcon(FontAwesomeIcons.boxArchive),
                  title: current,
                  subtitle: l10n.localAudioKeepCurrentSubtitle,
                  trailing: check(true),
                  showChevron: false,
                ),
              OmiSettingsRow(
                key: const Key('keep_audio_recent'),
                leading: const FaIcon(FontAwesomeIcons.clockRotateLeft),
                title: thirty ? l10n.localAudioKeepDays(30) : l10n.localAudioKeepRecent,
                subtitle: thirty ? l10n.autoRemoveSyncedCopiesDays(30) : l10n.localAudioKeepRecentSubtitle,
                trailing: check(recent),
                showChevron: false,
                onTap: _isSaving ? null : () => _choose(always: false),
              ),
              OmiSettingsRow(
                key: const Key('keep_audio_always'),
                leading: const FaIcon(FontAwesomeIcons.mobile),
                title: l10n.localAudioKeepAlways,
                subtitle: l10n.localAudioKeepAlwaysSubtitle,
                trailing: check(always),
                showChevron: false,
                onTap: _isSaving ? null : () => _choose(always: true),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
