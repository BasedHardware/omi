import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/folder.dart';
import 'package:omi/pages/conversations/widgets/folder_options_sheet.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../helpers/render_shells.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  for (final brightness in Brightness.values) {
    testWidgets('the folder preview fits a narrow phone in ${brightness.name} mode', (tester) async {
      final folder = Folder(
        id: 'workshops',
        name: 'Wednesday Workshop Memberships',
        icon: 'folder',
        color: '#8866DD',
        createdAt: DateTime(2026),
        updatedAt: DateTime(2026),
        order: 0,
        isDefault: false,
        isSystem: false,
        conversationCount: 0,
      );
      await pumpSheetOnShell(
        tester,
        (context) => showFolderOptions(context, folder),
        brightness: brightness,
        viewport: const Size(320, 700),
      );
      await captureRenderFrame(tester, 'folder-${brightness.name}');
      final label = find.text(folder.name);
      final preview = find.ancestor(of: label, matching: find.byType(Row)).first;
      expect(tester.getRect(label).right, lessThanOrEqualTo(tester.getRect(preview).right));
    });
  }
}
