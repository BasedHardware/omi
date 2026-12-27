import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:permission_handler/permission_handler.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// The analytics names one host of [TeachVoiceView] reports under, so first run and the
/// standalone page stay separate on the dashboards.
@immutable
class TeachVoiceEvents {
  const TeachVoiceEvents({
    required this.started,
    required this.completed,
    required this.skipped,
    this.properties = const {},
  });

  /// First run ("Omi is already listening").
  static const onboarding = TeachVoiceEvents(
    started: 'Onboarding First Memory Started',
    completed: 'Onboarding First Memory Completed',
    skipped: 'Onboarding First Memory Skipped',
  );

  /// The standalone page, opened from Home or Settings; [entry] says which.
  factory TeachVoiceEvents.voiceProfile({required String entry}) => TeachVoiceEvents(
        started: 'Voice Profile Capture Started',
        completed: 'Voice Profile Capture Completed',
        skipped: 'Voice Profile Capture Skipped',
        properties: {'entry': entry},
      );

  final String started;
  final String completed;
  final String skipped;

  /// Added to every event this host sends.
  final Map<String, Object> properties;
}

/// The one way the app teaches Omi the reader's voice: the reader talks freely for a few sentences
/// while the live transcript comes in. The talk becomes a real conversation on Home (the recording
/// is closed on Continue so it is summarized now) and its audio becomes the voice profile. The words
/// come from the reader's Omi; without one the page asks to connect it first, except on first run
/// when the capture layer lets the phone record ([listensThroughPhone]): the page then listens through
/// the phone microphone, and keeps no voice sample.
///
/// Hosts give it a [frame]: first run puts it in the onboarding card (`FirstMemoryStep`), Home and
/// Settings in a pushed page (`VoiceProfilePage`).
class TeachVoiceView extends StatefulWidget {
  const TeachVoiceView({
    super.key,
    required this.deviceConnected,
    required this.onDone,
    required this.frame,
    required this.events,
    this.capture,
    this.standalone = false,
    this.listensThroughPhone = false,
  });

  /// An Omi is paired and should be streaming.
  final bool deviceConnected;

  /// [made] is true when the reader's talk was handed over to become a conversation.
  final void Function({required bool made}) onDone;

  /// Lays out the step's [content] (scrolls) and [footer] (stays visible).
  final Widget Function(BuildContext context, List<Widget> content, List<Widget> footer) frame;

  final TeachVoiceEvents events;

  /// Tests and the visual audit pass a fake; otherwise the app's capture pipeline.
  final ActivationCapture? capture;

  /// Opened from Home or Settings rather than first run: a new voice sample replaces any existing
  /// profile (the reader chose to redo it), and capture returns to how it was when the page closes.
  final bool standalone;

  /// No Omi, and the capture layer says the phone may record: listen through the phone microphone.
  /// The microphone is asked for only after the reader taps Allow, with the reason shown. The phone's
  /// audio stays inside capture, so no voice sample is taught from it.
  final bool listensThroughPhone;

  /// Words heard before Continue appears when no voice sample is being learned: enough for a
  /// summary, not a speech.
  static int get minWords => RetentionKnob.firstRecordingMinWords.value;

  /// Words that turn Continue on even when the voice bar has not filled, so a quiet speaker whose
  /// speech the meter undercounts is never left with only Skip.
  static int get voiceFallbackWords => RetentionKnob.firstRecordingFallbackWords.value;

  /// How long "Got your voice" shows before the step moves on by itself.
  static const autoAdvanceDelay = Duration(milliseconds: 1200);

  @override
  State<TeachVoiceView> createState() => _TeachVoiceViewState();
}

enum _Phase { starting, listening, needsMicrophone, needsDevice, failed, busy, paused }

class _TeachVoiceViewState extends State<TeachVoiceView> {
  late final ActivationCapture _capture = widget.capture ?? _defaultCapture();

  ActivationCapture _defaultCapture() {
    if (DemoActivationCapture.enabled) {
      return DemoActivationCapture(script: _demoScript, result: const ActivationResult(transcript: ''));
    }
    return PipelineActivationCapture(
      context,
      expectDevice: !widget.listensThroughPhone,
      standalone: widget.standalone,
      phone: widget.listensThroughPhone,
    );
  }

