import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:permission_handler/permission_handler.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/settings/permissions_page.dart';

// Settings > Permissions > Bluetooth on Android: the same Nearby devices request and Settings decision
// as Connect (FC-android-plugin-denial-read-as-askable).
void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  const permissions = MethodChannel('flutter.baseflow.com/permissions/methods');
  late bool rationale;
  late List<List<int>> requests;
  late int settingsOpened;

  setUp(() {
    rationale = false;
    requests = [];
    settingsOpened = 0;
    binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, (call) async {
      switch (call.method) {
        case 'requestPermissions':
          requests.add([for (final p in call.arguments as List) p as int]);
          // 0 is PermissionStatus.denied: what permission_handler answers for a locked permission too.
          return {for (final p in call.arguments as List) p as int: 0};
        case 'shouldShowRequestPermissionRationale':
          return rationale;
        case 'openAppSettings':
          settingsOpened++;
          return true;
        default:
          return 0;
      }
    });
  });
  tearDown(() => binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, null));

  Future<void> tapBluetooth(WidgetTester tester) async {
    await tester.pumpWidget(const MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: [Locale('en')],
      home: PermissionsPage(),
    ));
    await tester.pumpAndSettle();
    await tester.tap(find.text(AppLocalizationsEn().bluetooth));
    await tester.pumpAndSettle();
  }

  final both = unorderedEquals([Permission.bluetoothScan.value, Permission.bluetoothConnect.value]);

  testWidgets('a Nearby devices denial Android will not ask about again opens Settings', (tester) async {
    await tapBluetooth(tester);
    expect(requests, [both]);
    expect(settingsOpened, 1);
  });

  testWidgets('a denial Android can still ask about stays in the app', (tester) async {
    rationale = true;
    await tapBluetooth(tester);
    expect(requests, [both]);
    expect(settingsOpened, 0);
  });
}
