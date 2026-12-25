import 'package:flutter/services.dart';

import 'package:omi/l10n/app_localizations.dart';

/// Why a pendant link could not be secured, as native and the secure-link gate
/// report it. Each needs different guidance; an interrupted link is none of
/// them and reconnects normally.
enum PairingLoss {
  /// This phone holds a key the pendant no longer accepts.
  staleKey,

  /// The pendant refused to pair: another phone owns it, or no pairing window
  /// was open on it.
  refused,

  /// Pairing was cancelled, or never answered, on this phone.
  cancelled,
}

/// Native disconnect reasons that end a pairing attempt.
PairingLoss? pairingLossFromDisconnectReason(String? reason) => switch (reason) {
      'pairing_lost' => PairingLoss.staleKey,
      'pairing_refused' => PairingLoss.refused,
      'pairing_cancelled' => PairingLoss.cancelled,
      _ => null,
    };

/// Why the secure-link gate did not admit a link. [loss] is null for a
/// transient failure (unreadable features, a dropped link): the link is
/// retried, and no pairing guidance is shown.
class SecureLinkRefusal implements Exception {
  const SecureLinkRefusal(this.loss, this.detail);

  final PairingLoss? loss;
  final String detail;

  @override
  String toString() => 'SecureLinkRefusal(${loss?.name ?? 'transient'}: $detail)';
}

enum ProtectedReadOutcome {
  /// The encrypted characteristic answered: the link is secured.
  ok,

  /// Encrypted, but the pendant has not admitted the link yet: it is still
  /// verifying this phone's bond (ATT insufficient authorization).
  notAdmitted,

  /// Pairing has not completed: still in progress, declined, or refused by
  /// the pendant. Ambiguous until the gate runs out of time.
  rejected,

  /// The pendant does not know this phone's key.
  staleKey,

  /// No answer yet; the phone may still be showing the pairing prompt.
  timeout,

  /// Any other failure, including a dropped link.
  failed,
}

final _staleKeyError = RegExp(
  r'CBErrorDomain Code=14\b|peerRemovedPairingInformation|Peer removed pairing',
  caseSensitive: false,
);
final _notAdmittedError = RegExp(r'CBATTErrorDomain Code=8\b|status 8\b');
final _rejectedError = RegExp(r'CBATTErrorDomain Code=(5|12|15)\b|status (5|15)\b');

/// iOS reports an incomplete pairing as an ATT insufficient authentication or
/// encryption error, a link the pendant has not admitted yet as insufficient
/// authorization, and a forgotten key as CBErrorDomain 14 (Pigeon carries the
/// NSError description). Android classifies stale keys in the native bond-state policy.
ProtectedReadOutcome classifyProtectedReadError(Object error) {
  final text = error is PlatformException ? '${error.code} ${error.message} ${error.details}' : '$error';
  if (_staleKeyError.hasMatch(text)) return ProtectedReadOutcome.staleKey;
  if (_notAdmittedError.hasMatch(text)) return ProtectedReadOutcome.notAdmitted;
  if (_rejectedError.hasMatch(text)) return ProtectedReadOutcome.rejected;
  return ProtectedReadOutcome.failed;
}

/// Guidance for a pendant that needs an encrypted link.
String pendantPairingMessage(AppLocalizations l10n, PairingLoss loss) => switch (loss) {
      PairingLoss.staleKey => l10n.omiPairingStaleMessage,
      PairingLoss.refused => l10n.omiPairingResetMessage,
      PairingLoss.cancelled => l10n.omiPairingCancelledMessage,
    };
