import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/pages/voice_profile/teach_voice_view.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

// The voice profile page Home's "Teach Omi your voice" card and Settings > Voice Profile open. It
// hosts the same TeachVoiceView as first run; nothing here may grow a second voice flow.

/// Where the voice profile page was opened from, for analytics.
enum VoiceProfileEntry { home, settings }

/// "Teach Omi your voice" outside first run: the same [TeachVoiceView] as onboarding, on a pushed
/// page. The talk becomes a real conversation on Home and replaces the reader's voice profile;
/// Continue and Skip return to where the reader came from.
class VoiceProfilePage extends StatefulWidget {
  const VoiceProfilePage({super.key, required this.entry, this.capture, this.deviceConnected});

  final VoiceProfileEntry entry;

  /// Tests and the visual audit pass a fake; otherwise the app's capture pipeline.
  final ActivationCapture? capture;

  /// Tests and the visual audit say whether an Omi is connected; otherwise [DeviceProvider] does.
  final bool? deviceConnected;

  @override
  State<VoiceProfilePage> createState() => _VoiceProfilePageState();
}

class _VoiceProfilePageState extends State<VoiceProfilePage> {
  late final bool _deviceConnected = widget.deviceConnected ?? _readDeviceConnected();

  bool _readDeviceConnected() {
    final devices = context.read<DeviceProvider>();
    return devices.isConnected && devices.connectedDevice != null;
  }

  void _done({required bool made}) {
    if (!mounted) return;
    // The notes are written in the background; say where they will land, since Settings is not Home.
    if (made) OmiFeedback.info(context, context.l10n.voiceProfileNotesOnTheWay);
    if (Navigator.of(context).canPop()) omiPop(context, made);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      // The microphone is on here, so nothing in the rail may leave it running behind another page.
      appBar: const OmiPageBar(isStep: true, leading: OmiBackButton()),
      body: TeachVoiceView(
        deviceConnected: _deviceConnected,
        onDone: _done,
        capture: widget.capture,
        standalone: true,
        events: TeachVoiceEvents.voiceProfile(entry: widget.entry.name),
        frame: (context, content, footer) => SafeArea(
          top: false,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.xxl, OmiSpacing.md, OmiSpacing.xxl, OmiSpacing.xs),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Expanded(
                  child: SingleChildScrollView(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: content),
                  ),
                ),
                ...footer,
              ],
            ),
          ),
        ),
      ),
    );
  }
}
