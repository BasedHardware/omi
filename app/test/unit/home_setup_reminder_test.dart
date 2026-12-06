// Verifies account scoping, reminder timing and setup priority.
// Dates cover both the end of a visit and a return after 30 days.
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/conversations/home/home_prompt_slot.dart';
import 'package:omi/pages/conversations/home/home_setup_reminder.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final day = DateTime(2026, 12, 5, 12);
  late HomeSetupReminder owner;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    owner = HomeSetupReminder('owner');
    owner.beginVisit(day);
  });

  test('one slot chooses payment, firmware, voice, then the device guide', () {
    HomePrompt? pick({bool payment = false, bool firmware = false, bool missing = false}) => homePrompt(
        paymentIssue: payment,
        firmwareUpdate: firmware,
        voiceProfileMissing: missing,
        deviceGuideDue: true,
        reviewWaiting: true);
    expect(pick(payment: true, firmware: true, missing: true), HomePrompt.payment);
    expect(pick(firmware: true, missing: true), HomePrompt.firmware);
    expect(pick(missing: true), HomePrompt.voiceProfile);
    expect(pick(), HomePrompt.deviceGuide);
  });

  test('trial reminder persists for this presentation, then at most once per day', () {
    final episode = owner.guideFor(day, day)!;
    owner.shown(episode, day);
    expect(owner.guideFor(day, day), episode);
    owner.endPresentation();
    expect(owner.guideFor(day, day), isNull);
    final tomorrow = day.add(const Duration(days: 1));
    expect(owner.guideFor(tomorrow, day), episode);
    owner.answerGuide(episode);
    expect(HomeSetupReminder('owner').guideFor(tomorrow, day), isNull);
    expect(HomeSetupReminder('other').guideFor(tomorrow, day), episode);
  });

  test('voice decline persists for this owner across launches', () {
    owner.answerVoice();
    expect(HomeSetupReminder('owner').voiceAnswered, isTrue);
    expect(HomeSetupReminder('other').voiceAnswered, isFalse);
  });

  test('one return reminder after strictly over 30 days, even if the trial guide was answered', () {
    owner.answerGuide(owner.guideFor(day, day)!);
    final boundary = day.add(const Duration(days: 30));
    owner.beginVisit(boundary);
    expect(owner.guideFor(boundary, null), isNull);
    final returned = boundary.add(const Duration(days: 31));
    owner.beginVisit(returned);
    final episode = owner.guideFor(returned, null)!;
    owner.shown(episode, returned);
    expect(owner.guideFor(returned, null), episode);
    owner.endPresentation();
    expect(owner.guideFor(returned.add(const Duration(minutes: 1)), null), isNull);
    expect(owner.guideFor(returned.add(const Duration(days: 1)), null), isNull);
  });

  test('active visits prevent a return reminder; missing trial never creates a trial reminder', () {
    expect(owner.guideFor(day, null), isNull);
    owner.recordActivity(day.add(const Duration(days: 29)));
    final next = day.add(const Duration(days: 31));
    owner.beginVisit(next);
    expect(owner.guideFor(next, null), isNull);
  });
}
