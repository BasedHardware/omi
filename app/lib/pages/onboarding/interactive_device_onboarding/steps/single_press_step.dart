import 'dart:async';
import 'dart:math';

import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';

import 'package:provider/provider.dart';

import 'package:omi/models/voice_question_result.dart';
import 'package:omi/gen/assets.gen.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/widgets/onboarding_step_scaffold.dart';
import 'package:omi/utils/l10n_extensions.dart';

String _stripMarkdown(String text) {
  return text
      .replaceAllMapped(RegExp(r'\*\*(.+?)\*\*'), (m) => m[1]!)
      .replaceAllMapped(RegExp(r'\*(.+?)\*'), (m) => m[1]!)
      .replaceAllMapped(RegExp(r'__(.+?)__'), (m) => m[1]!)
      .replaceAllMapped(RegExp(r'_(.+?)_'), (m) => m[1]!)
      .replaceAllMapped(RegExp(r'~~(.+?)~~'), (m) => m[1]!)
      .replaceAllMapped(RegExp(r'`(.+?)`'), (m) => m[1]!);
}

class SinglePressStep extends StatefulWidget {
  final VoidCallback onComplete;

  const SinglePressStep({super.key, required this.onComplete});

  @override
  State<SinglePressStep> createState() => _SinglePressStepState();
}

class _SinglePressStepState extends State<SinglePressStep> with TickerProviderStateMixin {
  late AnimationController _animController;
  late AnimationController _bounceController;

  bool _wasListening = false;
  bool _showPressAgain = false;
  Timer? _pressAgainTimer;

  @override
  void initState() {
    super.initState();
    _animController = AnimationController(vsync: this, duration: const Duration(seconds: 4))..repeat();
    _bounceController = AnimationController(vsync: this, duration: const Duration(milliseconds: 1200))..repeat();
  }

  @override
  void dispose() {
    _pressAgainTimer?.cancel();
    _animController.dispose();
    _bounceController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Consumer<DeviceOnboardingProvider>(
      builder: (context, provider, _) {
        if (provider.voiceSessionActive && !_wasListening) {
          _wasListening = true;
          _bounceController.stop();
          // Give the user a few seconds to speak before nudging the second press.
          _pressAgainTimer?.cancel();
          _pressAgainTimer = Timer(const Duration(seconds: 3), () {
            if (mounted) setState(() => _showPressAgain = true);
          });
        } else if (!provider.voiceSessionActive && _wasListening) {
          _wasListening = false;
          _pressAgainTimer?.cancel();
          _showPressAgain = false;
        }

        if (OmiFreshScope.of(context)) return _freshPage(provider);
        final listening = provider.voiceSessionActive;
        final waiting = !listening && !provider.questionSent && provider.aiResponse == null;
        final String title;
        final String subtitle;
        if (provider.aiResponse != null || provider.questionSent) {
          title = context.l10n.deviceOnboardingAskQuestionTitle;
          subtitle = '';
        } else if (listening) {
          title = context.l10n.deviceOnboardingAskNowTitle;
          subtitle = context.l10n.deviceOnboardingAskNowSubtitle;
        } else {
          title = context.l10n.deviceOnboardingPressButtonTitle;
          subtitle = context.l10n.deviceOnboardingPressButtonSubtitle;
        }
        assert(waiting || listening || provider.questionSent || provider.aiResponse != null);

        return OnboardingStepScaffold(
          title: title,
          subtitle: subtitle,
          content: Column(children: [const Spacer(flex: 1), _buildContent(provider), const Spacer(flex: 2)]),
          // Answered: Continue. A reply that failed (no connection, a stack without AI) offers "Skip this
          // step", so the reader is never stuck here; the close X still leaves the whole tour.
          bottomAction: provider.aiResponse != null
              ? OnboardingContinueButton(onPressed: widget.onComplete)
              : provider.questionFailed
                  ? OmiButton.tertiary(
                      key: const Key('device_onboarding_skip_step'),
                      label: context.l10n.deviceOnboardingSkipStep,
                      size: OmiButtonSize.compact,
                      onPressed: widget.onComplete,
                    )
                  : null,
        );
      },
    );
  }

