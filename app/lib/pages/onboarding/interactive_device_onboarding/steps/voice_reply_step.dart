import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/widgets/onboarding_mode_card.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/services/voice_playback/omi_voice_playback_service.dart';
import 'package:omi/services/voice_playback/voice_output_route.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/l10n_extensions.dart';

class VoiceReplyStep extends StatefulWidget {
  const VoiceReplyStep({
    super.key,
    required this.onComplete,
    required this.firstRun,
    this.previewText,
    this.outputRouteSource,
    this.playPreview,
    this.stopPreview,
    this.onModeAnalytics,
    this.preferences,
  });

  final VoidCallback onComplete;
  final bool firstRun;
  final String? previewText;
  final VoiceOutputRouteSource? outputRouteSource;
  final Future<void> Function(String text)? playPreview;
  final Future<void> Function()? stopPreview;
  final ValueChanged<int>? onModeAnalytics;
  final SharedPreferencesUtil? preferences;

  @override
  State<VoiceReplyStep> createState() => _VoiceReplyStepState();
}

class _VoiceReplyStepState extends State<VoiceReplyStep> with SingleTickerProviderStateMixin {
  late final SharedPreferencesUtil _preferences;
  late final VoiceOutputRouteSource _outputRouteSource;
  late final AnimationController _waveController;
  StreamSubscription<VoiceOutputRoute>? _routeSubscription;
  VoiceOutputRoute _route = const VoiceOutputRoute.unknown();
  bool _playing = false;

  DeviceOnboardingProvider get _provider => context.read<DeviceOnboardingProvider>();

  @override
  void initState() {
    super.initState();
    _preferences = widget.preferences ?? SharedPreferencesUtil();
    _outputRouteSource = widget.outputRouteSource ?? AudioSessionVoiceOutputRouteSource();
    _waveController = AnimationController(vsync: this, duration: const Duration(milliseconds: 900));

    final initialized = _provider.initializeVoiceResponseMode(
      firstRun: widget.firstRun,
      currentPreference: _preferences.voiceResponseMode,
    );
    if (initialized && widget.firstRun) {
      _preferences.voiceResponseMode = 0;
    }

    _routeSubscription = _outputRouteSource.watch().listen((route) {
      if (mounted) setState(() => _route = route);
    });
  }

  @override
  void dispose() {
    _routeSubscription?.cancel();
    _waveController.dispose();
    unawaited((widget.stopPreview ?? OmiVoicePlaybackService.instance.stopPreview)());
    super.dispose();
  }

  Future<void> _togglePreview() async {
    if (_playing) {
      setState(() => _playing = false);
      _waveController.stop();
      await (widget.stopPreview ?? OmiVoicePlaybackService.instance.stopPreview)();
      return;
    }

    final text = widget.previewText?.trim();
    final previewText = text == null || text.isEmpty ? context.l10n.deviceOnboardingVoiceReplySample : text;
    setState(() => _playing = true);
    if (!(MediaQuery.maybeDisableAnimationsOf(context) ?? false)) {
      _waveController.repeat();
    }
    await OmiHaptics.light();
    try {
      await (widget.playPreview ?? OmiVoicePlaybackService.instance.playPreview)(previewText);
    } finally {
      if (mounted) {
        _waveController.stop();
        setState(() => _playing = false);
      }
    }
  }

  void _selectMode(int mode) {
    if (_provider.selectedVoiceResponseMode == mode) return;
    _provider.selectVoiceResponseMode(mode);
    _preferences.voiceResponseMode = mode;
    (widget.onModeAnalytics ?? AnalyticsManager().voiceResponseModeChanged)(mode);
    unawaited(OmiHaptics.rigid());
  }

