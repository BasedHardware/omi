// Copyright (c) 2023 Larry Aasen. All rights reserved.

import 'dart:async';

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:shared_preferences/shared_preferences.dart';
import 'package:upgrader/upgrader.dart';
import 'package:version/version.dart';

import 'package:omi/env/env.dart';
import 'package:omi/gen/assets.gen.dart';
import 'package:omi/services/app_update/app_update_notice.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// How loudly to point at an update that is not required (a required one always gets the sheet).
enum UpdateNudge {
  /// Nothing to install, or a TestFlight build, which updates through TestFlight.
  none,

  /// The dot on the Settings gear and the Update Omi row in Settings.
  quiet,

  /// The quiet surfaces plus a one-off toast with Update: the reader has been behind for a while.
  toast,
}

class MyUpgrader extends Upgrader {
  MyUpgrader({
    super.debugLogging,
    super.debugDisplayOnce,
    super.storeController,
    super.upgraderOS,
    bool Function()? isTestFlight,
  }) : _isTestFlight = isTestFlight ?? (() => Env.isTestFlight);

  final bool Function() _isTestFlight;

  /// How long the reader can be behind before the toast: the store ships often, and an update a
  /// day old is still rolling out in phases.
  static Duration get staleAfter => Duration(days: RetentionKnob.updateToastAfterDays.value);

  /// When this install first saw a newer store version; cleared once it is up to date.
  static const behindSinceKey = 'omiUpdateBehindSince';

  /// The sheet is only for a required update (upgrader "blocked"), TestFlight included. Anything
  /// else goes through [nudge]: no update modal at launch.
  @override
  bool shouldDisplayUpgrade() => blocked() && super.shouldDisplayUpgrade();

  /// How to surface the store version, given how long this install has been behind.
  ///
  /// A TestFlight install gets nothing: upgrader compares marketing versions only (it can't see
  /// build numbers), and the store would move a tester off the beta. Otherwise any update is
  /// [UpdateNudge.quiet]; it becomes [UpdateNudge.toast] after [staleAfter] or two versions
  /// behind, at most once per upgrader's durationUntilAlertAgain (the toast stamps it).
  Future<UpdateNudge> nudge({DateTime? now}) async {
    final prefs = await SharedPreferences.getInstance();
    if (!isUpdateAvailable()) {
      await prefs.remove(behindSinceKey);
      return UpdateNudge.none;
    }
    if (_isTestFlight()) return UpdateNudge.none;
    if (blocked()) return UpdateNudge.quiet;
    now ??= DateTime.now();
    var since = DateTime.tryParse(prefs.getString(behindSinceKey) ?? '');
    if (since == null) {
      since = now;
      await prefs.setString(behindSinceKey, now.toIso8601String());
    }
    final stale = now.difference(since) >= staleAfter || _versionsBehind() >= 2;
    return stale && !isTooSoon() ? UpdateNudge.toast : UpdateNudge.quiet;
  }

  /// Store patch releases ahead of the installed version; a newer major or minor counts as many.
  int _versionsBehind() {
    final store = versionInfo?.appStoreVersion;
    final installed = Version.parse(state.packageInfo!.version);
    if (store == null) return 0;
    if (store.major != installed.major || store.minor != installed.minor) return 99;
    return store.patch - installed.patch;
  }
}

class MyUpgradeAlert extends UpgradeAlert {
  MyUpgradeAlert({super.key, super.upgrader, super.child, super.dialogStyle});

  /// Override the [createState] method to provide a custom class
  /// with overridden methods.
  @override
  UpgradeAlertState createState() => MyUpgradeAlertState();
}

class MyUpgradeAlertState extends UpgradeAlertState {
  static const _toastId = 'update-toast';
  static const _sheetId = 'upgrade-alert';

  UpgraderVersionInfo? _nudged;

  /// One stable instance, so [dispose] can withdraw exactly the offer this alert made.
  late final VoidCallback _openStoreAction = _storeOpener(widget.upgrader);

  @override
  void dispose() {
    // Queued prompts and the Settings row close over this alert; a later Home makes its own.
    PromptQueue.instance.remove(_toastId);
    PromptQueue.instance.remove(_sheetId);
    AppUpdateNotice.instance.withdraw(_openStoreAction);
    super.dispose();
  }

  /// Runs on every Home build once a store check has landed; [nudge] runs once per store check.
  @override
  void checkVersion({required BuildContext context}) {
    super.checkVersion(context: context);
    final upgrader = widget.upgrader;
    final versionInfo = upgrader.versionInfo;
    if (upgrader is! MyUpgrader || versionInfo == null || identical(versionInfo, _nudged)) return;
    _nudged = versionInfo;
    unawaited(_nudge(upgrader));
  }

