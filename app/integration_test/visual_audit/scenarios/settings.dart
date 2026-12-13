import 'package:omi/pages/settings/device_settings.dart';
// The Settings sheet, the Account page, each settings group page and settings search.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/conversations/private_cloud_sync_page.dart';
import 'package:omi/pages/settings/profile.dart';
import 'package:omi/pages/settings/settings_drawer.dart';
import 'package:omi/pages/settings/settings_groups.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/app_update/app_update_notice.dart';

import '../fakes.dart';
import '../harness.dart';

const _account = 'Signed-in fixture account; no device connected';

final settingsScenarios = <AuditScenario>[
  AuditScenario(
    id: 'settings-sheet',
    title: 'Settings sheet, every row',
    page: 'lib/pages/settings/settings_drawer.dart (SettingsDrawer)',
    state: 'Signed-in fixture account; a device connected',
    run: (a) async {
      await a.pump(const SettingsDrawer(), providers: [
        ChangeNotifierProvider<DeviceProvider>.value(value: AuditDeviceProvider(connected: true)),
      ]);
      await a.scrollSeries('Open the Settings sheet');
    },
  ),
  AuditScenario(
    id: 'settings-sheet-update',
    title: 'Settings sheet with a store update waiting',
    page: 'lib/pages/settings/settings_drawer.dart (SettingsDrawer, Update Omi row)',
    state: 'Signed-in fixture account; a device connected; store 1.0.605 is newer than the install',
    run: (a) async {
      AppUpdateNotice.instance.offer('1.0.605', openStore: () {});
      addTearDown(AppUpdateNotice.instance.clear);
      await a.pump(const SettingsDrawer(), providers: [
        ChangeNotifierProvider<DeviceProvider>.value(value: AuditDeviceProvider(connected: true)),
      ]);
      expect(find.byKey(const ValueKey('settings_row_update')), findsOneWidget);
      await a.shot('Open the Settings sheet with an update waiting');
    },
  ),
  AuditScenario(
    id: 'settings-account',
    title: 'Account page',
    page: 'lib/pages/settings/profile.dart (ProfilePage)',
    state: _account,
    run: (a) async {
      await a.pump(const ProfilePage());
      await a.scrollSeries('Open Account from the Settings sheet');
    },
  ),
  AuditScenario(
    id: 'settings-device',
    title: 'Device group, device connected',
    page: 'lib/pages/settings/device_settings.dart (DeviceSettings)',
    state: 'Signed-in fixture account; a device connected',
    run: (a) async {
      await a.pump(const DeviceSettings(), providers: [
        ChangeNotifierProvider<DeviceProvider>.value(value: AuditDeviceProvider(connected: true)),
      ]);
      await a.scrollSeries('Open Device from the Settings sheet');
    },
  ),
  AuditScenario(
    id: 'settings-device-disconnected',
    title: 'Device group, no device',
    page: 'lib/pages/settings/device_settings.dart (DeviceSettings)',
    state: _account,
    run: (a) async {
      await a.pump(const DeviceSettings());
      await a.scrollSeries('Open Device with no device connected');
    },
  ),
  AuditScenario(
    id: 'settings-recording',
    title: 'Recording & Transcription group',
    page: 'lib/pages/settings/settings_groups.dart (RecordingGroupPage)',
    state: _account,
    run: (a) async {
      await a.pump(const RecordingGroupPage());
      await a.scrollSeries('Open Recording & Transcription');
    },
  ),
  AuditScenario(
    id: 'settings-notifications',
    title: 'Notifications & Display group',
    page: 'lib/pages/settings/settings_groups.dart (NotificationsDisplayGroupPage)',
    state: _account,
    run: (a) async {
      await a.pump(const NotificationsDisplayGroupPage());
      await a.scrollSeries('Open Notifications & Display');
    },
  ),
  AuditScenario(
    id: 'settings-privacy',
    title: 'Data & Privacy group',
    page: 'lib/pages/settings/settings_groups.dart (PrivacyDataGroupPage)',
    state: _account,
    run: (a) async {
      await a.pump(const PrivacyDataGroupPage());
      await a.scrollSeries('Open Data & Privacy');
    },
  ),
  AuditScenario(
    id: 'settings-cloud-audio',
    title: 'Store audio on cloud',
    page: 'lib/pages/conversations/private_cloud_sync_page.dart (PrivateCloudSyncPage)',
    state: 'First setting read fails, retry finds On, and disabling succeeds',
    run: (a) async {
      var readCount = 0;
      await a.pump(
        const PrivateCloudSyncPage(),
        providers: [
          ChangeNotifierProvider(
            create: (_) => UserProvider(
              privateCloudSyncFetcher: () async => ++readCount == 1 ? null : true,
              privateCloudSyncSetter: (_) async => true,
            ),
          ),
        ],
      );
      await a.shot('The initial read failed and the setting is unknown', step: 'unavailable');
      await a.tap(find.text('Try Again'));
      await a.shot('Retry loads the enabled setting', step: 'on');
      await a.tap(find.text('Enable Cloud Storage'));
      await a.shot('The successful write shows cloud storage off', step: 'off');
    },
  ),
  AuditScenario(
    id: 'settings-help',
    title: 'Help & About group',
    page: 'lib/pages/settings/settings_groups.dart (HelpAboutGroupPage)',
    state: _account,
    run: (a) async {
      await a.pump(const HelpAboutGroupPage());
      await a.scrollSeries('Open Help & About');
    },
  ),
  AuditScenario(
    id: 'settings-search',
    title: 'Settings search',
    page: 'lib/pages/settings/settings_drawer.dart (SettingsDrawer)',
    state: _account,
    run: (a) async {
      await a.pump(const SettingsDrawer());
      await a.tap(find.bySemanticsLabel('Search'));
      for (final query in ['vocab', 'sign', 'profile', 'permissions']) {
        await a.enterText(find.byType(TextField).first, query);
        await a.shot('Search Settings for "$query"', step: query);
      }
    },
  ),
];
