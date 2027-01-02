// Canonical gesture -> action mapping for pendant button events and persisted settings.
// Keeps foreground capture, BLE transport, onboarding, and iOS background parity on one contract.
import 'package:omi/backend/preferences.dart';

/// Physical button gestures reported by pendant firmware on the button characteristic.
enum PendantButtonGesture {
  singleTap(1),
  doubleTap(2);

  final int buttonState;
  const PendantButtonGesture(this.buttonState);

  /// Resolves a firmware button-state integer to a known tap gesture, or null for
  /// legacy/unmapped states (such as legacy long-press 3 / release 5).
  static PendantButtonGesture? fromButtonState(int buttonState) {
    for (final gesture in values) {
      if (gesture.buttonState == buttonState) return gesture;
    }
    return null;
  }

  /// Resolves a raw little-endian 4-byte BLE button payload (`[state, 0, 0, 0, ...]`).
  static PendantButtonGesture? fromBlePayload(List<int> payload) {
    if (payload.length < 4 || payload[1] != 0 || payload[2] != 0 || payload[3] != 0) {
      return null;
    }
    return fromButtonState(payload[0]);
  }
}

/// Logical actions that can be bound to any [PendantButtonGesture].
///
/// Codes 0–3 preserve the legacy `doubleTapAction` storage values so existing
/// preferences and iOS `UserDefaults` migrate without loss.
enum PendantButtonAction {
  endConversation(0),
  muteUnmute(1),
  starConversation(2),
  askOmi(3),
  none(4);

  final int code;
  const PendantButtonAction(this.code);

  static PendantButtonAction fromCode(
    int? code, {
    PendantButtonAction fallback = PendantButtonAction.endConversation,
  }) {
    if (code == null) return fallback;
    for (final action in values) {
      if (action.code == code) return action;
    }
    return fallback;
  }
}

/// Complete gesture -> action binding for a paired pendant.
///
/// Keeps capture dispatch, BLE transport, and iOS background handling driven by
/// one explicit mapping while UI surfaces stay opinionated.
class PendantButtonMapping {
  static const singleTapKey = 'singleTapAction';
  static const doubleTapKey = 'doubleTapAction';

  final PendantButtonAction singleTap;
  final PendantButtonAction doubleTap;

  const PendantButtonMapping({
    required this.singleTap,
    required this.doubleTap,
  });

  static const disabled = PendantButtonMapping(
    singleTap: PendantButtonAction.none,
    doubleTap: PendantButtonAction.none,
  );

  /// Standard mapping where single tap asks Omi and double tap runs [doubleTap].
  factory PendantButtonMapping.standard({required PendantButtonAction doubleTap}) => PendantButtonMapping(
        singleTap: PendantButtonAction.askOmi,
        doubleTap: doubleTap,
      );

  /// Preset where double tap asks Omi and single taps are ignored.
  static const doubleTapAskOnly = PendantButtonMapping(
    singleTap: PendantButtonAction.none,
    doubleTap: PendantButtonAction.askOmi,
  );

  /// Resolves stored preference codes into a [PendantButtonMapping].
  ///
  /// When [enabled] is false, every gesture resolves to [PendantButtonAction.none].
  /// When [singleTapCode] is null (installs written before explicit per-gesture
  /// storage), `doubleTapCode == 3` resolves to [doubleTapAskOnly]; all other
  /// values resolve to `{singleTap: askOmi, doubleTap: fromCode(doubleTapCode)}`.
  factory PendantButtonMapping.resolve({
    required bool enabled,
    int? singleTapCode,
    int? doubleTapCode,
  }) {
    if (!enabled) return disabled;
    final resolvedDouble = PendantButtonAction.fromCode(
      doubleTapCode,
      fallback: PendantButtonAction.endConversation,
    );
    if (singleTapCode != null) {
      return PendantButtonMapping(
        singleTap: PendantButtonAction.fromCode(singleTapCode, fallback: PendantButtonAction.askOmi),
        doubleTap: resolvedDouble,
      );
    }
    if (resolvedDouble == PendantButtonAction.askOmi) {
      return doubleTapAskOnly;
    }
    return PendantButtonMapping(
      singleTap: PendantButtonAction.askOmi,
      doubleTap: resolvedDouble,
    );
  }

