// Onboarding's "Give your AI a memory" step: example notifications from AI apps arrive in a live
// stack, over a grid of those apps. Tapping one opens its setup in Connect an Agent.

import 'dart:async';
import 'dart:math';

import 'package:flutter/material.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_page.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// One tile on the step: an app or agent, or Other.
class AiToolChoice {
  const AiToolChoice._(this.id, this.start);

  /// Stable key part for tests.
  final String id;

  /// The setup Connect an Agent opens on arrival; null opens the full list (Other).
  final ConnectAgentStart? start;

  static const chatGpt = AiToolChoice._('chatgpt', ConnectAgentStart.chatGpt);
  static const claude = AiToolChoice._('claude', ConnectAgentStart.claude);
  static const muse = AiToolChoice._('muse', ConnectAgentStart.muse);
  static const grokBot = AiToolChoice._('grok_bot', ConnectAgentStart.grokBot);
  static const instinct = AiToolChoice._('instinct', ConnectAgentStart.instinct);
  static const hermes = AiToolChoice._('hermes', ConnectAgentStart.hermes);
  static const openClaw = AiToolChoice._('openclaw', ConnectAgentStart.openClaw);
  static const other = AiToolChoice._('other', null);

  static const all = [chatGpt, claude, muse, grokBot, instinct, hermes, openClaw, other];

  /// The apps that send the example notifications: every tile but Other.
  static const senders = [chatGpt, claude, muse, grokBot, instinct, hermes, openClaw];

  String label(AppLocalizations l10n) => switch (start) {
        ConnectAgentStart.chatGpt => chatGptBrandName,
        ConnectAgentStart.claude => claudeBrandName,
        ConnectAgentStart.muse => museBrandName,
        final start? => start.agent!.brandName,
        null => l10n.onboardingAiToolsOther,
      };

  String? get logo => switch (start) {
        ConnectAgentStart.chatGpt => AgentLogos.chatGpt,
        ConnectAgentStart.claude => AgentLogos.claude,
        ConnectAgentStart.muse => AgentLogos.muse,
        final start? => AgentLogos.forAgent(KeyAgent.listed(start.agent!)),
        null => null,
      };
}

/// Onboarding's AI step. Example notifications from the apps in the grid arrive one after another
/// in a stack, at an uneven pace, so the person sees what a connected AI does before choosing one.
/// Tapping an app opens its setup in Connect an Agent right away (which records the answer for
/// Home's agent row); Other opens the full list. When Connect an Agent closes, onboarding moves on.
///
/// "I don't use AI tools" keeps Home's agent card away. Skip records nothing and defers the card.
class AiToolsStep extends StatefulWidget {
  const AiToolsStep({super.key, required this.goNext, this.gate, this.service, this.random});

  final VoidCallback goNext;

  /// Test seam; defaults to [AgentCardGate.instance].
  final AgentCardGate? gate;

  /// Test seam for Connect an Agent; production uses the live API.
  final AgentConnectService? service;

  /// Test seam for the order and pace of the examples.
  final Random? random;

  @override
  State<AiToolsStep> createState() => _AiToolsStepState();
}

class _AiToolsStepState extends State<AiToolsStep> {
  bool _busy = false;

  /// The tile the button connects, in the omi.me look: tapping a tile chooses it there.
  AiToolChoice _choice = AiToolChoice.claude;

  /// The app whose example is on top, so its tile can wear a ring.
  final _sender = ValueNotifier<AiToolChoice?>(null);

  AgentCardGate get _gate => widget.gate ?? AgentCardGate.instance;

  @override
  void dispose() {
    _sender.dispose();
    super.dispose();
  }

  void _continue() {
    _gate.deferAfterOnboarding();
    widget.goNext();
  }

