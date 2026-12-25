import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/experiments/home_empty_listening_hint.dart';
import 'package:omi/ui/ui.dart';

import '../../../integration_test/visual_audit/fakes.dart' show AuditDeviceProvider;
import '../../../integration_test/visual_audit/scenarios/capture.dart' show AuditCaptureProvider, AuditLive;
import '../../helpers/render_shells.dart';

/// Home with nothing listed, in the real Home shell (header, device pill, prompt slot, Ask Omi bar),
/// with and without an Omi listening and with the home-empty-listening-hint answer on and off.
/// With `--dart-define=OMI_RENDER_OUTPUT=<dir>` it writes the PR evidence PNGs.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'render-uid';
  });
  tearDown(HomeEmptyListeningHint.debugReset);

  final hint = find.byKey(const Key('home_empty_listening_hint'));
  const title = 'Your conversation shows up here';
  const message = 'Talk as usual. A summary appears a few minutes after you finish.';

  Future<void> pumpEmptyHome(WidgetTester tester,
      {required AuditLive live, required bool flag, Brightness brightness = Brightness.light}) async {
    HomeEmptyListeningHint.debugSetFlag(flag);
    await pumpHomeShell(tester,
        brightness: brightness,
        conversations: const [],
        device: live == AuditLive.idle ? AuditDeviceProvider() : null,
        capture: AuditCaptureProvider(live));
  }

  testWidgets('listening, flag off: the Listening row alone (today)', (tester) async {
    await pumpEmptyHome(tester, live: AuditLive.pendant, flag: false);
    expect(find.text('Listening'), findsWidgets);
    expect(hint, findsNothing);
    await captureRenderFrame(tester, '001-mobile-ios-listening-empty-before');
  });

  testWidgets('listening, flag on: the hint under the Listening row', (tester) async {
    await pumpEmptyHome(tester, live: AuditLive.pendant, flag: true);
    expect(hint, findsOneWidget);
    expect(find.text(title), findsNothing, reason: 'one plain line, no title');
    expect(find.text(message), findsOneWidget);
    expect(find.byIcon(Icons.forum_rounded), findsNothing, reason: 'no empty-state icon');
    await captureRenderFrame(tester, '002-mobile-ios-listening-empty-hint');
  });

  testWidgets('listening, flag on, dark', (tester) async {
    await pumpEmptyHome(tester, live: AuditLive.pendant, flag: true, brightness: Brightness.dark);
    expect(hint, findsOneWidget);
    await captureRenderFrame(tester, '003-mobile-ios-listening-empty-hint-dark');
  });

  testWidgets('nothing capturing: No conversations yet, unchanged', (tester) async {
    await pumpEmptyHome(tester, live: AuditLive.idle, flag: true);
    expect(hint, findsNothing);
    expect(find.text('No conversations yet'), findsOneWidget);
    await captureRenderFrame(tester, '004-mobile-ios-no-device-empty-unchanged');
  });

  // Review round 2, item 2: guidance someone acts on meets body-copy contrast on the page.
  for (final brightness in Brightness.values) {
    testWidgets('the guidance line is at least 4.5:1 on the page (${brightness.name})', (tester) async {
      await pumpEmptyHome(tester, live: AuditLive.pendant, flag: true, brightness: brightness);
      final text = tester.widget<Text>(find.text(message));
      final page = OmiColors.surface0;
      final ink = Color.alphaBlend(text.style!.color!, page);
      final (hi, lo) = (
        ink.computeLuminance() > page.computeLuminance() ? ink : page,
        ink.computeLuminance() > page.computeLuminance() ? page : ink,
      );
      final ratio = (hi.computeLuminance() + 0.05) / (lo.computeLuminance() + 0.05);
      expect(ratio, greaterThanOrEqualTo(4.5), reason: '${ink.toARGB32().toRadixString(16)} on page');
    });
  }
}
