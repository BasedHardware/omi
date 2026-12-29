import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/providers/message_provider.dart';
import 'package:omi/services/chat_video_sampler.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

// Pieces of the chat composer that carry no page state. The text field and the Send button stay
// in `chat/page.dart`: they are the catalogued controls (omi.chat.input / omi.chat.send).

/// The soft shadow that lifts the composer card off the transcript.
List<BoxShadow> get kChatComposerShadow => !OmiColors.isLight
    ? const [
        BoxShadow(color: Color.fromRGBO(0, 0, 0, 0.65), blurRadius: 60, spreadRadius: 14, offset: Offset(0, -16)),
        BoxShadow(color: Color.fromRGBO(0, 0, 0, 0.45), blurRadius: 32, spreadRadius: 6, offset: Offset(0, -8)),
        BoxShadow(color: Color.fromRGBO(0, 0, 0, 0.25), blurRadius: 10, offset: Offset(0, 2)),
      ]
    : const [BoxShadow(color: Color.fromRGBO(0, 0, 0, 0.08), blurRadius: 16, offset: Offset(0, -4))];

/// The quiet round button at the composer card's leading edge: Attach (idle) or Discard (recording),
/// a 36 pt circle in a 44 pt target.
///
/// Labelled for screen readers and long-press; [onPressed] null draws it disabled.
class ChatComposerSideButton extends StatelessWidget {
  const ChatComposerSideButton({super.key, required this.icon, required this.label, required this.onPressed});