  Widget _freshPage(int mode) {
    final l10n = context.l10n;
    Widget option(String key, int value, String icon, String title, String detail) => Padding(
          padding: const EdgeInsets.only(top: OmiSpacing.sm),
          child: OmiFreshOption(
            key: Key('voice_reply_mode_$key'),
            icon: icon,
            title: title,
            detail: detail,
            selected: mode == value,
            onTap: () => _selectMode(value),
          ),
        );
    return OmiFreshPage(
      content: [
        OmiFreshHead(kicker: l10n.assistantVoiceSettingsTitle, title: l10n.deviceOnboardingVoiceReplyTitle),
        const SizedBox(height: 22),
        OmiFreshCard(
          key: const Key('voice_reply_preview_card'),
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
          child: Row(
            children: [
              Semantics(
                button: true,
                label: _playing ? l10n.stop : l10n.play,
                child: DecoratedBox(
                  decoration: const BoxDecoration(shape: BoxShape.circle, gradient: OmiFresh.primaryFill),
                  child: Material(
                    type: MaterialType.transparency,
                    child: InkWell(
                      key: const Key('voice_reply_preview_button'),
                      onTap: _togglePreview,
                      customBorder: const CircleBorder(),
                      child: SizedBox.square(
                        dimension: 52,
                        child: Icon(_playing ? Icons.stop_rounded : Icons.play_arrow_rounded,
                            size: 28, color: Colors.white),
                      ),
                    ),
                  ),
                ),
              ),
              const SizedBox(width: OmiSpacing.md),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      _playing
                          ? l10n.deviceOnboardingVoiceReplyPreviewPlaying
                          : l10n.deviceOnboardingVoiceReplyPreviewIdle,
                      style: OmiFresh.rowTitle,
                    ),
                    const SizedBox(height: 6),
                    AnimatedBuilder(
                      animation: _waveController,
                      builder: (context, _) => OmiFreshWave(
                        key: const Key('voice_reply_waveform'),
                        color: _playing ? OmiFresh.blue : OmiFresh.faint,
                        phase: _playing ? _waveController.value : 0,
                        height: 22,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 6),
        option('off', 0, 'volume-x', l10n.voiceResponseOff, l10n.freshVoiceOffDetail),
        option('headphones', 1, 'headphones', l10n.voiceResponseHeadphonesOnly, l10n.freshVoiceHeadphonesDetail),
        option('always', 2, 'volume-2', l10n.voiceResponseAlways, l10n.freshVoiceAlwaysDetail),
        const SizedBox(height: OmiSpacing.lg),
      ],
      footer: [
        OmiButton(
          key: const Key('voice_reply_continue'),
          label: l10n.deviceOnboardingContinue,
          onPressed: widget.onComplete,
          expand: true,
          maxLines: null,
          haptic: OmiHaptic.medium,
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    return Consumer<DeviceOnboardingProvider>(builder: (context, provider, _) {
      final mode = provider.selectedVoiceResponseMode ?? 0;
      if (OmiFreshScope.of(context)) return _freshPage(mode);
      return Padding(
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.lg),
        child: Column(
          children: [
            const SizedBox(height: OmiSpacing.lg),
            Text(context.l10n.deviceOnboardingVoiceReplyTitle, style: OmiType.title1, textAlign: TextAlign.center),
            const SizedBox(height: OmiSpacing.xs),
            Text(
              context.l10n.deviceOnboardingVoiceReplySubtitle,
              style: OmiType.callout.copyWith(color: OmiColors.textSecondary, height: 1.35),
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: OmiSpacing.lg),
            Expanded(
              child: SingleChildScrollView(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    _PreviewCard(
                      playing: _playing,
                      animation: _waveController,
                      route: _route,
                      onPressed: _togglePreview,
                    ),
                    const SizedBox(height: OmiSpacing.lg),
                    Text(
                      context.l10n.voiceResponseModeTitle.toUpperCase(),
                      style: OmiType.footnote.copyWith(
                        color: OmiColors.textSecondary,
                        fontWeight: FontWeight.w600,
                        letterSpacing: 0.6,
                      ),
                    ),
                    const SizedBox(height: OmiSpacing.xs),
                    OnboardingModeCard(
                      key: const Key('voice_reply_mode_off'),
                      selected: mode == 0,
                      title: context.l10n.voiceResponseOff,
                      description: context.l10n.deviceOnboardingVoiceReplyOffDescription,
                      onTap: () => _selectMode(0),
                    ),
                    const SizedBox(height: OmiSpacing.xs),
                    OnboardingModeCard(
                      key: const Key('voice_reply_mode_headphones'),
                      selected: mode == 1,
                      title: context.l10n.voiceResponseHeadphonesOnly,
                      description: context.l10n.deviceOnboardingVoiceReplyHeadphonesDescription,
                      onTap: () => _selectMode(1),
                    ),
                    const SizedBox(height: OmiSpacing.xs),
                    OnboardingModeCard(
                      key: const Key('voice_reply_mode_always'),
                      selected: mode == 2,
                      title: context.l10n.voiceResponseAlways,
                      description: context.l10n.deviceOnboardingVoiceReplyAlwaysDescription,
                      onTap: () => _selectMode(2),
                    ),
                    const SizedBox(height: OmiSpacing.sm),
                    _OutputStatus(mode: mode, route: _route),
                  ],
                ),
              ),
            ),
            const SizedBox(height: OmiSpacing.sm),
            Text(
              context.l10n.deviceOnboardingVoiceReplySettingsHint(
                context.l10n.settings,
                context.l10n.voiceResponseMode,
              ),
              style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: OmiSpacing.sm),
            OmiButton(
              key: const Key('voice_reply_continue'),
              label: context.l10n.deviceOnboardingContinue,
              onPressed: widget.onComplete,
              expand: true,
              haptic: OmiHaptic.medium,
              labelStyle: OmiType.callout.copyWith(fontWeight: FontWeight.w600, fontFamily: 'Roboto'),
            ),
            const SizedBox(height: OmiSpacing.lg),
          ],
        ),
      );
    });
  }
}

class _PreviewCard extends StatelessWidget {
  const _PreviewCard({
    required this.playing,
    required this.animation,
    required this.route,
    required this.onPressed,
  });

  final bool playing;
  final Animation<double> animation;
  final VoiceOutputRoute route;
  final Future<void> Function() onPressed;

  String _routeLabel(BuildContext context) => switch (route.kind) {
        VoiceOutputRouteKind.headphones => context.l10n.deviceOnboardingVoiceReplyPreviewThroughDevice(
            route.name == null || route.name!.isEmpty
                ? context.l10n.deviceOnboardingVoiceReplyGenericHeadphones
                : route.name!,
          ),
        VoiceOutputRouteKind.speaker => context.l10n.deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker,
        VoiceOutputRouteKind.unknown => context.l10n.deviceOnboardingVoiceReplyPreviewThroughCurrentOutput,
      };

  @override
  Widget build(BuildContext context) {
    final semanticsLabel = playing ? context.l10n.stop : context.l10n.play;
    return Container(
      key: const Key('voice_reply_preview_card'),
      padding: const EdgeInsets.all(OmiSpacing.sm),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
      child: Row(
        children: [
          Semantics(
            button: true,
            label: semanticsLabel,
            child: Material(
              color: OmiColors.accent,
              shape: const CircleBorder(),
              child: InkWell(
                key: const Key('voice_reply_preview_button'),
                onTap: onPressed,
                customBorder: const CircleBorder(),
                child: SizedBox(
                  width: 48,
                  height: 48,
                  child: Icon(playing ? Icons.stop_rounded : Icons.play_arrow_rounded, color: OmiColors.onAccent),
                ),
              ),
            ),
          ),
          const SizedBox(width: OmiSpacing.sm),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  playing
                      ? context.l10n.deviceOnboardingVoiceReplyPreviewPlaying
                      : context.l10n.deviceOnboardingVoiceReplyPreviewIdle,
                  style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600),
                ),
                const SizedBox(height: OmiSpacing.xxs),
                Text(
                  _routeLabel(context),
                  style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                ),
                const SizedBox(height: OmiSpacing.xs),
                SizedBox(
                  height: 18,
                  child: AnimatedBuilder(
                    animation: animation,
                    builder: (context, _) => CustomPaint(
                      key: const Key('voice_reply_waveform'),
                      painter: _VoiceWaveformPainter(active: playing, phase: animation.value),
                      size: const Size(double.infinity, 18),
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _OutputStatus extends StatelessWidget {
  const _OutputStatus({required this.mode, required this.route});

  final int mode;
  final VoiceOutputRoute route;

  @override
  Widget build(BuildContext context) {
    final (:text, :tone, :surface, :icon) = _content(context);
    return Semantics(
      liveRegion: true,
      child: AnimatedContainer(
        key: const Key('voice_reply_output_status'),
        duration: OmiMotion.of(context).standard,
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: OmiSpacing.sm),
        decoration: BoxDecoration(color: surface, borderRadius: OmiRadius.mdAll),
        child: Row(
          children: [
            Icon(icon, size: 20, color: tone),
            const SizedBox(width: OmiSpacing.xs),
            Expanded(child: Text(text, style: OmiType.footnote.copyWith(color: tone, height: 1.3))),
          ],
        ),
      ),
    );
  }

  ({String text, Color tone, Color surface, IconData icon}) _content(BuildContext context) {
    if (mode == 0) {
      return (
        text: context.l10n.deviceOnboardingVoiceReplyStatusOff,
        tone: OmiColors.textSecondary,
        surface: OmiColors.surface1,
        icon: Icons.volume_off_outlined,
      );
    }

    final routeName =
        route.name == null || route.name!.isEmpty ? context.l10n.voiceResponseHeadphonesOnly : route.name!;
    if (mode == 1) {
      return switch (route.kind) {
        VoiceOutputRouteKind.headphones => (
            text: context.l10n.deviceOnboardingVoiceReplyStatusHeadphonesConnected(routeName),
            tone: OmiColors.success,
            surface: OmiColors.successSurface,
            icon: Icons.headphones,
          ),
        VoiceOutputRouteKind.speaker => (
            text: context.l10n.deviceOnboardingVoiceReplyStatusHeadphonesDisconnected,
            tone: OmiColors.textSecondary,
            surface: OmiColors.surface1,
            icon: Icons.headset_off_outlined,
          ),
        VoiceOutputRouteKind.unknown => (
            text: context.l10n.deviceOnboardingVoiceReplyStatusHeadphonesDisconnected,
            tone: OmiColors.textSecondary,
            surface: OmiColors.surface1,
            icon: Icons.help_outline,
          ),
      };
    }

    return switch (route.kind) {
      VoiceOutputRouteKind.headphones => (
          text: context.l10n.deviceOnboardingVoiceReplyStatusAlwaysHeadphones(routeName),
          tone: OmiColors.success,
          surface: OmiColors.successSurface,
          icon: Icons.headphones,
        ),
      VoiceOutputRouteKind.speaker => (
          text: context.l10n.deviceOnboardingVoiceReplyStatusAlwaysSpeaker,
          tone: OmiColors.textSecondary,
          surface: OmiColors.surface1,
          icon: Icons.volume_up_outlined,
        ),
      VoiceOutputRouteKind.unknown => (
          text: context.l10n.deviceOnboardingVoiceReplyStatusAlwaysSpeaker,
          tone: OmiColors.textSecondary,
          surface: OmiColors.surface1,
          icon: Icons.volume_up_outlined,
        ),
    };
  }
}

class _VoiceWaveformPainter extends CustomPainter {
  const _VoiceWaveformPainter({required this.active, required this.phase});

  final bool active;
  final double phase;

  @override
  void paint(Canvas canvas, Size size) {
    const bars = 18;
    const gap = 3.0;
    final width = (size.width - gap * (bars - 1)) / bars;
    final paint = Paint()..color = OmiColors.textPrimary.withValues(alpha: active ? 1 : 0.24);
    for (var index = 0; index < bars; index++) {
      final base = active ? 0.3 + ((index * 7) % 11) / 16 : 0.22;
      final pulse = active ? 0.55 + 0.45 * math.sin((phase * math.pi * 2) + index * 0.72).abs() : 1.0;
      final height = size.height * base * pulse;
      final left = index * (width + gap);
      final top = (size.height - height) / 2;
      canvas.drawRRect(
        RRect.fromRectAndRadius(Rect.fromLTWH(left, top, width, height), const Radius.circular(2)),
        paint,
      );
    }
  }

  @override
  bool shouldRepaint(covariant _VoiceWaveformPainter oldDelegate) =>
      oldDelegate.active != active || oldDelegate.phase != phase;
}