  Future<void> _nudge(MyUpgrader upgrader) async {
    final nudge = await upgrader.nudge();
    final version = upgrader.currentAppStoreVersion;
    if (!mounted) return;
    if (nudge == UpdateNudge.none || version == null) {
      AppUpdateNotice.instance.clear();
      return;
    }
    AppUpdateNotice.instance.offer(version, openStore: _openStoreAction);
    if (nudge != UpdateNudge.toast) return;
    // Queued like the other startup prompts, so it never lands over a recording or a sheet.
    PromptQueue.instance.enqueue(
      _toastId,
      PromptPriority.low,
      show: (promptContext) async {
        await upgrader.saveLastAlerted();
        if (!promptContext.mounted) return;
        await OmiFeedback.offer(
          promptContext,
          promptContext.l10n.updateReadyToast(version),
          icon: Icons.system_update_rounded,
          actionLabel: promptContext.l10n.update,
          onAction: _openStoreAction,
        );
      },
    );
  }

  /// Opens the store through [upgrader] itself, never through `widget`, so a toast still on
  /// screen after this alert is disposed (signing out) still works when tapped.
  static VoidCallback _storeOpener(Upgrader upgrader) => () {
        // App-version update prompt, not the subscription paywall.
        PlatformManager.instance.analytics.upgradeModalClicked();
        upgrader.sendUserToAppStore();
      };

  @override
  void showTheDialog({
    Key? key,
    required BuildContext context,
    required String? title,
    required String message,
    required String? releaseNotes,
    required bool barrierDismissible,
    required UpgraderMessages messages,
  }) {
    // Only a required update reaches here ([MyUpgrader.shouldDisplayUpgrade]); it goes first in
    // the queue of startup prompts, but still never over a recording or a call.
    PromptQueue.instance.enqueue(
      _sheetId,
      widget.upgrader.blocked() ? PromptPriority.critical : PromptPriority.normal,
      show: (promptContext) {
        // Stamp the alert time the way upgrader's own dialog does.
        widget.upgrader.saveLastAlerted();
        return showUpdatePrompt(
          promptContext,
          key: key,
          required: widget.upgrader.blocked(),
          releaseNotes: releaseNotes,
          // The sheet closes itself, so neither answer asks the upgrader to pop anything.
          onLater: () {
            onUserLater(promptContext, false);
            // App-version update prompt, not the subscription paywall.
            PlatformManager.instance.analytics.upgradeModalDismissed();
          },
          onUpdate: () {
            onUserUpdated(promptContext, false);
            // App-version update prompt, not the subscription paywall.
            PlatformManager.instance.analytics.upgradeModalClicked();
          },
        );
      },
    );
  }
}

/// Shows the update prompt as an Omi sheet and reports the answer: [onUpdate] for Update, [onLater]
/// for Not Now, a swipe down or a tap outside.
///
/// A [required] update has no Not Now and no drag handle, and nothing dismisses it (swipe, scrim,
/// back); Update reports and leaves the sheet up until the new version takes over.
Future<void> showUpdatePrompt(
  BuildContext context, {
  Key? key,
  required bool required,
  String? releaseNotes,
  required VoidCallback onUpdate,
  required VoidCallback onLater,
}) async {
  final updated = await showOmiSurfaceSheet<bool>(
    context: context,
    isDismissible: !required,
    enableDrag: !required,
    showDragHandle: !required,
    builder: (sheetContext) => PopScope(
      canPop: !required,
      child: OmiSheetScaffold(
        showCloseButton: false,
        padding: EdgeInsets.fromLTRB(OmiSpacing.xl, required ? OmiSpacing.xl : 0, OmiSpacing.xl, OmiSpacing.xs),
        child: UpdatePrompt(
          key: key,
          required: required,
          releaseNotes: releaseNotes,
          onUpdate: required ? onUpdate : () => Navigator.of(sheetContext).pop(true),
          onLater: () => Navigator.of(sheetContext).pop(false),
        ),
      ),
    ),
  );
  if (required) return;
  updated == true ? onUpdate() : onLater();
}

