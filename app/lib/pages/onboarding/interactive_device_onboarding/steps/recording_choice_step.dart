// Gesture setup starts with the current recording state.
// The highlighted option is a draft until the user confirms the action.
import 'package:flutter/material.dart';

import 'package:omi/gen/assets.gen.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/waveform_painter.dart';

import '../widgets/onboarding_mode_card.dart';

class RecordingChoiceStep extends StatefulWidget {
  const RecordingChoiceStep({super.key, required this.paused, required this.onConfirm});

  final bool paused;
  final Future<bool> Function(bool manual) onConfirm;

  @override
  State<RecordingChoiceStep> createState() => _RecordingChoiceStepState();
}

class _RecordingChoiceStepState extends State<RecordingChoiceStep> {
  static const _bars = <double>[.04, .1, .4, .13, .56, .32, .75, .92, .43, .23, .58, .26, .18, .07];
  static const _wave = [..._bars, ..._bars, ..._bars];

  late bool _manual = widget.paused;
  bool _busy = false;
  bool _failed = false;

  void _select(bool manual) {
    if (_busy || manual == _manual) return;
    OmiHaptics.rigid();
    setState(() {
      _manual = manual;
      _failed = false;
    });
  }

  Future<void> _confirm() async {
    if (_busy) return;
    setState(() => _busy = true);
    final saved = await widget.onConfirm(_manual);
    if (!mounted) return;
    if (saved) {
      OmiHaptics.success();
      return;
    }
    OmiHaptics.error();
    setState(() {
      _busy = false;
      _failed = true;
    });
  }

  @override
  Widget build(BuildContext context) {
    final copy = context.l10n;
    final compact = MediaQuery.sizeOf(context).height < 680;
    final action = widget.paused == _manual
        ? copy.deviceOnboardingContinue
        : _manual
            ? copy.pauseRecording
            : copy.resumeRecording;
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.lg),
      child: Column(children: [
        Expanded(
            child: SingleChildScrollView(
          padding: EdgeInsets.symmetric(vertical: compact ? OmiSpacing.sm : OmiSpacing.lg),
          child: Column(children: [
            ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 238),
                child: Text(copy.deviceRecordingChoiceTitle, style: OmiType.title1, textAlign: TextAlign.center)),
            if (!compact)
              SizedBox(
                height: (MediaQuery.sizeOf(context).height * 0.27).clamp(126.0, 238.0),
                child: Stack(alignment: Alignment.center, children: [
                  if (!_manual)
                    const CustomPaint(
                      size: Size(double.infinity, 48),
                      painter: WaveformPainter(isPlaying: false, waveformData: _wave),
                    ),
                  FractionallySizedBox(
                      heightFactor: 0.72,
                      child: Image.asset(Assets.images.omiWithoutRope.path,
                          cacheWidth: (180 * MediaQuery.devicePixelRatioOf(context)).round(),
                          excludeFromSemantics: true)),
                ]),
              ),
            if (compact) const SizedBox(height: OmiSpacing.md),
            OnboardingModeCard(
                key: const Key('record_automatic'),
                selected: !_manual,
                title: copy.deviceRecordingAutomatic,
                description: copy.deviceRecordingAutomaticHint,
                onTap: () => _select(false)),
            const SizedBox(height: OmiSpacing.sm),
            OnboardingModeCard(
                key: const Key('record_on_demand'),
                selected: _manual,
                title: copy.deviceRecordingOnDemand,
                description: copy.deviceRecordingOnDemandHint,
                onTap: () => _select(true)),
          ]),
        )),
        if (_failed)
          Padding(
              padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
              child: Semantics(
                  liveRegion: true,
                  child: Text(copy.deviceRecordingChoiceFailed,
                      style: OmiType.footnote.copyWith(color: OmiColors.danger), textAlign: TextAlign.center))),
        OmiButton(
            key: const Key('record_confirm'),
            label: action,
            onPressed: _confirm,
            haptic: OmiHaptic.medium,
            isLoading: _busy,
            expand: true,
            pill: true,
            maxLines: 2),
        const SizedBox(height: OmiSpacing.lg),
      ]),
    );
  }
}