  Future<void> _pick(AiToolChoice choice) async {
    if (_busy) return;
    OmiHaptics.selection();
    setState(() => _busy = true);
    try {
      await routeToPage(
        context,
        ConnectAgentPage(
          surface: AgentConnectOptionTappedSurface.onboarding,
          service: widget.service,
          start: choice.start,
        ),
      );
      if (mounted) {
        _gate.refresh();
        _continue();
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _noAi() {
    if (_busy) return;
    OmiHaptics.selection();
    _gate.saveAiTools({AiTool.none});
    const TypedEvents().emit(const OnboardingAiToolsAnswered(
      chatgpt: false,
      claude: false,
      codingAgents: false,
      personalAgents: false,
      other: false,
      none: true,
    ));
    widget.goNext();
  }

  void _skip() {
    if (_busy) return;
    OmiHaptics.selection();
    _continue();
  }

  Widget _freshPage(BuildContext context) {
    final l10n = context.l10n;
    Widget tile(AiToolChoice choice) => _FreshToolTile(
          key: ValueKey('ai_tools_${choice.id}'),
          choice: choice,
          label: choice.label(l10n),
          selected: choice == _choice,
          onTap: () {
            OmiHaptics.selection();
            setState(() => _choice = choice);
          },
        );
    const perRow = 4;
    return OmiFreshPage(
      aura: OmiAura.top,
      content: [
        OmiFreshHead(kicker: l10n.freshKickerAiTools, title: l10n.freshAiToolsTitle),
        const SizedBox(height: OmiSpacing.xl),
        AgentExampleStack(random: widget.random),
        const SizedBox(height: OmiSpacing.lg),
        for (var row = 0; row < AiToolChoice.all.length; row += perRow) ...[
          if (row > 0) const SizedBox(height: 22),
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [for (final choice in AiToolChoice.all.skip(row).take(perRow)) Expanded(child: tile(choice))],
          ),
        ],
        const SizedBox(height: OmiSpacing.lg),
      ],
      footer: [
        OmiButton(
          key: const Key('ai_tools_connect'),
          label: _choice == AiToolChoice.other ? l10n.continueButton : l10n.freshAiToolsConnect(_choice.label(l10n)),
          expand: true,
          maxLines: null,
          onPressed: _busy ? null : () => _pick(_choice),
        ),
        const SizedBox(height: 6),
        OmiButton.tertiary(
          key: const Key('ai_tools_none'),
          label: l10n.onboardingAiToolsNone,
          expand: true,
          maxLines: null,
          onPressed: _busy ? null : _noAi,
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    if (OmiFreshScope.of(context)) return _freshPage(context);
    final l10n = context.l10n;
    final labelStyle = OmiType.callout
        .copyWith(fontWeight: FontWeight.w600, fontFamily: Theme.of(context).textTheme.labelLarge?.fontFamily);
    final tiles = [
      for (final choice in AiToolChoice.all)
        _ToolTile(
          key: ValueKey('ai_tools_${choice.id}'),
          choice: choice,
          label: choice.label(l10n),
          sender: _sender,
          onTap: _busy ? null : () => _pick(choice),
        ),
    ];
    const perRow = 4;
    return OnboardingStep(
      card: OnboardingCard(
        padding: const EdgeInsets.fromLTRB(OmiSpacing.xl, OmiSpacing.xl, OmiSpacing.xl, OmiSpacing.xs),
        crossAxisAlignment: CrossAxisAlignment.stretch,
        content: [
          Semantics(
            header: true,
            child: Text(l10n.onboardingAiToolsMemoryTitle, style: OmiType.title1, textAlign: TextAlign.center),
          ),
          const SizedBox(height: OmiSpacing.md),
          AgentExampleStack(random: widget.random, onShow: (sender, _) => _sender.value = sender),
          const SizedBox(height: OmiSpacing.sm),
          for (var row = 0; row < tiles.length; row += perRow) ...[
            if (row > 0) const SizedBox(height: OmiSpacing.sm),
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [for (final tile in tiles.skip(row).take(perRow)) Expanded(child: tile)],
            ),
          ],
          const SizedBox(height: OmiSpacing.lg),
        ],
        footer: [
          OmiButton(
            key: const Key('ai_tools_none'),
            variant: OmiButtonVariant.secondary,
            labelStyle: labelStyle,
            label: l10n.onboardingAiToolsNone,
            expand: true,
            onPressed: _busy ? null : _noAi,
          ),
          OmiButton(
            key: const Key('ai_tools_skip'),
            variant: OmiButtonVariant.tertiary,
            labelStyle: labelStyle,
            label: l10n.skip,
            expand: true,
            onPressed: _busy ? null : _skip,
          ),
        ],
      ),
    );
  }
}

/// The example notifications, in reading order. Any app in the grid may send any of them.
List<String> agentExamples(AppLocalizations l10n) => [
      l10n.onboardingAgentExample1,
      l10n.onboardingAgentExample2,
      l10n.onboardingAgentExample3,
      l10n.onboardingAgentExample4,
      l10n.onboardingAgentExample5,
      l10n.onboardingAgentExample6,
      l10n.onboardingAgentExample7,
      l10n.onboardingAgentExample8,
      l10n.onboardingAgentExample9,
      l10n.onboardingAgentExample10,
      l10n.onboardingAgentExample11,
      l10n.onboardingAgentExample12,
      l10n.onboardingAgentExample13,
      l10n.onboardingAgentExample14,
      l10n.onboardingAgentExample15,
      l10n.onboardingAgentExample16,
      l10n.onboardingAgentExample17,
      l10n.onboardingAgentExample18,
      l10n.onboardingAgentExample19,
      l10n.onboardingAgentExample20,
      l10n.onboardingAgentExample21,
      l10n.onboardingAgentExample22,
      l10n.onboardingAgentExample23,
      l10n.onboardingAgentExample24,
      l10n.onboardingAgentExample25,
      l10n.onboardingAgentExample26,
      l10n.onboardingAgentExample27,
      l10n.onboardingAgentExample28,
      l10n.onboardingAgentExample29,
      l10n.onboardingAgentExample30,
      l10n.onboardingAgentExample31,
      l10n.onboardingAgentExample32,
      l10n.onboardingAgentExample33,
      l10n.onboardingAgentExample34,
      l10n.onboardingAgentExample35,
      l10n.onboardingAgentExample36,
      l10n.onboardingAgentExample37,
      l10n.onboardingAgentExample38,
      l10n.onboardingAgentExample39,
      l10n.onboardingAgentExample40,
      l10n.onboardingAgentExample41,
      l10n.onboardingAgentExample42,
      l10n.onboardingAgentExample43,
      l10n.onboardingAgentExample44,
      l10n.onboardingAgentExample45,
      l10n.onboardingAgentExample46,
      l10n.onboardingAgentExample47,
    ];

/// The shortest and longest wait before the next example arrives. Waits lean short, with the odd
/// longer pause, so the stack feels like a real day rather than a metronome.
const agentExampleMinGap = Duration(milliseconds: 1100);
const agentExampleMaxGap = Duration(milliseconds: 2500);

/// A stack of example notifications. A new one drops in on top; older ones slide back behind it
/// and fade, like a phone's notification stack. Lines come from a shuffled bag, so every line shows
/// once before any repeats and a second pass reads differently; the sender is never one of the
/// last two. The stack holds still on one example under Reduce Motion or a screen reader, and
/// whenever the step is covered (Connect an Agent open).
class AgentExampleStack extends StatefulWidget {
  const AgentExampleStack({super.key, this.random, this.onShow});

  final Random? random;

  /// Called with each example as it lands on top: who sent it and which line (an index into
  /// [agentExamples]).
  final void Function(AiToolChoice sender, int line)? onShow;

  @override
  State<AgentExampleStack> createState() => _AgentExampleStackState();
}

class _Example {
  _Example(this.id, this.sender, this.line, {required this.animateIn});

  final int id;
  final AiToolChoice sender;
  final int line;
  final bool animateIn;
}

class _AgentExampleStackState extends State<AgentExampleStack> {
  /// Cards kept: the top one, two peeking behind it, and one fading out.
  static const _kept = 4;

  late final Random _random = widget.random ?? Random();
  final List<_Example> _cards = []; // Newest first.
  final List<int> _bag = [];
  final List<AiToolChoice> _recentSenders = [];
  Timer? _timer;
  int _nextId = 0;
  int? _lastLine;
  int _lineCount = 0;
  bool _running = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _lineCount = agentExamples(context.l10n).length;
    if (_cards.isEmpty) _push(animateIn: false);
    final media = MediaQuery.of(context);
    _setRunning(TickerMode.valuesOf(context).enabled && !media.disableAnimations && !media.accessibleNavigation);
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  void _setRunning(bool running) {
    if (running == _running) return;
    _running = running;
    _timer?.cancel();
    if (running) _schedule();
  }

  void _schedule() {
    final span = agentExampleMaxGap - agentExampleMinGap;
    final wait = agentExampleMinGap + span * pow(_random.nextDouble(), 1.8).toDouble();
    _timer = Timer(wait, () {
      if (!mounted || !_running) return;
      setState(() => _push(animateIn: true));
      _schedule();
    });
  }

  int _nextLine() {
    if (_bag.isEmpty) {
      _bag.addAll(List.generate(_lineCount, (i) => i)..shuffle(_random));
      // A new pass never opens with the line that just closed the last one.
      if (_bag.length > 1 && _bag.last == _lastLine) _bag.insert(0, _bag.removeLast());
    }
    return _lastLine = _bag.removeLast();
  }

  AiToolChoice _nextSender() {
    final pool = AiToolChoice.senders.where((s) => !_recentSenders.contains(s)).toList();
    final sender = pool[_random.nextInt(pool.length)];
    _recentSenders.insert(0, sender);
    if (_recentSenders.length > 2) _recentSenders.removeLast();
    return sender;
  }

  void _push({required bool animateIn}) {
    final card = _Example(_nextId++, _nextSender(), _nextLine(), animateIn: animateIn);
    _cards.insert(0, card);
    if (_cards.length > _kept) _cards.removeLast();
    widget.onShow?.call(card.sender, card.line);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final lines = agentExamples(l10n);
    final scaler = MediaQuery.textScalerOf(context);
    // Measure with the styles the Text widgets will resolve to (the theme's font and line height).
    final base = DefaultTextStyle.of(context).style;
    final nameStyle = base.merge(OmiType.footnote.copyWith(fontWeight: FontWeight.w600));
    final lineStyle = base.merge(OmiType.subhead);
    // Every card is two body lines tall, whatever its text, so the grid below never jumps.
    double height(String text, TextStyle style) =>
        (TextPainter(text: TextSpan(text: text, style: style), textDirection: TextDirection.ltr, textScaler: scaler)
              ..layout())
            .height;
    // Measure a line of real localized text as well as Latin: scripts drawn in a fallback face
    // (Devanagari, Arabic, Thai) set taller lines than the Latin sample.
    final lineHeight = height('A${lines.take(3).join()}', lineStyle);
    final cardHeight =
        OmiSpacing.sm * 2 + max(_kLogo, height('A', nameStyle)) + OmiSpacing.xxs + (lineHeight * 2).ceilToDouble();
    final top = _cards.first;
    return Semantics(
      container: true,
      label: '${top.sender.label(l10n)}: ${lines[top.line]}',
      child: ExcludeSemantics(
        child: SizedBox(
          height: cardHeight + _kPeek,
          child: Stack(
            clipBehavior: Clip.none,
            children: [
              for (var i = _cards.length - 1; i >= 0; i--)
                Positioned(
                  key: ValueKey(_cards[i].id),
                  top: 0,
                  left: 0,
                  right: 0,
                  height: cardHeight,
                  child: _StackedNotification(
                    position: i,
                    animateIn: _cards[i].animateIn,
                    name: _cards[i].sender.label(l10n),
                    logo: _cards[i].sender.logo,
                    line: lines[_cards[i].line],
                    nameStyle: nameStyle,
                    lineStyle: lineStyle,
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

const double _kLogo = 20;

/// How far the cards behind the top one show below it.
const double _kPeek = 22;

/// One card in the stack at [position] (0 is on top). A card that [animateIn] drops in from above.
class _StackedNotification extends StatefulWidget {
  const _StackedNotification({
    required this.position,
    required this.animateIn,
    required this.name,
    required this.logo,
    required this.line,
    required this.nameStyle,
    required this.lineStyle,
  });

  final int position;
  final bool animateIn;
  final String name;
  final String? logo;
  final String line;
  final TextStyle nameStyle;
  final TextStyle lineStyle;

  @override
  State<_StackedNotification> createState() => _StackedNotificationState();
}

class _StackedNotificationState extends State<_StackedNotification> {
  /// A slight overshoot, so a card settles like it has weight.
  static const _settle = Cubic(0.22, 1.18, 0.36, 1);
  static const _move = Duration(milliseconds: 560);
  static const _fade = Duration(milliseconds: 380);

  late bool _entered = !widget.animateIn;

  @override
  void initState() {
    super.initState();
    if (!_entered) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) setState(() => _entered = true);
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final reduce = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    final position = _entered ? widget.position : -1;
    final (dy, scale, opacity) = switch (position) {
      -1 => (-34.0, 1.03, 0.0),
      0 => (0.0, 1.0, 1.0),
      1 => (11.0, 0.94, 0.9),
      2 => (21.0, 0.88, 0.6),
      _ => (28.0, 0.82, 0.0),
    };
    return AnimatedOpacity(
      opacity: opacity,
      duration: reduce ? Duration.zero : _fade,
      curve: Curves.easeOut,
      child: AnimatedContainer(
        duration: reduce ? Duration.zero : _move,
        curve: _settle,
        transformAlignment: Alignment.bottomCenter,
        transform: Matrix4.translationValues(0, dy, 0)..multiply(Matrix4.diagonal3Values(scale, scale, 1)),
        // Only the transform animates; the overshoot curve must not extrapolate the shadow.
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.sm),
          decoration: BoxDecoration(
            color: OmiColors.surface1,
            borderRadius: OmiRadius.lgAll,
            boxShadow: [
              BoxShadow(color: Colors.black.withValues(alpha: 0.08), blurRadius: 16, offset: const Offset(0, 4))
            ],
          ),
          // Cards behind the top one are blank, so only the newest example reads.
          child: AnimatedOpacity(
            opacity: position <= 0 ? 1 : 0,
            duration: reduce ? Duration.zero : OmiMotion.standardDuration,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(children: [
                  AgentLogo(widget.logo, size: _kLogo),
                  const SizedBox(width: OmiSpacing.xs),
                  Expanded(child: Text(widget.name, style: widget.nameStyle, maxLines: 1)),
                ]),
                const SizedBox(height: OmiSpacing.xxs),
                Text(widget.line, style: widget.lineStyle, maxLines: 2, overflow: TextOverflow.ellipsis),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// An app icon with its name under it. The app whose example is on top wears a ring.
class _ToolTile extends StatelessWidget {
  const _ToolTile({super.key, required this.choice, required this.label, required this.sender, required this.onTap});

  final AiToolChoice choice;
  final String label;
  final ValueNotifier<AiToolChoice?> sender;
  final VoidCallback? onTap;

  static const double _size = 52;

  @override
  Widget build(BuildContext context) {
    final duration = OmiMotion.of(context).standard;
    return Semantics(
      button: true,
      enabled: onTap != null,
      label: label,
      onTap: onTap,
      excludeSemantics: true,
      child: InkWell(
        onTap: onTap,
        borderRadius: OmiRadius.lgAll,
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xxs),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              ValueListenableBuilder<AiToolChoice?>(
                valueListenable: sender,
                builder: (context, value, child) {
                  final lit = value == choice;
                  return AnimatedScale(
                    scale: lit ? 1.04 : 1,
                    duration: duration,
                    child: AnimatedContainer(
                      duration: duration,
                      padding: const EdgeInsets.all(2.5),
                      decoration: BoxDecoration(
                        borderRadius: BorderRadius.circular(_size * 0.225 + 5),
                        border: Border.all(color: lit ? OmiColors.textPrimary : Colors.transparent, width: 2.5),
                      ),
                      child: child,
                    ),
                  );
                },
                child: AgentLogo(choice.logo, size: _size, icon: Icons.more_horiz),
              ),
              const SizedBox(height: OmiSpacing.xxs),
              Text(
                label,
                style: OmiType.footnote.copyWith(fontWeight: FontWeight.w600),
                textAlign: TextAlign.center,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// An app icon with its name under it; the chosen one wears a blue ring.
class _FreshToolTile extends StatelessWidget {
  const _FreshToolTile(
      {super.key, required this.choice, required this.label, required this.selected, required this.onTap});

  final AiToolChoice choice;
  final String label;
  final bool selected;
  final VoidCallback onTap;

  static const double _size = 58;

  @override
  Widget build(BuildContext context) => Semantics(
        button: true,
        selected: selected,
        label: label,
        onTap: onTap,
        excludeSemantics: true,
        child: InkWell(
          onTap: onTap,
          borderRadius: OmiRadius.lgAll,
          child: Column(
            children: [
              AnimatedContainer(
                duration: OmiMotion.of(context).quick,
                padding: const EdgeInsets.all(3),
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(_size * 0.225 + 5),
                  border: Border.all(color: selected ? OmiFresh.blue : Colors.transparent, width: 2.5),
                ),
                child: choice.logo == null
                    ? const OmiFreshCard(
                        radius: _size * 0.225,
                        child: SizedBox.square(dimension: _size, child: Center(child: OmiFreshIcon('plus', size: 24))),
                      )
                    : AgentLogo(choice.logo, size: _size),
              ),
              const SizedBox(height: 6),
              Text(
                label,
                style: OmiFresh.label.copyWith(fontWeight: FontWeight.w500),
                textAlign: TextAlign.center,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
            ],
          ),
        ),
      );
}
