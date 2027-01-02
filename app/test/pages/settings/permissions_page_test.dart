import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:permission_handler/permission_handler.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/settings/permissions_page.dart';

// Settings > Permissions on Android: every row uses the request and Settings decision Connect uses (FC-android-plugin-denial-read-as-askable).
void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  const permissions = MethodChannel('flutter.baseflow.com/permissions/methods');
  late bool rationale;
  late List<List<int>> requests;
  late int settingsOpened;
  late int serviceStatus;
  late int permissionStatus;

  setUp(() {
    serviceStatus = 1; // Location services are on.
    permissionStatus = 0; // PermissionStatus.denied.
    rationale = false;
    requests = [];
    settingsOpened = 0;
    binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, (call) async {
      switch (call.method) {
        case 'checkPermissionStatus':
          return permissionStatus;
        case 'requestPermissions':
          requests.add([for (final p in call.arguments as List) p as int]);
          // 0 is PermissionStatus.denied: what permission_handler answers for a locked permission too.
          return {for (final p in call.arguments as List) p as int: 0};
        case 'shouldShowRequestPermissionRationale':
          return rationale;
        case 'checkServiceStatus':
          return serviceStatus;
        case 'openAppSettings':
          settingsOpened++;
          return true;
        default:
          return 0;
      }
    });
  });
  tearDown(() => binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, null));

  Future<void> tapRow(WidgetTester tester, String title) async {
    await tester.pumpWidget(const MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: [Locale('en')],
      home: PermissionsPage(),
    ));
    await tester.pumpAndSettle();
    await tester.tap(find.text(title));
    await tester.pumpAndSettle();
  }

  Future<void> tapBluetooth(WidgetTester tester) => tapRow(tester, AppLocalizationsEn().bluetooth);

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

  final l = AppLocalizationsEn();

  testWidgets("Location switched off opens the phone's Location settings, not the app's", (tester) async {
    const geolocator = MethodChannel('flutter.baseflow.com/geolocator');
    final calls = <String>[];
    binding.defaultBinaryMessenger.setMockMethodCallHandler(geolocator, (call) async {
      calls.add(call.method);
      return true;
    });
    addTearDown(() => binding.defaultBinaryMessenger.setMockMethodCallHandler(geolocator, null));
    serviceStatus = 0;
    await tapRow(tester, l.location);
    expect(calls, ['openLocationSettings']);
    expect(settingsOpened, 0);
    expect(requests, isEmpty);
  });

  testWidgets("Location switched off opens Location settings even when permission is already granted", (tester) async {
    const geolocator = MethodChannel('flutter.baseflow.com/geolocator');
    final calls = <String>[];
    binding.defaultBinaryMessenger.setMockMethodCallHandler(geolocator, (call) async {
      calls.add(call.method);
      return true;
    });
    addTearDown(() => binding.defaultBinaryMessenger.setMockMethodCallHandler(geolocator, null));
    permissionStatus = 1; // PermissionStatus.granted.
    serviceStatus = 0;
    await tapRow(tester, l.location);
    expect(calls, ['openLocationSettings']);
    expect(settingsOpened, 0);
    expect(requests, isEmpty);
  });

  for (final (title, permission) in [
    (l.notifications, Permission.notification),
    (l.microphone, Permission.microphone),
    (l.location, Permission.locationWhenInUse),
  ]) {
    testWidgets('$title: Enable opens Settings when Android will not ask again', (tester) async {
      await tapRow(tester, title);
      expect(requests, [
        [permission.value]
      ]);
      expect(settingsOpened, 1);
    });

    testWidgets('$title: a denial Android can still ask about stays in the app', (tester) async {
      rationale = true;
      await tapRow(tester, title);
      expect(requests, hasLength(1));
      expect(settingsOpened, 0);
    });
  }
}