  _Phase _phase = _Phase.starting;
  bool _microphoneBlocked = false;
  AppLifecycleListener? _settingsListener;
  bool _left = false;
  late final bool _learnsVoice =
      !widget.listensThroughPhone && (widget.standalone || !SharedPreferencesUtil().hasSpeakerProfile);

  /// The voice bar is the step's goal: Continue waits for it, and a full bar moves on by itself.
  late final ValueListenable<double>? _voiceGoal =
      _learnsVoice && _capture is VoiceSampleProgress ? (_capture as VoiceSampleProgress).voiceProgress : null;
  Timer? _autoAdvance;

  static const _demoScript = 'Hey Omi, so this week I am mostly fixing our onboarding flow, starting with pairing, '
      'and on the weekend I play a lot of Hearthstone Battlegrounds with friends.';

  @override
  void initState() {
    super.initState();
    _voiceGoal?.addListener(_onVoiceProgress);
    unawaited(_start());
  }

  /// A full bar is the finish moment: "Got your voice" shows, then the step continues on its own.
  void _onVoiceProgress() {
    if (_left || _autoAdvance != null || _phase != _Phase.listening || (_voiceGoal?.value ?? 0) < 1) return;
    OmiHaptics.success();
    _autoAdvance = Timer(TeachVoiceView.autoAdvanceDelay, () {
      if (mounted) _continue(auto: true);
    });
  }

  /// With no voice sample to learn, the words on screen count, the phone's own too: the server may
  /// send none. Once there were enough it stays so; the phone's words can go when its recogniser restarts.
  bool _enoughShown = false;

  bool _canContinue() {
    if (_phase != _Phase.listening) return false;
    final goal = _voiceGoal;
    if (goal == null) return _enoughShown |= _wordCount(_capture.liveText.value) >= TeachVoiceView.minWords;
    // A full bar keeps the sample from its audio even when no live words came back (#27519).
    return goal.value >= 1 || _wordCount(_capture.heardText.value) >= TeachVoiceView.voiceFallbackWords;
  }

  void _track(String event, Map<String, Object> properties) {
    PlatformManager.instance.analytics.track(event, properties: {...properties, ...widget.events.properties});
  }

  /// Connected from this page's own prompt.
  bool _connectedHere = false;

  /// No Omi to listen through. Tests and the demo bring their own capture.
  bool get _needsDevice =>
      !widget.deviceConnected &&
      !widget.listensThroughPhone &&
      !_connectedHere &&
      widget.capture == null &&
      !DemoActivationCapture.enabled;

  Future<void> _connectDevice() async {
    OmiHaptics.selection();
    final connected = await Navigator.of(context).push<bool>(omiPageRoute(
      builder: (routeContext) => ConnectDevicePage(onConnected: () => Navigator.of(routeContext).pop(true)),
    ));
    if (connected != true || !mounted || _left) return;
    _connectedHere = true;
    await _start();
  }

  Future<void> _start() async {
    if (_needsDevice) {
      setState(() => _phase = _Phase.needsDevice);
      return;
    }
    setState(() => _phase = _Phase.starting);
    final result = await _capture.start();
    if (!mounted || _left) return;
    setState(() {
      _microphoneBlocked = result == ActivationStart.microphoneBlocked;
      _phase = switch (result) {
        ActivationStart.listening => _Phase.listening,
        ActivationStart.needsMicrophone || ActivationStart.microphoneBlocked => _Phase.needsMicrophone,
        ActivationStart.failed => _Phase.failed,
        ActivationStart.busy => _Phase.busy,
        ActivationStart.paused => _Phase.paused,
      };
    });
    // Once per page: Allow after a microphone ask starts again, but it is the same session.
    if (_startTracked) return;
    _startTracked = true;
    _track(widget.events.started, {
      'result': _microphoneBlocked ? ActivationStart.needsMicrophone.name : result.name,
      'source': _capture.usesDevice ? 'device' : 'phone',
    });
  }

  bool _startTracked = false;

  /// The running recording that blocks the page, when the reader can end it from here.
  EndsRecordingInProgress? get _endable {
    final Object capture = _capture;
    return capture is EndsRecordingInProgress && capture.canEndRecordingInProgress ? capture : null;
  }

