import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/capture_state_labels.dart';
import 'package:omi/pages/episodes/episode_presentation.dart';
import 'package:omi/services/sockets/pure_polling.dart' show SttBufferingReason;

void main() {
  final l10n = lookupAppLocalizations(const Locale('en'));

  group('liveCaptureDisplayState', () {
    test('an audio interruption is Paused, never Reconnecting', () {
      final state = liveCaptureDisplayState(audioInterrupted: true, reconnecting: true);
      expect(state, CaptureDisplayState.paused);
      expect(captureStateLabel(l10n, state), 'Paused');
    });

    test('a paused device is Muted, a paused phone is Paused', () {
      expect(liveCaptureDisplayState(paused: true, deviceMuted: true), CaptureDisplayState.muted);
      expect(liveCaptureDisplayState(paused: true), CaptureDisplayState.paused);
    });

    test('a pause the pendant has not confirmed never reads Paused', () {
      final state = liveCaptureDisplayState(paused: true, pausePending: true);
      expect(captureStateLabel(l10n, state), 'Waiting for device…');
      expect(captureCardCopy(l10n, state).detail, 'Still recording');
    });

    test('a Resume the pendant has not confirmed reads neither Paused nor recording', () {
      final state = liveCaptureDisplayState(paused: true, pausePending: true, resumePending: true);
      expect(captureStateLabel(l10n, state), 'Waiting for device…');
      expect(captureCardCopy(l10n, state).detail, isNull);
      expect(EpisodePresentation.isListening(state), isFalse);
    });

    test('a server-side failure outranks buffering and reconnecting', () {
      expect(
        liveCaptureDisplayState(
          transcriptionUnavailable: true,
          bufferingFor: const Duration(minutes: 2),
          reconnecting: true,
        ),
        CaptureDisplayState.transcriptionUnavailable,
      );
    });

    test('buffering is named by its reason; without one it reads as offline', () {
      const since = Duration(minutes: 2);
      expect(liveCaptureDisplayState(bufferingFor: since), CaptureDisplayState.bufferingOffline);
      expect(liveCaptureDisplayState(bufferingFor: since, bufferingReason: SttBufferingReason.unreachable),
          CaptureDisplayState.bufferingOffline);
      expect(liveCaptureDisplayState(bufferingFor: since, bufferingReason: SttBufferingReason.checkKey),
          CaptureDisplayState.checkSttKey);
      expect(liveCaptureDisplayState(bufferingFor: since, bufferingReason: SttBufferingReason.refused),
          CaptureDisplayState.sttAudioRefused);
      expect(liveCaptureDisplayState(bufferingFor: since, bufferingReason: SttBufferingReason.phoneWarm),
          CaptureDisplayState.phoneWarm);
      // A reason with no buffering is stale and changes nothing.
      expect(liveCaptureDisplayState(bufferingReason: SttBufferingReason.checkKey), CaptureDisplayState.listening);
      // A server-side outage still outranks every buffering reason.
      expect(
        liveCaptureDisplayState(
            transcriptionUnavailable: true, bufferingFor: since, bufferingReason: SttBufferingReason.phoneWarm),
        CaptureDisplayState.transcriptionUnavailable,
      );
    });

    test('live capture is Listening, or Capturing with photos', () {
      expect(liveCaptureDisplayState(), CaptureDisplayState.listening);
      expect(liveCaptureDisplayState(capturingPhotos: true), CaptureDisplayState.capturing);
    });
  });

  test('every state has one localized label', () {
    for (final state in CaptureDisplayState.values) {
      expect(captureStateLabel(l10n, state, bufferingFor: const Duration(minutes: 3)), isNotEmpty);
    }
    expect(captureStateLabel(l10n, CaptureDisplayState.processing), 'Processing');
    expect(captureStateLabel(l10n, CaptureDisplayState.bufferingOffline), 'Offline, buffering');
    expect(
      captureStateLabel(l10n, CaptureDisplayState.bufferingOffline, bufferingFor: const Duration(minutes: 3)),
      'Offline, buffering · 3 min',
    );
  });

  test('the transcription outage is named by the short heading, not the sentence', () {
    expect(
      captureStateLabel(l10n, CaptureDisplayState.transcriptionUnavailable),
      'Not transcribing',
    );
  });

  test('the Home card: a short status, the consequence, and an explanation for problems only', () {
    final outage = captureCardCopy(l10n, CaptureDisplayState.transcriptionUnavailable);
    expect(outage.status, 'Not transcribing');
    expect(outage.detail, 'Audio saved, transcribes later');
    expect(outage.explanation, l10n.transcriptionUnavailableRecordingContinues);
    expect(outage.hasExplanation, isTrue);

    final reconnecting = captureCardCopy(l10n, CaptureDisplayState.reconnecting);
    expect(reconnecting.status, 'Reconnecting…');
    expect(reconnecting.detail, 'Still recording');
    expect(reconnecting.hasExplanation, isTrue);

    expect(captureCardCopy(l10n, CaptureDisplayState.bufferingOffline).status, 'Offline');

    final key = captureCardCopy(l10n, CaptureDisplayState.checkSttKey);
    expect(key.status, 'Check API key');
    expect(key.detail, 'Audio saved, transcribes later');
    final refused = captureCardCopy(l10n, CaptureDisplayState.sttAudioRefused);
    expect(refused.status, 'Some audio not transcribed');
    expect(refused.detail, 'Still recording');
    final warm = captureCardCopy(l10n, CaptureDisplayState.phoneWarm);
    expect(warm.status, 'Phone warm, pausing');
    expect(warm.detail, 'Audio saved, transcribes later');

    // A pause the reader chose is not a problem; one the OS forced is explained.
    final userPause = captureCardCopy(l10n, CaptureDisplayState.paused);
    expect(userPause.status, 'Paused');
    expect(userPause.hasExplanation, isFalse);
    final micTaken = captureCardCopy(l10n, CaptureDisplayState.paused, micTaken: true);
    expect(micTaken.status, 'Paused');
    expect(micTaken.detail, 'Mic in use by another app');
    expect(micTaken.hasExplanation, isTrue);

    expect(captureCardCopy(l10n, CaptureDisplayState.listening).hasExplanation, isFalse);

    // Reconnecting with the socket up is the microphone restarting: no "Still recording" claim.
    final stall = captureCardCopy(l10n, CaptureDisplayState.reconnecting, socketDown: false);
    expect(stall.detail, isNull);
    expect(stall.hasExplanation, isFalse);
  });

  test('interrupted: the OS holding the mic, capture recovering, or a reader pause that wins', () {
    expect(captureInterruption(interrupted: true, readerPaused: false, osHoldsMic: true), CaptureInterruption.micTaken);
    expect(
        captureInterruption(interrupted: true, readerPaused: false, osHoldsMic: false), CaptureInterruption.recovering);
    expect(captureInterruption(interrupted: true, readerPaused: true, osHoldsMic: true), CaptureInterruption.none);
    expect(captureInterruption(interrupted: false, readerPaused: false, osHoldsMic: true), CaptureInterruption.none);
  });
}
