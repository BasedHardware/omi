import 'package:flutter/material.dart';

import 'package:omi/ui/components/omi_action_row.dart';
import 'package:omi/ui/components/omi_button.dart';
import 'package:omi/ui/omi_tokens.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// A quiet line above incomplete results: one kind failed to load; retry runs the search again.
class OmiPartialNotice extends StatelessWidget {
  const OmiPartialNotice({super.key, required this.onRetry, this.message});

  final VoidCallback onRetry;

  /// What did not load; defaults to the search copy.
  final String? message;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Semantics(
      liveRegion: true,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.md, 0),
        child: OmiActionRow(
          leading: Padding(
            padding: const EdgeInsetsDirectional.only(end: OmiSpacing.xs),
            child: Icon(Icons.error_outline_rounded, size: 16, color: OmiColors.textTertiary),
          ),
          action: OmiButton.secondary(
            key: const ValueKey('search_partial_retry'),
            label: l10n.tryAgain,
            size: OmiButtonSize.compact,
            onPressed: onRetry,
          ),
          child: Text(
            message ?? l10n.searchPartialFailure,
            style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
          ),
        ),
      ),
    );
  }
}