  bool _ending = false;

  /// "End Conversation and Teach": the running recording is saved as any ended conversation is, then
  /// the page listens.
  Future<void> _endAndTeach() async {
    final endable = _endable;
    if (_ending || _left || endable == null) return;
    OmiHaptics.selection();
    setState(() => _ending = true);
    final ended = await endable.endRecordingInProgress();
    if (!mounted || _left) return;
    setState(() => _ending = false);
    if (!ended) {
      OmiFeedback.error(context, context.l10n.voiceProfileCouldNotEnd);
      return;
    }
    await _start();
  }

  ResumesPausedCapture? get _resumable {
    final Object capture = _capture;
    return capture is ResumesPausedCapture ? capture : null;
  }

  bool _resuming = false;
  bool _externalRestartScheduled = false;

  /// "Resume Recording": unpauses the connected Omi through Device Settings' resume path, then
  /// starts listening.
  Future<void> _resumeRecording() async {
    final resumable = _resumable;
    if (_resuming || _left || _phase != _Phase.paused || resumable == null) return;
    OmiHaptics.medium();
    setState(() => _resuming = true);
    var resumed = false;
    try {
      resumed = await resumable.resumePausedCapture();
    } catch (_) {
      resumed = false;
    }
    if (!mounted || _left) return;
    setState(() => _resuming = false);
    if (!resumed) {
      OmiFeedback.error(context, context.l10n.voiceProfileCouldNotResume);
      return;
    }
    await _start();
  }

  // Returning from Settings only refreshes the button. Recording still needs a tap.
  Future<void> _refreshMicrophone() async {
    if (!_microphoneBlocked || _left) return;
    final status = await Permission.microphone.status;
    if (mounted && !_left && !status.isPermanentlyDenied) setState(() => _microphoneBlocked = false);
  }

  Future<void> _allowMicrophone() async {
    OmiHaptics.selection();
    if (_microphoneBlocked) {
      _settingsListener ??= AppLifecycleListener(onResume: _refreshMicrophone);
      await openAppSettings();
      return;
    }
    final status = await Permission.microphone.request();
    if (!mounted || _left) return;
    if (status.isGranted) {
      await _start();
    } else if (status.isPermanentlyDenied) {
      setState(() => _microphoneBlocked = true);
    } else {
      await openAppSettings();
    }
  }

  void _continue({bool auto = false}) {
    if (_left) return;
    _left = true;
    _autoAdvance?.cancel();
    if (!auto) OmiHaptics.selection();
    _track(widget.events.completed, {
      'words': _wordCount(_capture.heardText.value),
      'source': _capture.usesDevice ? 'device' : 'phone',
      'auto': auto,
    });
    // Closes the recording so it is summarized now, and uploads the voice sample, in the background:
    // the notes land on Home while the reader carries on.
    unawaited(_capture.finish(timeout: const Duration(seconds: 60)));
    widget.onDone(made: true);
  }

  void _skip() {
    if (_left) return;
    _left = true;
    _autoAdvance?.cancel();
    _track(widget.events.skipped, {'phase': _phase.name});
    unawaited(_capture.cancel());
    widget.onDone(made: false);
  }

  @override
  void dispose() {
    _settingsListener?.dispose();
    _voiceGoal?.removeListener(_onVoiceProgress);
    _autoAdvance?.cancel();
    // System back or a relaunch mid-step: never leave a microphone recording behind.
    if (!_left) unawaited(_capture.cancel());
    super.dispose();
  }

