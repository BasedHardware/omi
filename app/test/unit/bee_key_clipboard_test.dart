import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/pages/settings/device/bee_audio_key_page.dart';
import 'package:omi/ui/feedback/omi_clipboard.dart';

void main() {
  String? text;
  bool readable = true;

  Future<BuildContext> prepare(WidgetTester tester) async {
    text = null;
    readable = true;
    OmiClipboard.debugSystemConfirmsCopy = true;
    addTearDown(() => OmiClipboard.debugSystemConfirmsCopy = null);
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'Clipboard.setData') text = call.arguments['text'];
      if (call.method == 'Clipboard.getData') return readable ? {'text': text} : null;
      return null;
    });
    await tester.pumpWidget(const SizedBox());
    return tester.element(find.byType(SizedBox));
  }

  testWidgets('Bee clipboard expires only the original key', (tester) async {
    final context = await prepare(tester);
    await copyBeeKey(context, 'key');
    expect(text, 'key');
    await tester.pump(const Duration(minutes: 1));
    expect(text, '');
    await copyBeeKey(context, 'key');
    text = 'replacement';
    await tester.pump(const Duration(minutes: 1));
    expect(text, 'replacement');
  });

  testWidgets('Bee key expires when Android denies a background clipboard read', (tester) async {
    final context = await prepare(tester);
    await copyBeeKey(context, 'key');
    readable = false;
    await tester.pump(const Duration(minutes: 1));
    expect(text, '');
  });

  testWidgets('copying the same Bee key restarts its expiry window', (tester) async {
    final context = await prepare(tester);
    await copyBeeKey(context, 'key');
    await tester.pump(const Duration(seconds: 40));
    await copyBeeKey(context, 'key');
    await tester.pump(const Duration(seconds: 20));
    expect(text, 'key');
    await tester.pump(const Duration(seconds: 40));
    expect(text, '');
  });
}
