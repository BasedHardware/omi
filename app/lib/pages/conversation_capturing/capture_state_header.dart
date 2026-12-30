import 'package:flutter/material.dart';

import 'package:omi/pages/conversations/capture_state_labels.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The header shared by the live, processing and saved conversation pages: the circled back
/// button on the leading edge (the same control as the saved page), and the state as a centred
/// title with a status dot (or a spinner while processing). The state is announced when it
/// changes.
class ConversationStateAppBar extends StatelessWidget implements PreferredSizeWidget {
  const ConversationStateAppBar(
      {super.key, required this.state, this.backKey, this.bufferingFor, this.sourceLabel, this.showStatus = true});

  /// What is recording ("Pendant", "Phone mic"), shown after the state: "Listening · Pendant".
  final String? sourceLabel;
  final bool showStatus;

  /// The state, named from the shared table in `capture_state_labels.dart` so the live page, the
  /// processing page and the conversation list's capture card never give one moment two names.
  final CaptureDisplayState state;

  /// How long audio has been buffered offline, for [CaptureDisplayState.bufferingOffline].
  final Duration? bufferingFor;

  /// The status dot: the live mark while audio is being kept (offline and not transcribing still
  /// record), the warning colour only when the pendant's audio is being lost, grey otherwise.
  static Color _dotColor(CaptureDisplayState state) => switch (state) {
        CaptureDisplayState.noAudio => OmiColors.warning,
        CaptureDisplayState.listening ||
        CaptureDisplayState.capturing ||
        CaptureDisplayState.recording ||
        CaptureDisplayState.bufferingOffline ||
        CaptureDisplayState.checkSttKey ||
        CaptureDisplayState.sttAudioRefused ||
        CaptureDisplayState.phoneWarm ||
        CaptureDisplayState.transcriptionUnavailable =>
          OmiColors.live,
        _ => OmiColors.textTertiary,
      };

  /// Key for the back button, for tests.
  final Key? backKey;

  @override
  Size get preferredSize => const Size.fromHeight(kToolbarHeight);

  @override
  Widget build(BuildContext context) {
    final Widget indicator = switch (state) {
      CaptureDisplayState.processing => const OmiSpinner(size: OmiSpinnerSize.small),
      _ => Container(
          width: 8,
          height: 8,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: _dotColor(state),
          ),
        ),
    };
    return AppBar(
      automaticallyImplyLeading: false,
      backgroundColor: OmiColors.surface0,
      centerTitle: true,
      // In the side rail where there is one.
      leading: OmiSideRail.shownIn(context) ? null : Center(child: OmiBackButton.circled(key: backKey)),
      title: !showStatus
          ? Text(sourceLabel ?? '', style: OmiType.headline)
          : Semantics(
              liveRegion: true,
              child: Row(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.center,
                children: [
                  ExcludeSemantics(child: indicator),
                  const SizedBox(width: OmiSpacing.xs),
                  Flexible(
                    child: Text(
                      sourceLabel == null
                          ? captureStateLabel(context.l10n, state, bufferingFor: bufferingFor)
                          : context.l10n.captureStatusWithSource(
                              captureStateLabel(context.l10n, state, bufferingFor: bufferingFor), sourceLabel!),
                      style: sourceLabel == null ? OmiType.headline : OmiType.headline.copyWith(height: 1.15),
                      maxLines: sourceLabel == null ? 1 : 2,
                      overflow: TextOverflow.ellipsis,
                      textAlign: TextAlign.center,
                    ),
                  ),
                ],
              ),
            ),
    );
  }
}
