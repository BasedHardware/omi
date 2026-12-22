import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/pages/conversation_detail/widgets/name_speaker_sheet.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/services/experiments/speaker_whole_voice_default.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/render_shells.dart';

/// The name-speaker sheet's starting "whole voice" choice, on synthetic lines.
/// With `--dart-define=OMI_RENDER_OUTPUT=<dir>` it writes the PR evidence PNGs.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'render-uid'});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });
  tearDown(() => SpeakerWholeVoiceDefault.readFlag = null);

  TranscriptSegment line(String id, String text, double start, {String? personId}) => TranscriptSegment(
        id: id,
        text: text,
        speaker: 'SPEAKER_1',
        speakerId: 1,
        isUser: false,
        personId: personId,
        start: start,
        end: start + 4,
        translations: [],
      );

  final unnamedVoice = [
    line('one', 'Let’s review the plan together.', 0),
    line('two', 'We can finish this tomorrow.', 6),
    line('three', 'I will send the notes after lunch.', 12),
  ];
  final namedSibling = [
    line('one', 'Let’s review the plan together.', 0),
    line('two', 'We can finish this tomorrow.', 6, personId: 'maya'),
    line('three', 'I will send the notes after lunch.', 12),
  ];

  for (final (frame, killed, segments, whole) in [
    ('001-mobile-ios-name-speaker-before-line-only', true, unnamedVoice, false),
    ('002-mobile-ios-name-speaker-after-whole-voice', false, unnamedVoice, true),
    ('003-mobile-ios-name-speaker-after-named-sibling', false, namedSibling, false),
  ]) {
    testWidgets(frame, (tester) async {
      SpeakerWholeVoiceDefault.readFlag = (_) => killed;
      final people = PeopleProvider(loadPeople: () async => const PeopleListResponse(people: []))
        ..people = [
          Person(id: 'maya', name: 'Maya', createdAt: DateTime(2026), updatedAt: DateTime(2026)),
          Person(id: 'sam', name: 'Sam', createdAt: DateTime(2026), updatedAt: DateTime(2026)),
        ];
      addTearDown(people.dispose);
      expect(wholeVoiceByDefault(segments, 'one'), whole);
      await pumpSheetOnShell(
        tester,
        (context) => showNameSpeakerSheet(
          context,
          speakerId: 1,
          segmentId: 'one',
          segments: segments,
          wholeRecording: true,
          recordingCoverageComplete: () => true,
          defaultApplyToSpeaker: wholeVoiceByDefault(segments, 'one'),
          onSpeakerAssigned: (_, __, ___, ____, _____) async => true,
        ),
        providers: [ChangeNotifierProvider<PeopleProvider>.value(value: people)],
      );
      final checkbox = tester.widget<CheckboxListTile>(find.byType(CheckboxListTile).first);
      expect(checkbox.value, whole);
      await captureRenderFrame(tester, frame);
    });
  }
}
