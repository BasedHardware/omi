import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/on_device/on_device_model_choice_page.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/on_device/phone_power_source.dart';
import 'package:omi/services/on_device/sherpa_on_device_model.dart';

void main() {
  late Directory root;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    root = await Directory.systemTemp.createTemp('model_choice_test');
  });

  tearDown(() async {
    if (await root.exists()) await root.delete(recursive: true);
  });

  Future<(OnDeviceTranscriptionController, SherpaOnDeviceModel)> pumpChooser(WidgetTester tester,
      {required AsrDevice device, String language = 'en'}) async {
    final model = SherpaOnDeviceModel(
      readDevice: () async => device,
      readLanguage: () => language,
      root: () async => root,
      power: const UnknownPhonePowerSource(),
    );
    final controller = OnDeviceTranscriptionController(model: model, power: const UnknownPhonePowerSource())
      ..debugActivate(settings: const OnDeviceSettings(enabled: true));
    tester.view.physicalSize = const Size(800, 2400);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.runAsync(model.refresh);
    await tester.pumpWidget(MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: OnDeviceModelChoicePage(controller: controller),
    ));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 50)));
    await tester.pumpAndSettle();
    return (controller, model);
  }

  testWidgets('lists Auto and every model with languages and download size', (tester) async {
    await pumpChooser(tester, device: const AsrDevice(androidSdk: 36, arm64: true, ramMiB: 7600));
    expect(find.byKey(const Key('on_device_model_choice_auto')), findsOneWidget);
    for (final id in AsrModelId.values) {
      expect(find.byKey(Key('on_device_model_choice_${id.name}')), findsOneWidget);
    }
    expect(find.text('Picks the model for your transcription language. Yours uses Parakeet v3.'), findsOneWidget);
    expect(find.text('640 MB download'), findsNWidgets(2)); // Auto and Parakeet
    expect(find.text('Chinese, Cantonese, Japanese, Korean and English.'), findsOneWidget);
    expect(find.textContaining('less than 6 GB'), findsNothing);
  });

  testWidgets('picking a model saves it and switches the choice', (tester) async {
    final (controller, model) =
        await pumpChooser(tester, device: const AsrDevice(androidSdk: 36, arm64: true, ramMiB: 7600));
    await tester.tap(find.byKey(const Key('on_device_model_choice_whisperSmall')));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await tester.pumpAndSettle();
    expect(controller.settings.asrModel, 'whisperSmall');
    expect(OnDeviceSettingsStore().load().asrModel, 'whisperSmall');
    expect(model.choice!.spec!.id, AsrModelId.whisperSmall);
    expect(
        asrModelChoiceLabel(lookupAppLocalizations(const Locale('en')), picked: 'whisperSmall', choice: model.choice),
        'Whisper small');
  });

  testWidgets('a small-memory phone sees only the small models and says why', (tester) async {
    await pumpChooser(tester, device: const AsrDevice(androidSdk: 36, arm64: true, ramMiB: 3700), language: 'de');
    expect(find.byKey(const Key('on_device_model_choice_parakeetV3')), findsNothing);
    expect(find.byKey(const Key('on_device_model_choice_whisperSmall')), findsNothing);
    expect(find.byKey(const Key('on_device_model_choice_senseVoice')), findsOneWidget);
    expect(find.byKey(const Key('on_device_model_choice_whisperBase')), findsOneWidget);
    expect(find.textContaining('less than 6 GB'), findsOneWidget);
    expect(find.text('Picks the model for your transcription language. Yours uses Whisper base.'), findsOneWidget);
  });
}
