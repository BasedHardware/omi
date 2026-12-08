// Synthetic native acceptance target for the home-empty-listening-hint flag: a new account with
// nothing listed. No account, auth session, backend or pendant.
//   HOME_EMPTY_LISTENING=true   an Omi capture is live (Listening row); false: nothing captures
//   HOME_EMPTY_HINT=true        the flag's answer
//   HOME_EMPTY_DARK=true        dark theme
import 'package:flutter/material.dart';
import 'package:marionette_flutter/marionette_flutter.dart';
import 'package:provider/provider.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/conversations/home_rows_health.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/experiments/home_empty_listening_hint.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../test/helpers/home_fixture_env.dart';
import '../test/support/typed_conversation_screen.dart';

class _LiveCapture extends CaptureProvider {
  _LiveCapture()
      : super(
            externalActions: const NoopCaptureExternalActions(),
            inProgressConversationLoader: () async {},
            localSegmentStore: LocalSegmentStore.disabled());
  @override
  String? get liveCaptureSource => 'omi';
  @override
  bool get pendantCaptureVerified => true;
}

Future<void> main() async {
  MarionetteBinding.ensureInitialized();
  Env.init(HomeFixtureEnv());
  Env.overrideApiBaseUrl('');
  PlatformManager.initializeForLocalHarness();
  HomeRowsHealth.report = (_) {};
  const listening = bool.fromEnvironment('HOME_EMPTY_LISTENING', defaultValue: true);
  const hint = bool.fromEnvironment('HOME_EMPTY_HINT', defaultValue: true);
  const dark = bool.fromEnvironment('HOME_EMPTY_DARK');
  HomeEmptyListeningHint.debugSetFlag(hint);
  if (dark) OmiColors.active = OmiColors.forBrightness(Brightness.dark);
  final conversations = ConversationProvider(isSignedIn: () => false)
    ..isLoadingConversations = false
    ..conversations = []
    ..groupConversationsByDate();
  final home = await buildTypedConversationScreen(conversations,
      captureProvider: listening ? _LiveCapture() : null,
      theme: buildOmiTheme(brightness: dark ? Brightness.dark : Brightness.light));
  runApp(MultiProvider(providers: [
    ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
    ChangeNotifierProvider(create: (_) => ConnectivityProvider()),
  ], child: home));
}
