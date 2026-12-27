import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/sockets/pure_polling.dart' show SttBufferingReason;

/// What a live or just-finished capture is doing, as the reader should see it (hub audit #25).
///
/// The in-progress card on the conversations list, the capturing page and the processing page all
/// name a state through [captureStateLabel], so the same moment never has two names:
///
/// | State                        | Label                        | When                                           |
/// |------------------------------|------------------------------|------------------------------------------------|
/// | [listening]                  | Listening                    | live capture with live transcription           |
/// | [capturing]                  | Capturing                    | live capture from a camera device (photos)     |
/// | [recording]                  | Recording                    | audio saved for later (no live transcription)  |
/// | [paused]                     | Paused                       | the reader paused, or the OS interrupted audio (a call, another app) |
/// | [pausePending]               | Waiting for device…          | the reader paused, but the pendant has not confirmed it and may still record |
/// | [resumePending]              | Waiting for device…          | the reader resumed, but the pendant has not confirmed it and may still be muted |
/// | [muted]                      | Muted                        | the device's mic is muted                      |
/// | [connecting]                 | Connecting…                  | a pendant link is being verified before it can claim Listening |
/// | [noAudio]                    | No audio from pendant        | the pendant is connected but its audio never arrived and recovery is exhausted |
/// | [reconnecting]               | Reconnecting…                | the transcription connection dropped and is being restored |
/// | [bufferingOffline]           | Offline, buffering (· 3m)    | a custom speech endpoint is unreachable; audio is kept locally |
/// | [checkSttKey]                | Check API key                | a custom speech endpoint turned down its key or address; audio is kept locally |
/// | [sttAudioRefused]            | Some audio not transcribed   | a custom speech endpoint refused a piece of audio, which is not sent again |
/// | [phoneWarm]                  | Phone warm, pausing          | on-device transcription is waiting for the phone to cool; audio is kept |
/// | [transcriptionUnavailable]   | Not transcribing             | the server said live transcription cannot run; the WAL keeps recording regardless — the recovery banner carries the full outage sentence |
/// | [processing]                 | Processing                   | capture ended; the conversation is being made  |
///
/// An audio-session interruption is **Paused**, not Reconnecting: nothing is reconnecting, the OS
/// took the microphone.
enum CaptureDisplayState {
  listening,
  capturing,
  recording,
  paused,
  pausePending,
  resumePending,
  muted,
  connecting,
  noAudio,
  reconnecting,
  bufferingOffline,
  checkSttKey,
  sttAudioRefused,
  phoneWarm,
  transcriptionUnavailable,
  processing,
}

/// The one label for [state]. [bufferingFor] adds the elapsed minutes to [CaptureDisplayState.bufferingOffline].
/// [transcriptionUnavailable] is the short "Not transcribing": a heading, not the whole story — the
/// full outage sentence (recording continues, processes later) lives only in the recovery banner
/// and the Home card's details sheet, so one moment never states itself twice.
String captureStateLabel(
  AppLocalizations l10n,
  CaptureDisplayState state, {
  Duration? bufferingFor,
}) {
  switch (state) {
    case CaptureDisplayState.listening:
      return l10n.listening;
    case CaptureDisplayState.capturing:
      return l10n.capturing;
    case CaptureDisplayState.recording:
      return l10n.recording;
    case CaptureDisplayState.paused:
      return l10n.paused;
    case CaptureDisplayState.pausePending || CaptureDisplayState.resumePending:
      return l10n.waitingForDevice;
    case CaptureDisplayState.muted:
      return l10n.muted;
    case CaptureDisplayState.connecting:
      return l10n.captureConnecting;
    case CaptureDisplayState.noAudio:
      return l10n.captureNoAudioFromPendant;
    case CaptureDisplayState.reconnecting:
      return l10n.reconnecting;
    case CaptureDisplayState.bufferingOffline:
      final minutes = bufferingFor?.inMinutes ?? 0;
      return minutes < 1 ? l10n.captureOfflineBuffering : l10n.captureOfflineBufferingFor(minutes);
    case CaptureDisplayState.checkSttKey:
      return l10n.captureCheckSttKey;
    case CaptureDisplayState.sttAudioRefused:
      return l10n.captureSttAudioRefused;
    case CaptureDisplayState.phoneWarm:
      return l10n.capturePhoneWarm;
    case CaptureDisplayState.transcriptionUnavailable:
      return l10n.captureNotTranscribing;
    case CaptureDisplayState.processing:
      return l10n.processing;
  }
}

/// What the Home live card says for a state: a short [status] (line 1, must fit one line at 320pt
/// and 1.3x text in English), an optional [detail] (line 2, after the timer), and for a problem
/// the [explanation] a details sheet shows. Home shows only [status] and [detail]. Colour stays neutral: audio is still being kept, so none of these is a warning. Only
/// [CaptureDisplayState.noAudio], where audio is being lost, takes the warning colour.
class CaptureCardCopy {
  const CaptureCardCopy(this.status, {this.detail, this.explanation});

  final String status;
  final String? detail;
  final String? explanation;

  bool get hasExplanation => explanation != null;
}