  static int _wordCount(String text) => text.trim().isEmpty ? 0 : text.trim().split(RegExp(r'\s+')).length;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    // Whether the running conversation is this phone's can settle after the page opened, through the
    // live read or the capture (a busy page attached no capture listener): rebuild when it does.
    if (_phase == _Phase.busy) {
      context.select<ConversationsV3Provider?, bool>((_) => _endable != null);
      context.select<CaptureProvider?, bool>((_) => _endable != null);
    } else if (_phase == _Phase.paused && _capture is PipelineActivationCapture) {
      // If the user unpauses on the pendant itself (or via Siri/Widget), leave the paused notice
      // and start listening without sending a second resume request.
      final externalUnpaused = context.select<CaptureProvider?, bool>(
        (c) => c != null && PipelineActivationCapture.movedOutOfPausedPendant(c),
      );
      if (!_resuming && externalUnpaused && !_externalRestartScheduled) {
        _externalRestartScheduled = true;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          _externalRestartScheduled = false;
          if (mounted && !_left && _phase == _Phase.paused && !_resuming) {
            unawaited(_start());
          }
        });
      }
    }
    final fresh = OmiFreshScope.of(context);
    final instructions = widget.listensThroughPhone ? l10n.firstMemoryFreeTalkPhone : l10n.firstMemoryFreeTalkDevice;
    // While another recording runs or the Omi is paused, the talk instructions would contradict the notice below.
    final talk = _phase != _Phase.busy && _phase != _Phase.paused && _phase != _Phase.needsDevice;
    return widget.frame(
      context,
      [
        // One instruction and a few example topics, never questions to read out: the reader just talks.
        if (fresh)
          OmiFreshHead(
            kicker: l10n.freshKickerFirstRecording,
            title: l10n.firstMemoryFreeTalkTitle,
            body: talk ? instructions : null,
          )
        else
          Semantics(header: true, child: Text(l10n.firstMemoryFreeTalkTitle, style: OmiType.title1)),
        if (talk && !fresh) ...[
          const SizedBox(height: OmiSpacing.xs),
          Text(
            instructions,
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.45),
          ),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            l10n.firstMemoryFreeTalkHints,
            style: OmiType.footnote.copyWith(color: OmiColors.textTertiary, height: 1.45),
          ),
        ],
        const SizedBox(height: OmiSpacing.lg),
        if (_phase == _Phase.needsMicrophone)
          _Notice(text: _microphoneBlocked ? l10n.micBlockedCannotRecord : l10n.firstMemoryMicrophoneNeeded)
        else if (_phase == _Phase.needsDevice)
          _Notice(key: const Key('voice_profile_needs_device'), text: l10n.firstCaptureConnectDescription)
        else if (_phase == _Phase.failed)
          _Notice(text: l10n.firstMemoryCouldNotStart)
        else if (_phase == _Phase.paused)
          _Notice(
            key: const Key('voice_profile_paused'),
            text: l10n.voiceProfileOmiPaused,
          )
        else if (_phase == _Phase.busy)
          // Another recording is running (it may be a meeting): nothing here touches it unless the
          // reader ends it.
          _Notice(
            key: const Key('voice_profile_recording_in_progress'),
            text: _endable != null ? l10n.voiceProfileEndToTeach : l10n.voiceProfileRecordingInProgress,
          )
        else
          // Shown from the first moment, so the reader sees Omi is hearing them before words come back.
          _LiveTranscript(
            text: _capture.liveText,
            level: _capture.level,
            listening: _phase == _Phase.listening,
            source: widget.listensThroughPhone ? l10n.firstMemoryListeningPhone : l10n.firstMemoryListeningDevice,
          ),
      ],
      [
        const SizedBox(height: OmiSpacing.md),
        if (_phase == _Phase.listening && _voiceGoal != null) _VoiceProgress(progress: _voiceGoal!),
        const SizedBox(height: OmiSpacing.md),
        if (_phase == _Phase.needsMicrophone)
          OmiButton(
            key: const Key('first_memory_allow_microphone'),
            label: _microphoneBlocked ? l10n.openSettings : l10n.firstMemoryAllowMicrophone,
            expand: true,
            onPressed: _allowMicrophone,
          )
        else if (_phase == _Phase.needsDevice)
          OmiButton(
            key: const Key('voice_profile_connect_device'),
            label: l10n.connectDevice,
            expand: true,
            onPressed: _connectDevice,
          )
        else if (_phase == _Phase.paused)
          OmiButton(
            key: const Key('voice_profile_resume_recording'),
            label: l10n.resumeRecording,
            expand: true,
            maxLines: null,
            isLoading: _resuming,
            onPressed: _resumable == null ? null : _resumeRecording,
          )
        // Another recording blocks the page: end it here and teach, or Skip (and back).
        else if (_phase == _Phase.busy)
          _endable == null
              ? const SizedBox.shrink()
              : OmiButton(
                  key: const Key('voice_profile_end_and_teach'),
                  label: l10n.voiceProfileEndAndTeach,
                  expand: true,
                  isLoading: _ending,
                  onPressed: _endAndTeach,
                )
        else
          ListenableBuilder(
            // For a voice sample the server's words count, not the phone's own: they are the sample's words.
            listenable: _voiceGoal == null ? _capture.liveText : Listenable.merge([_capture.heardText, _voiceGoal!]),
            builder: (context, _) => OmiButton(
              key: const Key('first_memory_continue'),
              label: l10n.continueButton,
              expand: true,
              maxLines: null,
              onPressed: _canContinue() ? _continue : null,
            ),
          ),
        const SizedBox(height: OmiSpacing.xxs),
        OmiButton.tertiary(
          key: const Key('first_memory_skip'),
          label: l10n.skip,
          expand: true,
          maxLines: null,
          onPressed: _skip,
        ),
      ],
    );
  }
}

