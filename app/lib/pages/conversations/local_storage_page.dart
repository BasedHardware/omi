import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/error_message.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The "Keep audio on phone" row's value: Always, Last 7 days (the new-install policy), or Off for
/// an upgraded install that kept its legacy Auto-Remove behaviour and has not chosen yet.
String keepAudioOnPhoneValue(AppLocalizations l10n) {
  final prefs = SharedPreferencesUtil();
  if (prefs.unlimitedLocalStorageEnabled) return l10n.localAudioKeepAlways;
  if (prefs.localAudioRetention == SharedPreferencesUtil.localAudioRecent) return l10n.localAudioKeepRecent;
  return l10n.off;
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
    if (always) {
      final confirmed = await showOmiConfirm(
        context,
        title: l10n.privacyNotice,
        message: l10n.recordingsMayCaptureOthers,
        confirmLabel: l10n.enable,
      );
      if (!confirmed || !mounted) return;
    }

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
    Widget? check(bool selected) => selected ? Icon(Icons.check, color: OmiColors.accent) : null;

    return Scaffold(
      appBar: AppBar(leading: const OmiBackButton(), title: Text(l10n.storeAudioOnPhone)),
      body: ListView(
        padding: const EdgeInsets.all(OmiSpacing.md),
        children: [
          OmiSettingsGroup(
            footer: l10n.storeAudioDescription,
            children: [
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
