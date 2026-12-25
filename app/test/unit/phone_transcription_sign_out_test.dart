// "This phone" in Settings > Transcription is a choice about where sound goes. It must hold after a
// sign-out: without it, new sound goes to Omi's servers.
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/phone_transcription_choice.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'package:omi/services/capture/transcription_allowance_cache.dart';
import 'package:omi/services/freemium_transcription_service.dart';

const _onPhone = CustomSttConfig(provider: SttProvider.onDeviceWhisper, language: 'de', sendRawAudioToOmi: false);

/// The ways off an account. Account deletion uses the same full reset as Use a Different Account.
final _leave = <String, Future<void> Function()>{
  'sign out': clearPreferencesForSignOut,
  'use a different account': () async => SharedPreferencesUtil().clear(),
};

/// The decision capture makes before it opens a socket.
Future<SttModeDecision> _nextRecording() => SttModeResolver(
      flagReader: () => false,
      killSwitchReader: () async => false,
      readinessReader: ({String? language}) async => FreemiumReadiness.ready,
    ).decide(persistedCustomStt: SharedPreferencesUtil().customSttConfig, codec: BleAudioCodec.opus);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    TranscriptionAllowanceCache.clear();
  });

  for (final MapEntry(key: name, value: leave) in _leave.entries) {
    for (final uid in ['owner', 'someone-else']) {
      test('$name, sign in as $uid: new sound is still transcribed on the phone', () async {
        await SharedPreferencesUtil().saveCustomSttConfig(_onPhone);
        await leave();
        await SharedPreferencesUtil.init();
        SharedPreferencesUtil().uid = uid;

        final decision = await _nextRecording();
        expect(decision.opensManagedOmiSocket, isFalse);
        expect(decision.transcribesOnPhone, isTrue);
        expect(SharedPreferencesUtil().customSttConfig.language, uid == 'owner' ? 'de' : isNull,
            reason: 'the next account does not get the language of the first one');
        expect(SharedPreferencesUtil().customSttConfig.sendRawAudioToOmi, isFalse);
        expect(SharedPreferencesUtil().onDeviceSttSelected, isTrue, reason: 'pendant sound stays on the phone too');

        await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
        expect((await _nextRecording()).opensManagedOmiSocket, isTrue, reason: 'until someone chooses Omi');
      });
    }

    test('$name: Omi stays Omi, and an own provider is erased with its key', () async {
      for (final config in [
        CustomSttConfig.defaultConfig,
        const CustomSttConfig(provider: SttProvider.deepgramLive, apiKey: 'secret'),
      ]) {
        SharedPreferencesUtil().uid = 'owner';
        await SharedPreferencesUtil().saveCustomSttConfig(config);
        await leave();
        expect(SharedPreferencesUtil.rawPreferences!.containsKey('customSttConfig'), isFalse);
        expect((await _nextRecording()).opensManagedOmiSocket, isTrue);
      }
    });
  }

  /// The next account's plan is read after its sign-in.
  Future<void> plan(PlanType plan) async {
    final usage = UsageProvider(
        subscriptionRequest: () async => UserSubscriptionResponse(
            subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
            transcriptionSecondsUsed: 0,
            transcriptionSecondsLimit: 0,
            wordsTranscribedUsed: 0,
            insightsGainedUsed: 0,
            transcriptionAllowance:
                const TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'plan_within_allowance')));
    await usage.fetchSubscription();
    usage.dispose();
  }

  Future<void> switchTo(String uid) async {
    await clearPreferencesForSignOut();
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = uid;
  }

  Future<bool> goesToOmi() async => (await _nextRecording()).opensManagedOmiSocket;

  for (final byHand in [false, true]) {
    test('free account, then a paid one, then the first again: its own choice is back (byHand: $byHand)', () async {
      final prefs = SharedPreferencesUtil();
      await PhoneTranscriptionChoice.adopt(_onPhone, prefs, byHand: byHand);
      final own = prefs.customSttConfig.sttConfigId;
      await switchTo('paid');
      expect(await goesToOmi(), isFalse, reason: 'until the plan is known');
      expect(prefs.customSttConfig.language, isNull);
      expect(PhoneTranscriptionChoice.isPinned(prefs), isTrue);
      await plan(PlanType.unlimited);
      expect(await goesToOmi(), !byHand, reason: 'a paid plan ends only the automatic choice');

      await switchTo('owner');
      await plan(PlanType.basic);
      expect(await goesToOmi(), isFalse);
      expect(prefs.customSttConfig.sttConfigId, own, reason: 'with its language');
      expect(PhoneTranscriptionChoice.isPinned(prefs), isTrue);
      expect(PhoneTranscriptionChoice.isChosenByHand(prefs), byHand);
    });
  }

  test('an account that went back to Omi stays on Omi when it signs in again', () async {
    await PhoneTranscriptionChoice.adopt(_onPhone, SharedPreferencesUtil());
    await switchTo('owner');
    await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    await switchTo('paid');
    await switchTo('owner');
    expect(await goesToOmi(), isTrue);
  });

  test('"This phone" picked in Settings outlasts a paid plan; the switch at the cap does not', () async {
    final prefs = SharedPreferencesUtil();
    await PhoneTranscriptionChoice.adopt(_onPhone, prefs, byHand: true);
    await plan(PlanType.unlimited);
    expect(await goesToOmi(), isFalse);
    expect(PhoneTranscriptionChoice.isPinned(prefs), isFalse, reason: 'now it is a paid account\'s own choice');
    await PhoneTranscriptionChoice.adopt(_onPhone, prefs);
    await plan(PlanType.unlimited);
    expect(await goesToOmi(), isTrue);
  });
}
