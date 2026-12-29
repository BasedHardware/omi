import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/shimmer_with_timeout.dart';

/// One agent or app in Integrations: its logo and name, then what a tap does ([action]) or how it stands
/// ([value]). The whole row is the tap target; the grey label only names the action.
class IntegrationRow extends StatelessWidget {
  const IntegrationRow({
    super.key,
    this.leading,
    required this.title,
    this.action,
    this.value,
    this.detail,
    this.detailColor,
    this.isLoading = false,
    this.onTap,
  });

  /// 32pt logo.
  final Widget? leading;
  final String title;

  /// "Connect", for a row that is not connected or no longer works.
  final String? action;

  /// "Connected", for a row that needs nothing.
  final String? value;

  /// One more line under the name, after a dot in [detailColor] when that is given.
  final String? detail;
  final Color? detailColor;

  /// Whether [action] and [value] are not known yet.
  final bool isLoading;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final action = this.action;
    return OmiSettingsRow(
      leading: leading,
      title: title,
      subtitle: detail,
      subtitleLeading: detailColor == null ? null : OmiStatusDot(detailColor!),
      value: isLoading ? null : value,
      trailing: isLoading
          ? const _ActionPlaceholder()
          : action == null
              ? null
              : _ActionLabel(action),
      onTap: isLoading ? null : onTap,
    );
  }
}

const _labelHeight = 34.0;

/// Rounded like the look's buttons.
BorderRadius get _labelRadius => OmiColors.isFresh ? OmiRadius.pillAll : OmiRadius.mdAll;

class _ActionLabel extends StatelessWidget {
  const _ActionLabel(this.label);

  final String label;

  @override
  Widget build(BuildContext context) {
    return Container(
      constraints: const BoxConstraints(minHeight: _labelHeight),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: OmiSpacing.xxs),
      decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: _labelRadius),
      child: Center(
        widthFactor: 1,
        heightFactor: 1,
        child: Text(label, style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600)),
      ),
    );
  }
}

class _ActionPlaceholder extends StatelessWidget {
  const _ActionPlaceholder();

  @override
  Widget build(BuildContext context) {
    return ShimmerWithTimeout(
      baseColor: OmiColors.surface2,
      highlightColor: OmiColors.surface3,
      child: Container(
        width: 78,
        height: _labelHeight,
        decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: _labelRadius),
      ),
    );
  }
}
