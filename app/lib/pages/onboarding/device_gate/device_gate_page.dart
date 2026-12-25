import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';

/// What connect-first onboarding ([DeviceGateFlow]) puts on a connect screen it shares with today's
/// onboarding or with Home.
@immutable
class DeviceGate {
  const DeviceGate({required this.exitLabel, required this.onExit, required this.menu});

  /// The way off the screen without an Omi: "Don't have your Omi yet?", which opens the waiting room,
  /// or "Not Now" for a reader who may go on without one.
  final String exitLabel;
  final VoidCallback onExit;

  /// The account menu ([DeviceGateMenu]).
  final Widget menu;
}

/// The page connect-first onboarding shows its connect screens on (turn on Omi, Apple's picker, the
/// waiting room): back and the account menu in one row at the top, the picture, the words, and the
/// buttons pinned at the bottom.
///
/// The picture is centred in the free space. With [header] it follows those words instead: Apple's
/// window covers the lower half of the screen, so what to do stays readable above it. With
/// [heroFromTop] it starts right under the status bar, behind the top row.
/// Everything scrolls when it does not fit; at the accessibility text sizes the buttons scroll too, so
/// every line stays reachable on a small phone.
class DeviceGatePage extends StatelessWidget {
  const DeviceGatePage({
    super.key,
    required this.hero,
    required this.content,
    required this.footer,
    this.header = const [],
    this.heroFromTop = false,
    this.onBack,
    this.backKey,
    this.menu,
  });

  final Widget hero;
  final bool heroFromTop;

  /// Words above [hero].
  final List<Widget> header;

  /// Words above the buttons.
  final List<Widget> content;
  final List<Widget> footer;

  /// Back to the screen before; no back button without it.
  final VoidCallback? onBack;
  final Key? backKey;

  /// The account menu ([DeviceGateMenu]).
  final Widget? menu;

  @override
  Widget build(BuildContext context) {
    final insets = MediaQuery.paddingOf(context);
    final textScale = MediaQuery.textScalerOf(context).scale(1);
    final scrollFooter = textScale > 2;
    // Larger words scroll, and would pass under the top row.
    final heroBehindTopRow = heroFromTop && textScale <= 1.3;
    const side = EdgeInsets.symmetric(horizontal: OmiSpacing.xxl);
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      body: Stack(
        children: [
          Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              SizedBox(height: insets.top + (heroBehindTopRow ? 0 : kToolbarHeight)),
              Expanded(
                child: LayoutBuilder(
                  builder: (context, box) => SingleChildScrollView(
                    child: ConstrainedBox(
                      constraints: BoxConstraints(minHeight: box.maxHeight),
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          // Splits the free space around a centred picture.
                          if (header.isEmpty && !heroFromTop) const SizedBox.shrink(),
                          Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              if (header.isNotEmpty)
                                Padding(
                                  padding: side.copyWith(top: OmiSpacing.xs),
                                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: header),
                                ),
                              ExcludeSemantics(child: hero),
                            ],
                          ),
                          Padding(
                            padding: side,
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [...content, if (scrollFooter) ...footer],
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
              if (!scrollFooter)
                Padding(
                  padding: side,
                  child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: footer),
                ),
              SizedBox(height: insets.bottom + OmiSpacing.xs),
            ],
          ),
          if (onBack != null || menu != null)
            Positioned(
              top: insets.top,
              left: OmiSpacing.xs,
              right: OmiSpacing.xs,
              height: kToolbarHeight,
              child: Row(
                children: [
                  if (onBack != null) OmiBackButton(key: backKey, onPressed: onBack),
                  const Spacer(),
                  if (menu != null) menu!,
                ],
              ),
            ),
        ],
      ),
    );
  }
}
