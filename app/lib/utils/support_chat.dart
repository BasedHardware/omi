// Owns support navigation feedback; failed identity must offer retry without opening stale chat.
import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:omi/ui/feedback/omi_feedback.dart';
import 'package:omi/utils/analytics/intercom.dart';
import 'package:omi/utils/l10n_extensions.dart';

Future<void> openSupportMessenger(BuildContext context, {VoidCallback? onOpened}) async {
  if (!context.mounted) return;
  try {
    if (!IntercomManager.instance.isIntercomEnabled) throw StateError('Support is unavailable');
    await IntercomManager.instance.displayMessenger();
    if (context.mounted) onOpened?.call();
  } catch (_) {
    if (!context.mounted) return;
    OmiFeedback.error(
      context,
      context.l10n.somethingWentWrong,
      actionLabel: context.l10n.tryAgain,
      onAction: () {
        if (context.mounted) unawaited(openSupportMessenger(context, onOpened: onOpened));
      },
    );
  }
}