  final Widget icon;
  final String label;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    final enabled = onPressed != null;
    return Tooltip(
      message: label,
      excludeFromSemantics: true,
      child: Semantics(
        button: true,
        enabled: enabled,
        label: label,
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: onPressed,
          child: SizedBox.square(
            dimension: kOmiMinTapTarget,
            child: Center(
              child: Container(
                height: 36,
                width: 36,
                decoration: BoxDecoration(color: OmiColors.surface2, shape: BoxShape.circle),
                child: Center(
                  child: ExcludeSemantics(
                    child: IconTheme.merge(
                      data: IconThemeData(color: enabled ? OmiColors.textSecondary : OmiColors.textDisabled, size: 16),
                      child: icon,
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// A small chip in the composer, one tap wide: who answers in a chat with an app, or the connected agent.
class ChatComposerChip extends StatelessWidget {
  const ChatComposerChip({
    super.key,
    required this.leading,
    required this.label,
    required this.onPressed,
    this.semanticsLabel,
    this.opensList = false,
  });

  final Widget leading;
  final String label;
  final VoidCallback onPressed;

  /// Says what [label] is a value of, for a chip that only shows the value.
  final String? semanticsLabel;

  /// Shows the arrow of a chip that lists choices.
  final bool opensList;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: semanticsLabel ?? label,
      value: semanticsLabel == null ? null : label,
      excludeSemantics: true,
      onTap: onPressed,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onPressed,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: kOmiMinTapTarget),
          child: Center(
            widthFactor: 1,
            child: Container(
              padding: const EdgeInsets.fromLTRB(4, 4, 10, 4),
              decoration: BoxDecoration(
                color: OmiColors.surface2,
                borderRadius: OmiRadius.pillAll,
                border: Border.all(color: OmiColors.border),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  SizedBox(height: 20, child: Center(widthFactor: 1, child: leading)),
                  const SizedBox(width: 6),
                  Flexible(
                    child: Text(
                      label,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: OmiType.footnote.copyWith(fontWeight: FontWeight.w500),
                    ),
                  ),
                  if (opensList) ...[
                    const SizedBox(width: 2),
                    Icon(Icons.keyboard_arrow_down_rounded, size: 16, color: OmiColors.textTertiary),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The round 38 pt button at the composer card's trailing edge (mic, send), in a 44 pt target.
///
/// A disabled button is visibly disabled: a dark fill and a dimmed glyph instead of the white
/// "ready" fill. The glyph is a widget (FontAwesome `arrowUp` / `microphone`, like the side
/// button's `plus`), 16 pt and tinted through [IconTheme].
class ChatComposerRoundButton extends StatelessWidget {
  const ChatComposerRoundButton({
    super.key,
    required this.icon,
    required this.label,
    required this.onPressed,
    this.buttonKey,
  });

  final Widget icon;
  final String label;
  final VoidCallback? onPressed;

  /// Key for the tappable widget itself (automation addresses it).
  final Key? buttonKey;

  @override
  Widget build(BuildContext context) {
    final enabled = onPressed != null;
    return Tooltip(
      message: label,
      excludeFromSemantics: true,
      child: Semantics(
        button: true,
        enabled: enabled,
        label: label,
        child: GestureDetector(
          key: buttonKey,
          behavior: HitTestBehavior.opaque,
          onTap: onPressed,
          child: SizedBox.square(
            dimension: kOmiMinTapTarget,
            child: Center(
              child: AnimatedContainer(
                duration: OmiMotion.of(context).quick,
                height: 38,
                width: 38,
                decoration: BoxDecoration(
                  color: enabled ? OmiColors.accent : OmiColors.surface3,
                  shape: BoxShape.circle,
                ),
                child: ExcludeSemantics(
                  child: IconTheme.merge(
                    data: IconThemeData(size: 16, color: enabled ? OmiColors.onAccent : OmiColors.textDisabled),
                    child: Center(child: icon),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// Thumbnails of the files picked for the next message, each with a labelled remove control and
/// a spinner while it uploads.
class ChatSelectedFilesStrip extends StatelessWidget {
  const ChatSelectedFilesStrip({super.key});

  @override
  Widget build(BuildContext context) {
    return Consumer<MessageProvider>(
      builder: (context, provider, child) {
        if (provider.selectedFiles.isEmpty) return const SizedBox.shrink();
        return Container(
          margin: const EdgeInsets.only(top: OmiSpacing.md, bottom: OmiSpacing.xs),
          // Aligned with the composer card's inner edge.
          padding: const EdgeInsets.only(left: OmiSpacing.md, right: OmiSpacing.xs),
          height: 70,
          child: ListView.builder(
            scrollDirection: Axis.horizontal,
            itemCount: provider.selectedFiles.length,
            itemBuilder: (context, index) {
              final file = provider.selectedFiles[index];
              final isImage = provider.selectedFileTypes[index] == 'image' && !isChatVideo(file.path);
              // A video shows its poster frame once the upload has sampled it.
              final poster = provider.videoPosterFor(file);
              final preview = isImage ? file : poster;
              return Container(
                margin: const EdgeInsets.only(right: OmiSpacing.xs),
                width: 60,
                height: 60,
                decoration: BoxDecoration(
                  color: OmiColors.surface2,
                  borderRadius: OmiRadius.lgAll,
                  image: preview != null
                      ? DecorationImage(image: FileImage(preview), fit: BoxFit.cover, onError: (_, __) {})
                      : null,
                ),
                child: Stack(
                  children: [
                    if (preview == null)
                      Center(
                        child: Icon(
                          provider.selectedFileTypes[index] == 'video' ? Icons.videocam : Icons.insert_drive_file,
                          color: OmiColors.textPrimary,
                          size: 24,
                        ),
                      ),
                    if (provider.isFileUploading(file.path))
                      Container(
                        decoration: BoxDecoration(
                          color: OmiColors.surface0.withValues(alpha: 0.5),
                          borderRadius: OmiRadius.lgAll,
                        ),
                        child: const Center(child: OmiSpinner(size: OmiSpinnerSize.small)),
                      ),
                    Positioned(
                      top: 0,
                      right: 0,
                      child: _RemoveFileButton(onPressed: () => provider.clearSelectedFile(index)),
                    ),
                  ],
                ),
              );
            },
          ),
        );
      },
    );
  }
}

class _RemoveFileButton extends StatelessWidget {
  const _RemoveFileButton({required this.onPressed});

  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) {
    final label = context.l10n.removeAttachment;
    return Tooltip(
      message: label,
      excludeFromSemantics: true,
      child: Semantics(
        button: true,
        label: label,
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: onPressed,
          // The glyph is small so it does not cover the thumbnail; the target is the full 44 pt.
          child: SizedBox.square(
            dimension: kOmiMinTapTarget,
            child: Align(
              alignment: Alignment.topRight,
              child: Container(
                width: 20,
                height: 20,
                margin: const EdgeInsets.all(OmiSpacing.xxs),
                decoration: BoxDecoration(color: OmiColors.accent, shape: BoxShape.circle),
                child: Center(child: FaIcon(FontAwesomeIcons.xmark, size: 10, color: OmiColors.onAccent)),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// A small chip above or inside the composer with a remove control (the conversation scope).
class ChatScopeChip extends StatelessWidget {
  const ChatScopeChip({super.key, required this.label, required this.onRemove});

  final String label;
  final VoidCallback onRemove;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: label,
      hint: MaterialLocalizations.of(context).deleteButtonTooltip,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onRemove,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: kOmiMinTapTarget),
          child: Center(
            widthFactor: 1,
            heightFactor: 1,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: 6),
              decoration: BoxDecoration(
                color: OmiColors.surface2,
                borderRadius: OmiRadius.lgAll,
                border: Border.all(color: OmiColors.textTertiary),
              ),
              child: ExcludeSemantics(
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Flexible(
                      child: Text(
                        label,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: OmiType.footnote.copyWith(fontWeight: FontWeight.w500),
                      ),
                    ),
                    const SizedBox(width: 6),
                    Icon(Icons.close, size: 14, color: OmiColors.textSecondary),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The quoted text the next message asks about ("Ask Omi" on a selection), with a remove control.
class ChatSelectedTextChip extends StatelessWidget {
  const ChatSelectedTextChip({super.key, required this.text, required this.onRemove});

  final String text;
  final VoidCallback onRemove;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: OmiSpacing.xxs, left: 2),
      child: Container(
        decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.lgAll),
        padding: const EdgeInsets.only(left: OmiSpacing.sm),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            ExcludeSemantics(child: Icon(Icons.subdirectory_arrow_right, size: 14, color: OmiColors.textSecondary)),
            const SizedBox(width: OmiSpacing.xs),
            Flexible(
              child: Text(
                text,
                style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, fontWeight: FontWeight.w500),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
            ),
            OmiIconButton(
              icon: const Icon(Icons.close, size: 16),
              label: context.l10n.chatRemoveSelectedText,
              color: OmiColors.textSecondary,
              onPressed: onRemove,
            ),
          ],
        ),
      ),
    );
  }
}
