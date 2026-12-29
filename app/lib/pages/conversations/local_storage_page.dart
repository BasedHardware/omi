import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/error_message.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// An upgraded install that has not chosen keeps its legacy behaviour: Auto-Remove after N days,
/// or, with Auto-Remove off, synced audio kept until the user deletes it.
String? _legacyKeepLabel(AppLocalizations l10n) {
  final prefs = SharedPreferencesUtil();
  if (prefs.unlimitedLocalStorageEnabled || prefs.localAudioRetention == SharedPreferencesUtil.localAudioRecent) {
    return null;
  }
  return prefs.autoRemoveSyncedCopies
      ? l10n.localAudioKeepDays(prefs.autoRemoveSyncedCopiesDays)
      : l10n.localAudioKeepUntilDeleted;
}

/// The "Keep audio on phone" row's value: what this install actually keeps. Never "Off": every
/// install keeps audio that has not uploaded, and most keep more.
String keepAudioOnPhoneValue(AppLocalizations l10n) {
  final prefs = SharedPreferencesUtil();
  if (prefs.unlimitedLocalStorageEnabled) return l10n.localAudioKeepAlways;
  return _legacyKeepLabel(l10n) ?? l10n.localAudioKeepRecent;
}

/// Settings page: how long recordings stay on this phone (ruling David 2026-11-29). Last 7 days
/// keeps recent conversations playable from the phone, up to 2 GB; Always keeps everything. Audio
/// that has not uploaded yet is always kept, whichever is chosen.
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
    final confirmed = always
        ? await showOmiConfirm(
            context,
            title: l10n.privacyNotice,
            message: l10n.recordingsMayCaptureOthers,
            confirmLabel: l10n.enable,
          )
        // Last 7 days removes older audio from this phone at once: say so first.
        : await showOmiConfirm(
            context,
            title: l10n.localAudioKeepRecentConfirmTitle,
            message: l10n.localAudioKeepRecentConfirmMessage,
            confirmLabel: l10n.localAudioKeepRecentConfirmAction,
            destructive: true,
          );
    if (!confirmed || !mounted) return;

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
      OmiFeedback.confirm(context, always ? l10n.localStorageEnabled : l10n.localStorageDisabled);
    } catch (e) {
      if (!mounted) return;
      setState(() => _isSaving = false);
      OmiFeedback.error(context, l10n.failedToUpdateSettings(readableError(e)));
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final prefs = SharedPreferencesUtil();
    final always = prefs.unlimitedLocalStorageEnabled;
    final recent = !always && prefs.localAudioRetention == SharedPreferencesUtil.localAudioRecent;
    final legacy = _legacyKeepLabel(l10n);
    Widget? check(bool selected) => selected ? Icon(Icons.check, color: OmiColors.accent) : null;

    return Scaffold(
      appBar: OmiPageBar(leading: const OmiBackButton(), title: Text(l10n.storeAudioOnPhone)),
      body: ListView(
        padding: const EdgeInsets.all(OmiSpacing.md),
        children: [
          OmiSettingsGroup(
            footer: l10n.storeAudioDescription,
            children: [
              // An upgraded install's current behaviour, read-only, until it picks one of the two.
              if (legacy != null)
                OmiSettingsRow(
                  key: const Key('keep_audio_current'),
                  leading: const FaIcon(FontAwesomeIcons.boxArchive),
                  title: legacy,
                  subtitle: l10n.localAudioKeepCurrentSubtitle,
                  trailing: check(true),
                  showChevron: false,
                ),
              OmiSettingsRow(
                key: const Key('keep_audio_recent'),
                leading: const FaIcon(FontAwesomeIcons.clockRotateLeft),
                title: l10n.localAudioKeepRecent,
                subtitle: l10n.localAudioKeepRecentSubtitle,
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
