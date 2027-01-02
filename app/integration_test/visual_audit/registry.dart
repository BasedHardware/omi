// Every registered visual audit scenario for current main. Add a scenario to the file for its area
// under scenarios/, and a new area's list here. Ids are unique; the smoke test enforces it.
import 'package:omi/ui/ui.dart';

import 'fakes.dart';
import 'harness.dart';
import 'scenarios/apps.dart';
import 'scenarios/auth.dart';
import 'scenarios/capture.dart';
import 'scenarios/chat_apps.dart';
import 'scenarios/chat.dart';
import 'scenarios/conversation_detail.dart';
import 'scenarios/conversations.dart';
import 'scenarios/device.dart';
import 'scenarios/episodes.dart';
import 'scenarios/home.dart';
import 'scenarios/offline_processing.dart';
import 'scenarios/imports.dart';
import 'scenarios/memories.dart';
import 'scenarios/onboarding.dart';
import 'scenarios/review.dart';
import 'scenarios/search.dart';
import 'scenarios/settings.dart';
import 'scenarios/settings_pages.dart';
import 'scenarios/speaker_labels.dart';
import 'scenarios/states.dart';
import 'scenarios/tasks.dart';
import 'scenarios/transcript_player.dart';
import 'scenarios/trial_reminder.dart';

final auditSuite = AuditSuite(
  name: 'current',
  providers: defaultAuditProviders,
  theme: buildOmiTheme,
  scenarios: [
    ...settingsScenarios,
    ...settingsPagesScenarios,
    ...importsScenarios,
    ...homeScenarios,
    ...captureScenarios,
    ...deviceScenarios,
    ...episodeScenarios,
    ...conversationsScenarios,
    ...offlineProcessingScenarios,
    ...speakerLabelScenarios,
    ...reviewScenarios,
    ...conversationDetailScenarios,
    ...transcriptPlayerScenarios,
    ...trialReminderScenarios,
    ...memoriesScenarios,
    ...tasksScenarios,
    ...chatScenarios,
    ...searchScenarios,
    ...appsScenarios,
    ...chatAppsScenarios,
    ...onboardingScenarios,
    ...authScenarios,
    ...statesScenarios,
  ],
);
