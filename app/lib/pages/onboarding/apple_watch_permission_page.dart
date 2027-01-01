import 'dart:async';

import 'package:flutter/material.dart';

import 'package:permission_handler/permission_handler.dart';

import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Asks for the microphone before an Apple Watch is connected. Pops with true once it is allowed and the
/// Watch can be reached; Back leaves without.
class AppleWatchPermissionPage extends StatefulWidget {
  const AppleWatchPermissionPage({super.key});

  @override
  State<AppleWatchPermissionPage> createState() => _AppleWatchPermissionPageState();
}

class _AppleWatchPermissionPageState extends State<AppleWatchPermissionPage> {
  bool _permissionRequested = false;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      appBar: OmiPageBar(
        isStep: true,
        leading: const OmiBackButton(),
        title: Text(context.l10n.appleWatchSetup),
      ),
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(OmiSpacing.xxl),
          child: Column(
            children: [
              const SizedBox(height: OmiSpacing.xxl),
              // Apple Watch image
              ExcludeSemantics(
                child: ClipRRect(
                  borderRadius: OmiRadius.xlAll,
                  child: Image.asset('assets/images/apple_watch.png', width: 160, height: 160, fit: BoxFit.cover),
                ),
              ),
              const SizedBox(height: 48),
              Semantics(
                header: true,
                child: Text(
                  _permissionRequested ? context.l10n.permissionRequestedExclaim : context.l10n.microphonePermission,
                  style: OmiType.title1.copyWith(height: 1.2),
                  textAlign: TextAlign.center,
                ),
              ),
              const SizedBox(height: OmiSpacing.xl),
              Text(
                _permissionRequested ? context.l10n.permissionGrantedNow : context.l10n.needMicrophonePermission,
                style: OmiType.body.copyWith(color: OmiColors.textSecondary, height: 1.6),
                textAlign: TextAlign.center,
              ),
              const SizedBox(height: 48),
              if (!_permissionRequested)
                OmiButton(
                  label: context.l10n.grantPermissionButton,
                  expand: true,
                  onPressed: _requestPermission,
                )
              else ...[
                OmiButton(label: context.l10n.continueButton, expand: true, onPressed: _continue),
                const SizedBox(height: OmiSpacing.md),
                OmiButton.tertiary(label: context.l10n.needHelp, onPressed: _showHelpDialog),
              ],
            ],
          ),
        ),
      ),
    );
  }

  /// The button shows its own spinner while this runs.
  Future<void> _requestPermission() async {
    try {
      // iOS asks only once; after a no, the switch is in Settings.
      if (await Permission.microphone.isPermanentlyDenied) {
        await openAppSettings();
      } else {
        await WatchRecorderHostAPI().requestMainAppMicrophonePermission();
      }
      if (mounted) setState(() => _permissionRequested = true);
    } catch (e) {
      debugPrint('Apple Watch microphone permission request failed: $e');
      if (mounted) OmiFeedback.error(context, context.l10n.errorRequestingPermission);
    }
  }

  Future<void> _continue() async {
    try {
      final watch = WatchRecorderHostAPI();
      final allowed = await watch.checkMainAppMicrophonePermission();
      final reachable = allowed && await watch.isWatchReachable();
      final denied = !allowed && await Permission.microphone.isPermanentlyDenied;
      if (!mounted) return;
      if (reachable) {
        Navigator.of(context).pop(true);
      } else {
        OmiFeedback.info(
          context,
          allowed ? context.l10n.appleWatchNotReachable : context.l10n.permissionNotGrantedYet,
          actionLabel: denied ? context.l10n.openSettings : null,
          onAction: denied ? () => unawaited(openAppSettings()) : null,
        );
      }
    } catch (e) {
      debugPrint('Apple Watch connection check failed: $e');
      if (mounted) OmiFeedback.error(context, context.l10n.errorStartingRecording);
    }
  }

  void _showHelpDialog() {
    showOmiAlert(
      context,
      title: context.l10n.needHelp,
      message: context.l10n.troubleshootingSteps,
      okLabel: context.l10n.gotIt,
    );
  }
}