/// The update sheet's content, in Omi's own words rather than the `upgrader` package's ("…is now
/// available-you have…"), in every locale: the app icon, the title and message, a short What's New
/// from the store's release notes when there are any, then Update and Not Now. A version that is
/// no longer supported gets "Update required" and no Not Now.
class UpdatePrompt extends StatelessWidget {
  const UpdatePrompt({
    super.key,
    required this.required,
    required this.onUpdate,
    required this.onLater,
    this.releaseNotes,
  });

  /// This version is blocked: updating is the only way on.
  final bool required;
  final String? releaseNotes;
  final VoidCallback onUpdate;
  final VoidCallback onLater;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final notes = UpdateWhatsNew.fromReleaseNotes(releaseNotes);
    return SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Center(child: _OmiAppIcon()),
          const SizedBox(height: OmiSpacing.md),
          Semantics(
            header: true,
            child: Text(
              required ? l10n.updateRequiredTitle : l10n.updateAvailableTitle,
              style: OmiType.title3,
              textAlign: TextAlign.center,
            ),
          ),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            required ? l10n.updateRequiredMessage : l10n.updateAvailableMessage,
            // textTertiary, not textSecondary: it stays at 4.5:1 or better in light mode too.
            style: OmiType.subhead.copyWith(color: OmiColors.textTertiary, height: 1.4),
            textAlign: TextAlign.center,
          ),
          if (notes != null) ...[const SizedBox(height: OmiSpacing.lg), UpdateWhatsNew(notes: notes)],
          const SizedBox(height: OmiSpacing.xl),
          OmiButton(key: const ValueKey('update_now'), label: l10n.update, onPressed: onUpdate, expand: true),
          if (!required) ...[
            const SizedBox(height: OmiSpacing.xxs),
            OmiButton.tertiary(
              key: const ValueKey('update_not_now'),
              label: l10n.notNow,
              onPressed: onLater,
              expand: true,
            ),
          ],
        ],
      ),
    );
  }
}

/// Omi's app icon: the eight dots in black on a white tile, and in dark mode the way iOS draws a
/// dark icon, white dots on a dark tile, so it doesn't glare out of the sheet.
class _OmiAppIcon extends StatelessWidget {
  const _OmiAppIcon();

  static const double _size = 64;

  @override
  Widget build(BuildContext context) {
    final light = OmiColors.active == OmiPalette.light;
    return ExcludeSemantics(
      child: Container(
        width: _size,
        height: _size,
        padding: const EdgeInsets.all(OmiSpacing.xs),
        decoration: BoxDecoration(
          color: light ? Colors.white : OmiColors.surface2,
          borderRadius: OmiRadius.lgAll,
          border: Border.all(color: OmiColors.textPrimary.withValues(alpha: light ? 0.1 : 0.08), width: 0.5),
        ),
        child: Assets.images.splashIcon.image(color: OmiColors.textPrimary, colorBlendMode: BlendMode.srcIn),
      ),
    );
  }
}

/// "What's New" in the update sheet: the first two lines of the store's release notes, one bullet
/// each, in a quiet box.
class UpdateWhatsNew extends StatelessWidget {
  const UpdateWhatsNew({super.key, required this.notes});

  /// One note per line.
  final String notes;

  /// The first two non-empty lines of [releaseNotes], list markers dropped; null when there is
  /// nothing to show.
  static String? fromReleaseNotes(String? releaseNotes) {
    final lines = (releaseNotes ?? '')
        .split('\n')
        .map((line) => line.trim().replaceFirst(RegExp(r'^[•\-*–]\s*'), '').trim())
        .where((line) => line.isNotEmpty)
        .take(2)
        .toList();
    return lines.isEmpty ? null : lines.join('\n');
  }

  @override
  Widget build(BuildContext context) {
    return Container(
      key: const ValueKey('update_whats_new'),
      padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.sm),
      // A step away from the sheet: the grouped grey in light mode, a raised grey in dark mode
      // (surface0 there is black, a hole in the sheet).
      decoration: BoxDecoration(
        color: OmiColors.active == OmiPalette.light ? OmiColors.surface0 : OmiColors.surface2,
        borderRadius: OmiRadius.mdAll,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            context.l10n.whatsNew,
            style: OmiType.footnote.copyWith(fontWeight: FontWeight.w600, color: OmiColors.textTertiary),
          ),
          for (final line in notes.split('\n'))
            Padding(
              padding: const EdgeInsets.only(top: OmiSpacing.xxs),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  ExcludeSemantics(child: Text('•', style: OmiType.subhead)),
                  const SizedBox(width: OmiSpacing.xs),
                  Expanded(child: Text(line, style: OmiType.subhead)),
                ],
              ),
            ),
        ],
      ),
    );
  }
}
