import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/capture/pendant_button_mapping.dart';

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('PendantButtonMapping.resolve', () {
    test('migrates legacy doubleTapAction values when singleTapAction is unset', () {
      expect(
        PendantButtonMapping.resolve(enabled: true, singleTapCode: null, doubleTapCode: null),
        const PendantButtonMapping(
          singleTap: PendantButtonAction.askOmi,
          doubleTap: PendantButtonAction.endConversation,
        ),
      );
      expect(
        PendantButtonMapping.resolve(enabled: true, singleTapCode: null, doubleTapCode: 1),
        const PendantButtonMapping(
          singleTap: PendantButtonAction.askOmi,
          doubleTap: PendantButtonAction.muteUnmute,
        ),
      );
      expect(
        PendantButtonMapping.resolve(enabled: true, singleTapCode: null, doubleTapCode: 3),
        PendantButtonMapping.doubleTapAskOnly,
      );
    });

    test('honors explicit singleTapAction independently of doubleTapAction', () {
      final mapping = PendantButtonMapping.resolve(enabled: true, singleTapCode: 4, doubleTapCode: 1);
      expect(mapping.singleTap, PendantButtonAction.none);
      expect(mapping.doubleTap, PendantButtonAction.muteUnmute);
      expect(mapping.askGesture, isNull);
      expect(mapping.acceptsLegacyLongPressAsk, isFalse);
      expect(mapping.isAskTriggerPayload([1, 0, 0, 0]), isFalse);
      expect(mapping.isAskTriggerPayload([2, 0, 0, 0]), isFalse);
    });

    test('disables every gesture when enabled is false', () {
      final mapping = PendantButtonMapping.resolve(enabled: false, singleTapCode: 3, doubleTapCode: 1);
      expect(mapping, PendantButtonMapping.disabled);
      expect(mapping.askGesture, isNull);
      expect(mapping.acceptsLegacyLongPressAsk, isFalse);
    });
  });

  group('PendantButtonMapping payloads and onboarding helpers', () {
    test('parses little-endian 4-byte BLE button payloads', () {
      expect(PendantButtonGesture.fromBlePayload([1, 0, 0, 0]), PendantButtonGesture.singleTap);
      expect(PendantButtonGesture.fromBlePayload([2, 0, 0, 0, 9]), PendantButtonGesture.doubleTap);
      expect(PendantButtonGesture.fromBlePayload([1, 0, 0]), isNull);
      expect(PendantButtonGesture.fromBlePayload([2, 1, 0, 0]), isNull);
      expect(PendantButtonGesture.fromBlePayload([3, 0, 0, 0]), isNull);
    });

    test('onboardingDoubleTapSelection keeps 0..2 on replay and falls back to Mute otherwise', () {
      expect(PendantButtonMapping.onboardingDoubleTapSelection(firstRun: true, currentCode: 2), 1);
      expect(PendantButtonMapping.onboardingDoubleTapSelection(firstRun: false, currentCode: 0), 0);
      expect(PendantButtonMapping.onboardingDoubleTapSelection(firstRun: false, currentCode: 1), 1);
      expect(PendantButtonMapping.onboardingDoubleTapSelection(firstRun: false, currentCode: 2), 2);
      expect(PendantButtonMapping.onboardingDoubleTapSelection(firstRun: false, currentCode: 3), 1);
      expect(PendantButtonMapping.onboardingDoubleTapSelection(firstRun: false, currentCode: 4), 1);
    });
  });

  group('SharedPreferencesUtil persistence', () {
    test('savePendantButtonMapping writes both gesture keys and round-trips', () async {
      const custom = PendantButtonMapping(
        singleTap: PendantButtonAction.none,
        doubleTap: PendantButtonAction.muteUnmute,
      );
      expect(await SharedPreferencesUtil().savePendantButtonMapping(custom), isTrue);
      expect(SharedPreferencesUtil().pendantButtonMapping, custom);
      expect(SharedPreferencesUtil().doubleTapAction, 1);
    });

    test('saveDoubleTapAction keeps legacy preset semantics across both keys', () async {
      await SharedPreferencesUtil().saveDoubleTapAction(3);
      expect(SharedPreferencesUtil().pendantButtonMapping, PendantButtonMapping.doubleTapAskOnly);
      expect(SharedPreferencesUtil().getIntOrNull(PendantButtonMapping.singleTapKey), PendantButtonAction.none.code);

      await SharedPreferencesUtil().saveDoubleTapAction(1);
      expect(
        SharedPreferencesUtil().pendantButtonMapping,
        const PendantButtonMapping(
          singleTap: PendantButtonAction.askOmi,
          doubleTap: PendantButtonAction.muteUnmute,
        ),
      );
    });
  });
}
