import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/pages/settings/device/bee_audio_key_page.dart';
import 'package:omi/ui/feedback/omi_clipboard.dart';

void main() {
  testWidgets('Bee clipboard expires only the original key', (tester) async {
    String? text;
    OmiClipboard.debugSystemConfirmsCopy = true;
    addTearDown(() => OmiClipboard.debugSystemConfirmsCopy = null);
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'Clipboard.setData') text = call.arguments['text'];
      if (call.method == 'Clipboard.getData') return {'text': text};
      return null;
    });
    await tester.pumpWidget(const SizedBox());
    final context = tester.element(find.byType(SizedBox));
    await copyBeeKey(context, 'key');
    expect(text, 'key');
    await tester.pump(const Duration(minutes: 1));
    expect(text, '');
    await copyBeeKey(context, 'key');
    text = 'replacement';
    await tester.pump(const Duration(minutes: 1));
    expect(text, 'replacement');
  });
}
