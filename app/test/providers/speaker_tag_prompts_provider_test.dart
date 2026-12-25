import 'dart:async';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/speaker_tag_prompts_wire.g.dart';
import 'package:omi/providers/speaker_tag_prompts_provider.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

class Harness {
  Harness({bool settingsOk = true}) {
    provider = SpeakerTagPromptsProvider(
      fetchSettings: () async => const ApiSuccess(GeneratedVoiceProfileSettings()),
      updateSettings: ({
        bool? speakerTagPromptsEnabled,
        bool? saveOtherVoiceProfiles,
        required String source,
      }) async {
        settingUpdates.add({
          'tag': speakerTagPromptsEnabled,
          'save': saveOtherVoiceProfiles,
          'source': source,
        });
        return settingsOk
            ? ApiSuccess(
                GeneratedVoiceProfileSettings(
                  saveOtherVoiceProfiles: saveOtherVoiceProfiles ?? true,
                  speakerTagPromptsEnabled: speakerTagPromptsEnabled ?? true,
                ),
              )
            : const ApiFailure(ApiProblem(ApiProblemKind.transport));
      },
      emit: events.add,
    );
  }

  late final SpeakerTagPromptsProvider provider;
  final events = <RegisteredEvent>[];
  final settingUpdates = <Map<String, Object?>>[];
}

void main() {
  test(
    'first-prompt toggle writes with its source and reverts when rejected',
    () async {
      final ok = Harness();
      expect(
        await ok.provider.setSaveOtherVoiceProfiles(
          false,
          fromFirstPrompt: true,
        ),
        isTrue,
      );
      expect(ok.provider.saveOtherVoiceProfiles, isFalse);
      expect(ok.settingUpdates.single, {
        'tag': null,
        'save': false,
        'source': 'first_prompt',
      });
      expect(
        ok.events.whereType<VoiceProfileSettingToggled>().single.properties,
        {
          'setting': 'save_other_voices',
          'enabled': false,
          'source': 'first_prompt',
          'succeeded': true,
        },
      );

      final rejected = Harness(settingsOk: false);
      expect(
        await rejected.provider.setSaveOtherVoiceProfiles(
          false,
          fromFirstPrompt: false,
        ),
        isFalse,
      );
      expect(rejected.provider.saveOtherVoiceProfiles, isTrue);
    },
  );

  test('turning the questions off writes the setting', () async {
    final h = Harness();
    expect(await h.provider.setSpeakerTagPromptsEnabled(false), isTrue);
    expect(h.provider.speakerTagPromptsEnabled, isFalse);
    expect(h.settingUpdates.single['source'], 'settings');
  });

  test('a stale settings update cannot overwrite the reset switches', () async {
    final update = Completer<ApiResult<GeneratedVoiceProfileSettings>>();
    final provider = SpeakerTagPromptsProvider(
      updateSettings: ({
        bool? speakerTagPromptsEnabled,
        bool? saveOtherVoiceProfiles,
        required String source,
      }) =>
          update.future,
      emit: (_) {},
    );
    final pending = provider.setSaveOtherVoiceProfiles(
      false,
      fromFirstPrompt: false,
    );
    provider.clearUserData();
    update.complete(
      const ApiSuccess(
        GeneratedVoiceProfileSettings(saveOtherVoiceProfiles: false),
      ),
    );
    expect(await pending, isFalse);
    expect(provider.saveOtherVoiceProfiles, isTrue);
  });
}
