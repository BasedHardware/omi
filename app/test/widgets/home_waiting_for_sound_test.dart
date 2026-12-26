// Home's live row between a new pendant connection and the first sound: it says what is awaited,
// never "Checking" and never "Listening". `--dart-define=OMI_RENDER_OUTPUT=<dir>` writes the pictures.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/capture/capture_ingress_health.dart';

import '../../integration_test/visual_audit/scenarios/capture.dart';
import '../helpers/render_shells.dart';

class _Pendant extends AuditCaptureProvider {
  _Pendant({required this.awaiting}) : super(AuditLive.pendant);

  final bool awaiting;

  @override
  bool get pendantCaptureVerified => false;

  @override
  bool get pendantAwaitingFirstAudio => awaiting;
}

CaptureIngressHealth _health(String phase, String reason, {bool subscribed = true, int lastAudioAtMs = 0}) =>
    CaptureIngressHealth(
      phase: phase,
      generation: 'g',
      reason: reason,
      validUntilMs: 0,
      subscriptionConfirmed: subscribed,
      unverifiedSinceMs: 1,
      lastAudioAtMs: lastAudioAtMs,
    );

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('only a confirmed new connection without sound awaits its first sound', () {
    expect(_health('unverified', 'fresh_link').awaitingFirstAudio, isTrue);
    expect(_health('quiet', 'fresh_subscription_quiet').awaitingFirstAudio, isTrue);

    expect(_health('unverified', 'fresh_link', subscribed: false).awaitingFirstAudio, isFalse);
    expect(_health('unverified', 'audio_evidence_expired').awaitingFirstAudio, isFalse);
    expect(_health('repairing', 'repair_confirmed').awaitingFirstAudio, isFalse);
    expect(_health('reconnecting', 'fresh_connection_requested').awaitingFirstAudio, isFalse);
    expect(_health('actionRequired', 'recovery_incomplete_budget_spent').awaitingFirstAudio, isFalse);
    expect(_health('quiet', 'budget_spent_quiet', lastAudioAtMs: 5).awaitingFirstAudio, isFalse);
  });

  for (final brightness in Brightness.values) {
    for (final awaiting in [false, true]) {
      testWidgets('Home row, awaiting $awaiting, ${brightness.name}', (tester) async {
        final capture = _Pendant(awaiting: awaiting);
        addTearDown(capture.dispose);
        await pumpHomeShell(tester, brightness: brightness, capture: capture);

        expect(find.text('Waiting for sound'), awaiting ? findsOneWidget : findsNothing);
        expect(find.text('Checking recording…'), awaiting ? findsNothing : findsOneWidget);
        expect(find.text('Connected'), findsOneWidget);
        expect(find.text('Listening'), findsNothing);
        await captureRenderFrame(tester, 'home-waiting-${awaiting ? 'after' : 'before'}-${brightness.name}');
      });
    }
  }
}