/// The words as they come in, in a box that is there from the start: a sound meter and a
/// placeholder until the first words arrive, then only the end of the text, earlier lines fading out.
class _LiveTranscript extends StatelessWidget {
  const _LiveTranscript({required this.text, required this.level, required this.listening, required this.source});

  final ValueListenable<String> text;
  final ValueListenable<double> level;
  final bool listening;

  /// "Listening through your Omi" or "... phone": where the words come from.
  final String source;

  Widget _freshCard(BuildContext context) => OmiFreshCard(
        selected: true,
        padding: const EdgeInsets.all(20),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Container(
                  width: 8,
                  height: 8,
                  margin: const EdgeInsets.all(5),
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: listening ? OmiFresh.blue : OmiFresh.faint,
                    boxShadow: [if (listening) const BoxShadow(color: OmiFresh.blueHalo, spreadRadius: 5)],
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    source,
                    style: OmiFresh.label.copyWith(color: listening ? OmiFresh.blue : OmiFresh.muted),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 18),
            ValueListenableBuilder<double>(
              valueListenable: level,
              builder: (context, value, _) => TweenAnimationBuilder<double>(
                tween: Tween(end: listening ? 0.12 + 0.88 * value.clamp(0.0, 1.0) : 0.0),
                duration: OmiMotion.of(context).quick,
                builder: (context, value, _) =>
                    OmiFreshWave(color: listening ? OmiFresh.blue : OmiFresh.faint, level: value, height: 44),
              ),
            ),
            const SizedBox(height: 18),
            SizedBox(
              height: 140,
              child: ValueListenableBuilder<String>(
                valueListenable: text,
                builder: (context, value, _) {
                  const style = OmiFresh.speech;
                  final empty = value.trim().isEmpty;
                  return Align(
                    alignment: empty ? AlignmentDirectional.topStart : AlignmentDirectional.bottomStart,
                    child: SingleChildScrollView(
                      reverse: !empty,
                      physics: const NeverScrollableScrollPhysics(),
                      child: Semantics(
                        liveRegion: !empty,
                        child: Text(
                          empty ? context.l10n.firstMemoryTranscriptPlaceholder : value,
                          style: empty ? style.copyWith(color: OmiFresh.faint) : style,
                        ),
                      ),
                    ),
                  );
                },
              ),
            ),
          ],
        ),
      );

  @override
  Widget build(BuildContext context) {
    if (OmiFreshScope.of(context)) return _freshCard(context);
    final light = Theme.of(context).brightness == Brightness.light;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(OmiSpacing.md),
      decoration: BoxDecoration(
        color: OmiColors.surface1,
        borderRadius: OmiRadius.lgAll,
        border: Border.all(color: OmiColors.border.withValues(alpha: light ? 0.6 : 0.4)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              _SoundMeter(level: level, live: listening),
              const SizedBox(width: OmiSpacing.xs),
              Flexible(
                child: Text(
                  source,
                  style: OmiType.caption.copyWith(color: OmiColors.textTertiary),
                ),
              ),
            ],
          ),
          const SizedBox(height: OmiSpacing.xs),
          ValueListenableBuilder<String>(
            valueListenable: text,
            builder: (context, value, _) {
              if (value.trim().isEmpty) {
                return SizedBox(
                  height: 96,
                  child: Align(
                    alignment: Alignment.topLeft,
                    child: Text(
                      context.l10n.firstMemoryTranscriptPlaceholder,
                      style: OmiType.body.copyWith(color: OmiColors.textTertiary, height: 1.45),
                    ),
                  ),
                );
              }
              return Semantics(
                liveRegion: true,
                label: value,
                child: ExcludeSemantics(
                  child: SizedBox(
                    height: 96,
                    width: double.infinity,
                    child: ShaderMask(
                      shaderCallback: (rect) => const LinearGradient(
                        begin: Alignment.topCenter,
                        end: Alignment.bottomCenter,
                        colors: [Colors.transparent, Colors.white, Colors.white],
                        stops: [0, 0.4, 1],
                      ).createShader(rect),
                      blendMode: BlendMode.dstIn,
                      child: Align(
                        alignment: Alignment.bottomLeft,
                        child: SingleChildScrollView(
                          reverse: true,
                          physics: const NeverScrollableScrollPhysics(),
                          child: Text(value, style: OmiType.body.copyWith(height: 1.45)),
                        ),
                      ),
                    ),
                  ),
                ),
              );
            },
          ),
        ],
      ),
    );
  }
}

