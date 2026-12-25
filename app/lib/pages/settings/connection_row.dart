import 'package:flutter/material.dart';

import 'package:omi/pages/settings/integration_selection_card.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Whether a service in Settings works right now. Every connection row shows one of these, never a
/// mark of its own.
enum ConnectionStatus {
  connected,

  /// It was connected, and the service no longer accepts the sign-in or permission.
  reconnect,

  /// Signed in, but there is no list or workspace to send tasks to.
  chooseList,

  notConnected;

  /// The one thing that gets the service working, or null when it already works.
  String? action(BuildContext context) => switch (this) {
        connected => null,
        reconnect => context.l10n.reconnect,
        chooseList => context.l10n.chooseAList,
        notConnected => context.l10n.connect,
      };
}

/// The status line of a connection: a dot and a word.
class ConnectionStatusLabel extends StatelessWidget {
  const ConnectionStatusLabel(this.status, {super.key, this.detail});

  final ConnectionStatus status;

  /// Says more than the plain word, such as "Connected as @sam".
  final String? detail;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final (color, word) = switch (status) {
      ConnectionStatus.connected => (OmiColors.success, l10n.connected),
      ConnectionStatus.reconnect || ConnectionStatus.chooseList => (OmiColors.warning, l10n.activityNeedsAttention),
      ConnectionStatus.notConnected => (OmiColors.textTertiary, l10n.deviceLinkNotConnected),
    };
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(width: 7, height: 7, decoration: BoxDecoration(color: color, shape: BoxShape.circle)),
        const SizedBox(width: 6),
        Flexible(child: Text(detail ?? word, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary))),
      ],
    );
  }
}

/// One service on an integrations page: logo, name, status and what a tap does. The whole row is the
/// button, announced with its status and action.
class ConnectionRow extends StatelessWidget {
  const ConnectionRow({
    super.key,
    required this.leading,
    required this.title,
    this.status,
    this.trailing,
    this.selected,
    this.enabled = true,
    this.onTap,
  });

  /// 40pt logo.
  final Widget leading;
  final String title;

  /// Null while it is unknown, and on a row that is not a connection.
  final ConnectionStatus? status;

  /// Shown when the status asks for no action.
  final Widget? trailing;
  final bool? selected;
  final bool enabled;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final status = this.status;
    final action = status?.action(context);
    final end = action != null ? IntegrationStatusChip(action) : trailing;
    // Beside large text a pill leaves the name a few letters wide, so it goes underneath.
    final stacked = end is IntegrationStatusChip && MediaQuery.textScalerOf(context).scale(1) >= 1.6;
    return MergeSemantics(
      child: Semantics(
        button: true,
        selected: selected,
        child: InkWell(
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: OmiSpacing.md),
            child: Row(
              children: [
                ExcludeSemantics(child: SizedBox(width: 40, height: 40, child: leading)),
                const SizedBox(width: OmiSpacing.md),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        title,
                        style: OmiType.body.copyWith(color: enabled ? OmiColors.textPrimary : OmiColors.textTertiary),
                      ),
                      if (status != null) ConnectionStatusLabel(status),
                      if (stacked) Padding(padding: const EdgeInsets.only(top: OmiSpacing.xs), child: end),
                    ],
                  ),
                ),
                if (!stacked && end != null) ...[const SizedBox(width: OmiSpacing.sm), end],
              ],
            ),
          ),
        ),
      ),
    );
  }
}