  /// Resolves a selection from the 4-option Double Tap picker (`0..3`).
  factory PendantButtonMapping.fromDoubleTapPreset(int code) {
    final action = PendantButtonAction.fromCode(code, fallback: PendantButtonAction.endConversation);
    if (action == PendantButtonAction.askOmi) return doubleTapAskOnly;
    return PendantButtonMapping.standard(doubleTap: action);
  }

  /// Applies a Double Tap picker choice (`0..3`), keeping a Single Tap the user turned off on its own.
  PendantButtonMapping withDoubleTapPreset(int code) {
    final next = PendantButtonMapping.fromDoubleTapPreset(code);
    final singleTurnedOff = singleTap == PendantButtonAction.none && doubleTap != PendantButtonAction.askOmi;
    if (!singleTurnedOff || next.doubleTap == PendantButtonAction.askOmi) return next;
    return PendantButtonMapping(singleTap: PendantButtonAction.none, doubleTap: next.doubleTap);
  }

  PendantButtonAction actionFor(PendantButtonGesture gesture) => switch (gesture) {
        PendantButtonGesture.singleTap => singleTap,
        PendantButtonGesture.doubleTap => doubleTap,
      };

  PendantButtonAction? actionForButtonState(int buttonState) {
    final gesture = PendantButtonGesture.fromButtonState(buttonState);
    return gesture == null ? null : actionFor(gesture);
  }

  bool isAskTriggerPayload(List<int> payload) {
    final gesture = PendantButtonGesture.fromBlePayload(payload);
    return gesture != null && actionFor(gesture) == PendantButtonAction.askOmi;
  }

  /// The primary gesture bound to [PendantButtonAction.askOmi], if any.
  PendantButtonGesture? get askGesture {
    if (singleTap == PendantButtonAction.askOmi) return PendantButtonGesture.singleTap;
    if (doubleTap == PendantButtonAction.askOmi) return PendantButtonGesture.doubleTap;
    return null;
  }

  /// Legacy firmware long-press ask (states 3 / 5) is honored only when single
  /// tap asks Omi, keeping accidental presses suppressed when single tap is off.
  bool get acceptsLegacyLongPressAsk => singleTap == PendantButtonAction.askOmi;

  /// Onboarding configures only the 3 standard double-tap actions (End, Mute, Star).
  static bool isOnboardingDoubleTapAction(int code) => code == 0 || code == 1 || code == 2;

  /// Picks the pre-selected onboarding double-tap option: Mute/Unmute on first
  /// run or whenever [currentCode] is not one of the 3 onboarding options.
  static int onboardingDoubleTapSelection({required bool firstRun, required int currentCode}) {
    if (firstRun) return PendantButtonAction.muteUnmute.code;
    return isOnboardingDoubleTapAction(currentCode) ? currentCode : PendantButtonAction.muteUnmute.code;
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is PendantButtonMapping && other.singleTap == singleTap && other.doubleTap == doubleTap;

  @override
  int get hashCode => Object.hash(singleTap, doubleTap);
}

extension PendantButtonMappingPreferences on SharedPreferencesUtil {
  PendantButtonMapping get pendantButtonMapping => pendantButtonMappingFor(enabled: omiButtonActionsEnabled);

  PendantButtonMapping pendantButtonMappingFor({required bool enabled}) => PendantButtonMapping.resolve(
        enabled: enabled,
        singleTapCode: getIntOrNull(PendantButtonMapping.singleTapKey),
        doubleTapCode: getIntOrNull(PendantButtonMapping.doubleTapKey),
      );

  Future<bool> savePendantButtonMapping(PendantButtonMapping mapping) async {
    final singleSaved = saveInt(PendantButtonMapping.singleTapKey, mapping.singleTap.code);
    final doubleSaved = saveInt(PendantButtonMapping.doubleTapKey, mapping.doubleTap.code);
    return (await singleSaved) && (await doubleSaved);
  }
}