/// Five bars that move with how loud the audio coming in is.
class _SoundMeter extends StatelessWidget {
  const _SoundMeter({required this.level, required this.live});

  final ValueListenable<double> level;
  final bool live;

  static const _shape = [0.45, 0.8, 1.0, 0.7, 0.4];

  @override
  Widget build(BuildContext context) {
    return ExcludeSemantics(
      child: ValueListenableBuilder<double>(
        valueListenable: level,
        builder: (context, value, _) {
          final loud = live ? value.clamp(0.0, 1.0) : 0.0;
          return Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              for (final weight in _shape)
                AnimatedContainer(
                  duration: OmiMotion.of(context).quick,
                  margin: const EdgeInsets.symmetric(horizontal: 1),
                  width: 3,
                  height: 4 + 12 * loud * weight,
                  decoration: BoxDecoration(
                    color: live ? OmiColors.success : OmiColors.textDisabled,
                    borderRadius: OmiRadius.pillAll,
                  ),
                ),
            ],
          );
        },
      ),
    );
  }
}

/// "Keep talking…" filling toward a good sample, then a check mark and "Got your voice".
class _VoiceProgress extends StatelessWidget {
  const _VoiceProgress({required this.progress});

  final ValueListenable<double> progress;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return ValueListenableBuilder<double>(
      valueListenable: progress,
      builder: (context, value, _) {
        final done = value >= 1;
        final label = done ? l10n.firstMemoryGotYourVoice : l10n.firstMemoryKeepTalking;
        return Semantics(
          key: const Key('first_memory_voice_progress'),
          label: label,
          liveRegion: done,
          value: '${(value * 100).round()}%',
          child: ExcludeSemantics(
            child: LayoutBuilder(
              builder: (context, constraints) {
                final reserved = OmiSpacing.sm + (done ? 20.0 + OmiSpacing.xxs : 0.0) + 36.0;
                final maxLabelWidth = (constraints.maxWidth - reserved).clamp(0.0, constraints.maxWidth);
                return Row(
                  children: [
                    Expanded(
                      child: ClipRRect(
                        borderRadius: OmiRadius.pillAll,
                        child: LinearProgressIndicator(
                          value: value,
                          minHeight: 4,
                          backgroundColor: OmiColors.surface2,
                          color: OmiColors.success,
                        ),
                      ),
                    ),
                    const SizedBox(width: OmiSpacing.sm),
                    if (done) ...[
                      Icon(Icons.check_circle_rounded, size: 16, color: OmiColors.success),
                      const SizedBox(width: OmiSpacing.xxs),
                    ],
                    ConstrainedBox(
                      constraints: BoxConstraints(maxWidth: maxLabelWidth),
                      child: Text(
                        label,
                        style: OmiType.caption.copyWith(color: done ? OmiColors.success : OmiColors.textSecondary),
                      ),
                    ),
                  ],
                );
              },
            ),
          ),
        );
      },
    );
  }
}

class _Notice extends StatelessWidget {
  const _Notice({super.key, required this.text});

  final String text;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(OmiSpacing.md),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
      child: Text(text, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
    );
  }
}
