import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/ui/ui.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  tearDown(() {
    messenger.setMockMethodCallHandler(OmiHaptics.channel, null);
    messenger.setMockMethodCallHandler(SystemChannels.platform, null);
  });

  test('dispatches every OmiHaptic style to the native com.omi/haptics channel', () async {
    final calls = <String>[];
    messenger.setMockMethodCallHandler(OmiHaptics.channel, (call) async {
      calls.add(call.method);
      return null;
    });

    await OmiHaptics.play(OmiHaptic.none);
    await OmiHaptics.play(OmiHaptic.selection);
    await OmiHaptics.play(OmiHaptic.soft);
    await OmiHaptics.play(OmiHaptic.light);
    await OmiHaptics.play(OmiHaptic.rigid);
    await OmiHaptics.play(OmiHaptic.medium);
    await OmiHaptics.play(OmiHaptic.heavy);
    await OmiHaptics.play(OmiHaptic.success);
    await OmiHaptics.play(OmiHaptic.warning);
    await OmiHaptics.play(OmiHaptic.error);
    await OmiHaptics.play(OmiHaptic.celebration);

    expect(calls, [
      'selection',
      'soft',
      'light',
      'rigid',
      'medium',
      'heavy',
      'success',
      'warning',
      'error',
      'celebration',
    ]);
  });

  test('falls back to Flutter HapticFeedback when the native channel is unavailable', () async {
    final fallbackTypes = <Object?>[];
    messenger.setMockMethodCallHandler(OmiHaptics.channel, (call) async {
      throw MissingPluginException('no native plugin');
    });
    messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'HapticFeedback.vibrate') {
        fallbackTypes.add(call.arguments);
      }
      return null;
    });

    await OmiHaptics.selection();
    await OmiHaptics.rigid();
    await OmiHaptics.success();
    await OmiHaptics.celebration();

    expect(fallbackTypes, [
      'HapticFeedbackType.selectionClick',
      'HapticFeedbackType.lightImpact',
      'HapticFeedbackType.mediumImpact',
      'HapticFeedbackType.heavyImpact',
    ]);
  });
}