  /// Press, ask, press again, answer: one page whose picture and card follow the Omi.
  Widget _freshPage(DeviceOnboardingProvider provider) {
    final l10n = context.l10n;
    final answer = provider.aiResponse;
    final question = provider.userQuestion;
    final listening = provider.voiceSessionActive;
    final Widget card;
    if (answer != null) {
      card = OmiFreshCard(
        padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (question != null && question.isNotEmpty) ...[
              Text(question, style: OmiFresh.rowDetail, maxLines: 3, overflow: TextOverflow.ellipsis),
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 13),
                child: Divider(height: 1, thickness: 1, color: OmiFresh.hairline),
              ),
            ],
            Text(
              _stripMarkdown(answer),
              style: OmiFresh.speech,
              maxLines: 10,
              overflow: TextOverflow.ellipsis,
            ),
          ],
        ),
      );
    } else if (provider.questionSent) {
      card = OmiFreshCard(
        padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 18),
        child: Row(
          children: [
            const OmiSpinner(size: OmiSpinnerSize.small),
            const SizedBox(width: 14),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(l10n.deviceOnboardingProcessingQuestion, style: OmiFresh.rowTitle),
                  if (question != null && question.isNotEmpty)
                    Text(question, style: OmiFresh.rowDetail, maxLines: 2, overflow: TextOverflow.ellipsis),
                ],
              ),
            ),
          ],
        ),
      );
    } else if (listening) {
      card = OmiFreshCard(
        selected: true,
        padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(child: Text(l10n.freshAskOutLoud, style: OmiFresh.rowTitle)),
                const SizedBox(width: OmiSpacing.sm),
                Text(l10n.deviceOnboardingListening, style: OmiFresh.label.copyWith(color: OmiFresh.blue)),
              ],
            ),
            const SizedBox(height: OmiSpacing.sm),
            AnimatedBuilder(
              animation: _animController,
              builder: (context, _) => OmiFreshWave(color: OmiFresh.blue, phase: _animController.value * 3, height: 36),
            ),
            const SizedBox(height: 10),
            // Bold once they had time to speak: the second press is what readers miss.
            Text(
              l10n.freshPressAgain,
              style: _showPressAgain
                  ? OmiFresh.rowDetail.copyWith(color: OmiFresh.ink, fontWeight: FontWeight.w600)
                  : OmiFresh.rowDetail,
            ),
          ],
        ),
      );
    } else {
      card = Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          OmiFreshAction(press: '1×', title: l10n.deviceOnboardingPressButtonTitle, detail: l10n.freshOneShortPress),
          if (provider.questionFailed) ...[
            const SizedBox(height: OmiSpacing.md),
            Semantics(
              liveRegion: true,
              child: Text(
                switch (provider.questionFailure) {
                  VoiceQuestionFailure.noSpeech => l10n.voiceQuestionNoSpeech,
                  VoiceQuestionFailure.quota => l10n.chatLimitReachedUpgrade,
                  _ => l10n.chatReplyFailed,
                },
                style: OmiFresh.rowDetail,
                textAlign: TextAlign.center,
              ),
            ),
          ],
        ],
      );
    }
    return OmiFreshPage(
      aura: answer != null ? OmiAura.bottom : OmiAura.none,
      hero: OmiFreshPendant(
        light: OmiLight.blue,
        size: answer != null ? 218 : (listening ? 196 : 268),
        pressing: answer == null && !listening && !provider.questionSent,
        listening: listening,
      ),
      content: [
        OmiFreshHead(kicker: l10n.freshKickerAsk, title: l10n.freshAskTitle),
        const SizedBox(height: OmiSpacing.xl),
        card,
        const SizedBox(height: 26),
      ],
      footer: [
        if (answer != null)
          OnboardingContinueButton(onPressed: widget.onComplete)
        else if (provider.questionFailed)
          OmiButton.tertiary(
            key: const Key('device_onboarding_skip_step'),
            label: l10n.deviceOnboardingSkipStep,
            expand: true,
            maxLines: null,
            onPressed: widget.onComplete,
          ),
      ],
    );
  }

  Widget _buildContent(DeviceOnboardingProvider provider) {
    // Response received
    if (provider.aiResponse != null) {
      return Container(
        width: double.infinity,
        padding: const EdgeInsets.all(20),
        decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(20)),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (provider.userQuestion != null && provider.userQuestion!.isNotEmpty) ...[
              Text(
                provider.userQuestion!,
                style: TextStyle(color: OmiColors.textSecondary, fontSize: 14, height: 1.3),
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
              ),
              const SizedBox(height: 12),
              Divider(height: 1, color: OmiColors.border),
              const SizedBox(height: 12),
            ],
            Text(
              _stripMarkdown(provider.aiResponse!),
              style: TextStyle(color: OmiColors.textPrimary, fontSize: 16, height: 1.5),
              maxLines: 10,
              overflow: TextOverflow.ellipsis,
            ),
          ],
        ),
      );
    }

    // Processing
    if (provider.questionSent) {
      return Container(
        padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 24),
        decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(20)),
        child: Column(
          children: [
            AnimatedBuilder(
              animation: _animController,
              builder: (context, _) {
                return ShaderMask(
                  shaderCallback: (bounds) {
                    return LinearGradient(
                      colors: [
                        OmiColors.textPrimary.withValues(alpha: 0.3),
                        OmiColors.textPrimary,
                        OmiColors.textPrimary.withValues(alpha: 0.3),
                      ],
                      stops: [
                        (_animController.value - 0.3).clamp(0.0, 1.0),
                        _animController.value,
                        (_animController.value + 0.3).clamp(0.0, 1.0),
                      ],
                      begin: Alignment.centerLeft,
                      end: Alignment.centerRight,
                    ).createShader(bounds);
                  },
                  child: Text(
                    context.l10n.deviceOnboardingProcessingQuestion,
                    style: TextStyle(color: OmiColors.textPrimary, fontSize: 17, fontWeight: FontWeight.w500),
                  ),
                );
              },
            ),
            if (provider.userQuestion != null && provider.userQuestion!.isNotEmpty) ...[
              const SizedBox(height: 12),
              Text(
                provider.userQuestion!,
                style: TextStyle(color: OmiColors.textSecondary, fontSize: 14, fontStyle: FontStyle.italic),
                textAlign: TextAlign.center,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
              ),
            ],
          ],
        ),
      );
    }

    // Dropped empty or came back with no speech detected — invite a retry
    // instead of leaving the user stuck on "Processing" forever.
    if (provider.questionFailed) {
      return Column(
        children: [
          _buildOmiWithBounce(),
          const SizedBox(height: 24),
          Text(
            switch (provider.questionFailure) {
              VoiceQuestionFailure.noSpeech => context.l10n.voiceQuestionNoSpeech,
              VoiceQuestionFailure.quota => context.l10n.chatLimitReachedUpgrade,
              _ => context.l10n.chatReplyFailed,
            },
            style: OmiType.footnote.copyWith(color: OmiColors.textSecondary, fontWeight: FontWeight.w500),
            textAlign: TextAlign.center,
          ),
        ],
      );
    }

    // Listening — Omi with pulsating circles + waveform
    if (provider.voiceSessionActive) {
      return Column(
        children: [
          _buildOmiWithPulse(),
          const SizedBox(height: 24),
          AnimatedBuilder(
            animation: _animController,
            builder: (context, _) {
              return Container(
                padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 16),
                decoration: BoxDecoration(
                  color: const Color(0xFF4CAF50).withValues(alpha: 0.1),
                  borderRadius: BorderRadius.circular(20),
                  border: Border.all(color: const Color(0xFF4CAF50).withValues(alpha: 0.3)),
                ),
                child: Row(
                  children: [
                    const Icon(Icons.mic, color: Color(0xFF4CAF50), size: 22),
                    const SizedBox(width: 14),
                    Expanded(
                      child: CustomPaint(
                        painter: _StaticWaveformPainter(
                          phase: _animController.value * 2 * pi * 3,
                          color: const Color(0xFF4CAF50).withValues(alpha: 0.5),
                        ),
                        size: const Size(double.infinity, 28),
                      ),
                    ),
                    const SizedBox(width: 14),
                    Text(
                      context.l10n.deviceOnboardingListening,
                      style: const TextStyle(color: Color(0xFF4CAF50), fontSize: 14, fontWeight: FontWeight.w500),
                    ),
                  ],
                ),
              );
            },
          ),
          const SizedBox(height: 20),
          AnimatedOpacity(
            opacity: _showPressAgain ? 1 : 0,
            duration: const Duration(milliseconds: 300),
            child: _buildPressPill(context.l10n.deviceOnboardingPressAgainHint),
          ),
        ],
      );
    }

    // Waiting — Omi with bounce click animation and an explicit "press once" cue
    return Column(
      children: [
        _buildOmiWithBounce(),
        const SizedBox(height: 24),
        _buildPressPill('1×'),
      ],
    );
  }

  Widget _buildPressPill(String label) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 12),
      decoration: BoxDecoration(color: OmiColors.textPrimary, borderRadius: OmiRadius.pillAll),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(Icons.touch_app_rounded, color: OmiColors.surface0, size: 20),
          const SizedBox(width: 10),
          Text(
            label,
            style: OmiType.subhead.copyWith(color: OmiColors.surface0, fontWeight: FontWeight.w600),
          ),
        ],
      ),
    );
  }

  /// The device picture is smaller on a short window, so what is said under it stays in view.
  bool get _short => MediaQuery.sizeOf(context).height < 640;
  double get _imageSize => _short ? 100 : 140;

  Widget _buildOmiWithPulse() {
    final pixelRatio = MediaQuery.of(context).devicePixelRatio;
    final imageSize = _imageSize;
    final containerSize = imageSize + (_short ? 60 : 120);

    return AnimatedBuilder(
      animation: _animController,
      builder: (context, child) {
        return SizedBox(
          width: containerSize,
          height: containerSize,
          child: Stack(
            alignment: Alignment.center,
            children: [
              for (int i = 0; i < 3; i++) _buildPulseCircle(i, imageSize, containerSize),
              Image.asset(
                Assets.images.omiWithoutRope.path,
                height: imageSize,
                width: imageSize,
                cacheHeight: (imageSize * pixelRatio).round(),
                cacheWidth: (imageSize * pixelRatio).round(),
              ),
            ],
          ),
        );
      },
    );
  }

  Widget _buildPulseCircle(int index, double imageSize, double containerSize) {
    final progress = (_animController.value + index * 0.33) % 1.0;
    final diameter = imageSize + (containerSize - imageSize) * progress;
    final opacity = (1.0 - progress).clamp(0.0, 0.25);

    return Container(
      width: diameter,
      height: diameter,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        border: Border.all(color: OmiColors.textPrimary.withValues(alpha: opacity), width: 1.5),
      ),
    );
  }

  Widget _buildOmiWithBounce() {
    final pixelRatio = MediaQuery.of(context).devicePixelRatio;
    final imageSize = _imageSize;

    return AnimatedBuilder(
      animation: _bounceController,
      builder: (context, _) {
        final t = _bounceController.value;
        // 0.0-0.3: scale down, 0.3-0.5: bounce back, 0.5-1.0: rest
        double scale;
        if (t < 0.3) {
          scale = 1.0 - 0.1 * (t / 0.3);
        } else if (t < 0.5) {
          scale = 0.9 + 0.1 * ((t - 0.3) / 0.2);
        } else {
          scale = 1.0;
        }

        return Transform.scale(
          scale: scale,
          child: Image.asset(
            Assets.images.omiWithoutRope.path,
            height: imageSize,
            width: imageSize,
            cacheHeight: (imageSize * pixelRatio).round(),
            cacheWidth: (imageSize * pixelRatio).round(),
          ),
        );
      },
    );
  }
}

class _StaticWaveformPainter extends CustomPainter {
  final double phase;
  final Color color;

  _StaticWaveformPainter({required this.phase, required this.color});

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..color = color
      ..strokeWidth = 2.0
      ..style = PaintingStyle.stroke
      ..strokeCap = StrokeCap.round;

    final path = Path();
    final midY = size.height / 2;
    for (double x = 0; x < size.width; x += 1) {
      final n = x / size.width;
      final ampMod = 0.6 + 0.4 * sin(phase);
      final y = midY + sin(n * 4 * pi) * 8 * ampMod + sin(n * 11 * pi) * 4 * ampMod;
      if (x == 0) {
        path.moveTo(x, y);
      } else {
        path.lineTo(x, y);
      }
    }
    canvas.drawPath(path, paint);
  }

  @override
  bool shouldRepaint(_StaticWaveformPainter oldDelegate) => phase != oldDelegate.phase;
}