/// Why phone capture reads `RecordingState.interrupted`. The controller sets it for an OS audio
/// interruption (a call, Siri, another app: `isCallActive`), for a silent-mic stall and its
/// restart, and when the transcription socket closes. Only the first is the microphone being
/// taken; the others are capture recovering on its own. A pause the reader chose wins over all of
/// them, so Resume stays offered if an interruption lands on a paused recording.
enum CaptureInterruption { none, micTaken, recovering }

CaptureInterruption captureInterruption({
  required bool interrupted,
  required bool readerPaused,
  required bool osHoldsMic,
}) {
  if (!interrupted || readerPaused) return CaptureInterruption.none;
  return osHoldsMic ? CaptureInterruption.micTaken : CaptureInterruption.recovering;
}

/// The Home card's copy for [state]. [micTaken] marks a pause the OS or another app caused (not
/// the reader), which is a problem with an explanation rather than a plain Paused. For
/// [CaptureDisplayState.reconnecting], [socketDown] says the transcription connection is what is
/// being restored while the microphone keeps recording; otherwise the microphone itself is
/// restarting (a stall), so the card claims neither.
CaptureCardCopy captureCardCopy(
  AppLocalizations l10n,
  CaptureDisplayState state, {
  bool micTaken = false,
  bool socketDown = true,
}) {
  switch (state) {
    case CaptureDisplayState.paused when micTaken:
      return CaptureCardCopy(l10n.paused,
          detail: l10n.captureMicInUseElsewhere, explanation: l10n.captureMicInterruptedDetail);
    case CaptureDisplayState.pausePending:
      return CaptureCardCopy(l10n.waitingForDevice, detail: l10n.captureStillRecording);
    case CaptureDisplayState.noAudio:
      // The pendant link is there but its audio never arrived and recovery is
      // exhausted; the explanation says what the reader can do about it.
      return CaptureCardCopy(l10n.captureNoAudioFromPendant,
          detail: l10n.captureNoAudioDetail, explanation: l10n.captureIngressNeedsReconnectExplanation);
    case CaptureDisplayState.reconnecting when !socketDown:
      return CaptureCardCopy(l10n.reconnecting);
    case CaptureDisplayState.reconnecting:
      return CaptureCardCopy(l10n.reconnecting,
          detail: l10n.captureStillRecording, explanation: l10n.transcriptionPausedReconnecting);
    case CaptureDisplayState.bufferingOffline:
      return CaptureCardCopy(l10n.offline,
          detail: l10n.captureAudioSavedTranscribesLater, explanation: l10n.captureCustomSttUnreachableDetail);
    case CaptureDisplayState.checkSttKey:
      return CaptureCardCopy(l10n.captureCheckSttKey, detail: l10n.captureAudioSavedTranscribesLater);
    case CaptureDisplayState.sttAudioRefused:
      return CaptureCardCopy(l10n.captureSttAudioRefused, detail: l10n.captureStillRecording);
    case CaptureDisplayState.phoneWarm:
      return CaptureCardCopy(l10n.capturePhoneWarm, detail: l10n.captureAudioSavedTranscribesLater);
    case CaptureDisplayState.transcriptionUnavailable:
      return CaptureCardCopy(l10n.captureNotTranscribing,
          detail: l10n.captureAudioSavedTranscribesLater, explanation: l10n.transcriptionUnavailableRecordingContinues);
    default:
      return CaptureCardCopy(captureStateLabel(l10n, state));
  }
}

/// Resolves the state of a live capture from the capture provider's signals, in priority order:
/// an interruption or pause, then a pendant whose audio is not arriving (a failure) or still
/// being verified (a wait), then a server-side transcription failure, then offline buffering,
/// then a dropped transcription connection, then live. [bufferingReason] names why audio is
/// buffering; without one, buffering reads as offline.
CaptureDisplayState liveCaptureDisplayState({
  bool audioInterrupted = false,
  bool paused = false,
  bool pausePending = false,
  bool resumePending = false,
  bool deviceMuted = false,
  bool pendantNoAudio = false,
  bool pendantUnverified = false,
  bool transcriptionUnavailable = false,
  Duration? bufferingFor,
  SttBufferingReason? bufferingReason,
  bool reconnecting = false,
  bool capturingPhotos = false,
}) {
  if (audioInterrupted) return CaptureDisplayState.paused;
  if (resumePending) return CaptureDisplayState.resumePending;
  if (pausePending) return CaptureDisplayState.pausePending;
  if (paused) return deviceMuted ? CaptureDisplayState.muted : CaptureDisplayState.paused;
  // A pendant that owes audio and cannot get it is the capture's own problem, ahead
  // of anything the transcription connection is doing.
  if (pendantNoAudio) return CaptureDisplayState.noAudio;
  if (pendantUnverified) return CaptureDisplayState.connecting;
  if (transcriptionUnavailable) return CaptureDisplayState.transcriptionUnavailable;
  if (bufferingFor != null) {
    return switch (bufferingReason) {
      SttBufferingReason.checkKey => CaptureDisplayState.checkSttKey,
      SttBufferingReason.refused => CaptureDisplayState.sttAudioRefused,
      SttBufferingReason.phoneWarm => CaptureDisplayState.phoneWarm,
      SttBufferingReason.unreachable || null => CaptureDisplayState.bufferingOffline,
    };
  }
  if (reconnecting) return CaptureDisplayState.reconnecting;
  return capturingPhotos ? CaptureDisplayState.capturing : CaptureDisplayState.listening;
}
