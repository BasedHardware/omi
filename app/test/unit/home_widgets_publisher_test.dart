import 'dart:ui';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/home/home_widgets_publisher.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/home_widgets_service.dart';

class _Devices extends ChangeNotifier implements DeviceProvider {
  @override
  BtDevice? get connectedDevice => null;
  @override
  bool get isConnected => false;
  @override
  int get displayBatteryLevel => -1;
  @override
  bool get isCharging => false;
  void changed() => notifyListeners();
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Tasks extends ChangeNotifier implements ActionItemsProvider {
  @override
  bool get hasLoaded => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Conversations extends ChangeNotifier implements ConversationProvider {
  @override
  List<ServerConversation> get conversations => const [];
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  testWidgets('a Home still open while its account signs out does not write the Devices widget again', (tester) async {
    SharedPreferences.setMockInitialValues({'uid': 'first'});
    await SharedPreferencesUtil.init();
    await SharedPreferencesUtil().btDeviceAdd(BtDevice(id: 'omi-1', name: 'Ana Omi', type: DeviceType.omi, rssi: -50));

    final widgets = <String, String?>{};
    const channel = MethodChannel('com.omi.battery_widget');
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      widgets[call.arguments['key'] as String] = call.arguments['json'] as String?;
      return null;
    });
    addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, null));

    final service = HomeWidgetsService.testing();
    final devices = _Devices();
    HomeWidgetsPublisher openHome() => HomeWidgetsPublisher(
          devices: devices,
          tasks: _Tasks(),
          conversations: _Conversations(),
          l10n: () => lookupAppLocalizations(const Locale('en')),
          dates: () => throw StateError('no conversation to date'),
          service: service,
        )..start();

    final home = openHome();
    await tester.pump(const Duration(seconds: 1));
    expect(widgets[HomeWidgetsService.devicesKey], contains('Ana Omi'));

    // Signing out: the devices change, the widgets are cleared, and the recording takes its time to end.
    devices.changed();
    await service.clear();
    devices.changed();
    await tester.pump(const Duration(seconds: 1));
    home.didChangeAppLifecycleState(AppLifecycleState.paused);
    await tester.pump();
    expect(widgets, containsPair(HomeWidgetsService.devicesKey, null));
    home.dispose();

    final next = openHome();
    await tester.pump(const Duration(seconds: 1));
    expect(widgets[HomeWidgetsService.devicesKey], isNotNull, reason: 'the next Home writes again');
    next.dispose();
  });
}
