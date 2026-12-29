import 'package:flutter/widgets.dart';

import 'package:omi/utils/l10n_extensions.dart';

/// Whether a service in Settings works right now. Every connection row shows one of these, never a
/// mark of its own.
enum ConnectionStatus {
  connected,

  /// It was connected, and the service no longer accepts the sign-in or permission.
  reconnect,

  notConnected;

  /// The one thing that gets the service working, or null when it already works.
  String? action(BuildContext context) => switch (this) {
        connected => null,
        reconnect => context.l10n.reconnect,
        notConnected => context.l10n.connect,
      };
}
