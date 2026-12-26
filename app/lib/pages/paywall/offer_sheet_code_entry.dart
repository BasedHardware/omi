import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/ui/ui.dart';

/// "Have a code?" in the top corner of a post-paywall offer sheet, on its drag-handle row (SCA-9589).
///
/// The Superwall paywall has no code field, so the offer sheet after it is where its readers find one.
/// The handle row belongs to the framework's sheet, outside [child]'s box, so the entry is drawn in
/// the route's overlay and follows [child]'s top corner (open, drag and close animations included).
/// [child] lays out exactly as it would alone: the entry takes no room in the sheet.
class OfferSheetCodeEntry extends StatefulWidget {
  const OfferSheetCodeEntry({super.key, required this.enabled, required this.onRedeemed, required this.child});

  final bool enabled;

  /// A code was redeemed: the reader is Pro now.
  final VoidCallback onRedeemed;

  final Widget child;

  @override
  State<OfferSheetCodeEntry> createState() => _OfferSheetCodeEntryState();
}

class _OfferSheetCodeEntryState extends State<OfferSheetCodeEntry> {
  final _portal = OverlayPortalController();
  final _link = LayerLink();

  /// The framework drag handle's row (kMinInteractiveDimension) and the handle's width.
  static const double _handleRow = 48;
  static const double _handleWidth = 36;

  @override
  void initState() {
    super.initState();
    _portal.show();
  }

  @override
  Widget build(BuildContext context) {
    final rtl = Directionality.of(context) == TextDirection.rtl;
    // Beside the handle, never under it: half the sheet (600 at most), less the handle and the margins.
    final maxWidth = math.max(
        0.0,
        math.min(MediaQuery.sizeOf(context).width, OmiPaneGeometry.readableWidth) / 2 -
            _handleWidth / 2 -
            OmiSpacing.md -
            OmiSpacing.sm);
    return OverlayPortal(
      controller: _portal,
      // Always the same tree, so a gate that flips while the sheet is open keeps the sheet's state.
      overlayChildBuilder: (_) => !widget.enabled
          ? const SizedBox.shrink()
          : Align(
              alignment: Alignment.topLeft,
              child: CompositedTransformFollower(
                link: _link,
                showWhenUnlinked: false,
                targetAnchor: rtl ? Alignment.topLeft : Alignment.topRight,
                followerAnchor: rtl ? Alignment.bottomLeft : Alignment.bottomRight,
                // Centred on the handle row above the content: 44pt tap target in its 48pt row.
                offset: const Offset(0, -(_handleRow - 44) / 2),
                child: ConstrainedBox(
                  constraints: BoxConstraints(maxWidth: maxWidth, maxHeight: 44),
                  // One short line at any text size, so it never reaches the title or above the sheet.
                  child: MediaQuery.withClampedTextScaling(
                    maxScaleFactor: 1.3,
                    child: DefaultTextStyle.merge(
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      child: PrepaidCodeEntry(
                        style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                        onRedeemed: () {
                          if (mounted) widget.onRedeemed();
                        },
                      ),
                    ),
                  ),
                ),
              ),
            ),
      child: CompositedTransformTarget(link: _link, child: widget.child),
    );
  }
}
