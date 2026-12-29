// Resolves stored device gestures and dispatches progressive tap sequences.
// Waits for higher mapped tap counts so one gesture runs only one action.
enum ButtonAction { askQuestion, endConversation, toggleMute, starConversation, none }

const int maxButtonTapCount = 3;

/// Single-tap stored codes: 0 ask (default), 1 end, 2 mute, 3 star.
ButtonAction resolveSingleTapAction(int code) {
  switch (code) {
    case 1:
      return ButtonAction.endConversation;
    case 2:
      return ButtonAction.toggleMute;
    case 3:
      return ButtonAction.starConversation;
    default:
      return ButtonAction.askQuestion;
  }
}

/// Double stored codes: 0 end, 1 mute, 2 star, 3 ask (upstream), 4 off.
ButtonAction resolveDoubleTapAction(int code) {
  switch (code) {
    case 1:
      return ButtonAction.toggleMute;
    case 2:
      return ButtonAction.starConversation;
    case 3:
      return ButtonAction.askQuestion;
    case 4:
      return ButtonAction.none;
    default:
      return ButtonAction.endConversation;
  }
}

// Triple retains its original 3 = off encoding.
ButtonAction resolveTripleTapAction(int code) => code == 3 ? ButtonAction.none : resolveDoubleTapAction(code);

ButtonAction resolveSingleTapActionForSession(int code, {required bool onboardingAskQuestionStep}) {
  if (onboardingAskQuestionStep) return ButtonAction.askQuestion;
  return resolveSingleTapAction(code);
}

/// Progressive-tap dispatcher: fires tap n's action immediately when no higher
/// count is mapped; otherwise waits for sequence end. Ignores a sequence end
/// that arrived without any preceding taps (dropped mid-reconnect).
class ButtonTapDispatcher {
  ButtonTapDispatcher(this._actionForCount, {this.waitForEnd = false});

  final ButtonAction Function(int count) _actionForCount;
  final bool waitForEnd;
  bool _dispatched = false;
  bool _sawTaps = false;

  ButtonAction? onTap(int count) {
    if (count <= 1) _dispatched = false;
    _sawTaps = true;
    if (_dispatched || _waitsForMoreTaps(count)) return null;
    final action = _mapped(count);
    if (waitForEnd && action == ButtonAction.endConversation) return null;
    _dispatched = true;
    return action;
  }

  ButtonAction? onSequenceEnd(int count) {
    final handled = _dispatched || !_sawTaps;
    _dispatched = false;
    _sawTaps = false;
    return handled ? null : _mapped(count);
  }

  bool _waitsForMoreTaps(int count) {
    for (var next = count + 1; next <= maxButtonTapCount; next++) {
      if (_actionForCount(next) != ButtonAction.none) return true;
    }
    return false;
  }

  ButtonAction? _mapped(int count) {
    if (count < 1 || count > maxButtonTapCount) return null;
    final action = _actionForCount(count);
    return action == ButtonAction.none ? null : action;
  }
}
