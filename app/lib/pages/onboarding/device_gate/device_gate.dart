import 'package:flutter/material.dart';

/// What connect-first onboarding ([DeviceGateFlow]) puts on a connect screen it shares with today's
/// onboarding or with Home. The page around it (back, progress, Help) comes from the step's
/// `OmiFreshChrome`.
@immutable
class DeviceGate {
  const DeviceGate({required this.exitLabel, required this.onExit});

  /// The way off the screen without an Omi: "Don't have your Omi yet?", which opens the waiting room,
  /// or "Not Now" for a reader who may go on without one.
  final String exitLabel;
  final VoidCallback onExit;
}
