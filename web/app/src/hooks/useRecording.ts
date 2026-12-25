'use client';

import { useEffect, useRef, useCallback } from 'react';
import {
  useRecordingContext,
  TranscriptSegment,
  type AudioMode,
} from '@/components/recording/RecordingContext';
import { createAudioCapture, isAudioCaptureSupported } from '@/lib/audioCapture';
import { useToast } from '@/components/ui/Toast';
import { PostHogManager } from '@/lib/analytics/posthog';
import { createTranscriptionSocket, unsavedAudioNotice } from '@/lib/transcriptionSocket';
import { finalizeConversationById, getTranscriptionPreferences } from '@/lib/api';
import { applyLiveTranscriptSegment } from '@/lib/transcriptSegments';

/** True restores three quick retries, then stop. */
const killSwitchFlag = 'web-recorder-reconnect-disabled';

interface RecordingAttempt {
  socket: ReturnType<typeof createTranscriptionSocket> | null;
  capture: ReturnType<typeof createAudioCapture> | null;
  timer: ReturnType<typeof setInterval> | null;
  conversationId: string | null;
  started: boolean;
  paused: boolean;
}

/**
 * Hook to manage recording lifecycle.
 * Must be used within a RecordingProvider.
 * This hook connects to the context and manages audio capture + WebSocket.
 */
export function useRecording() {
  const context = useRecordingContext();
  const { showToast } = useToast();
  const {
    state,
    audioMode,
    segments,
    isBatchSession,
    duration,
    micLevel,
    systemLevel,
    error,
    isWidgetExpanded,
    setWidgetExpanded,
    setState,
    setSegments,
    setBatchSession,
    setReconnecting,
    setDuration,
    setMicLevel,
    setSystemLevel,
    setError,
    setAudioMode,
    startRecordingRef,
    pauseRecordingRef,
    resumeRecordingRef,
    stopRecordingRef,
    // Shared refs from context - these persist across component mounts/unmounts
    audioCaptureRef,
    transcriptionSocketRef,
    durationIntervalRef,
    startTimeRef,
  } = context;

  // Local ref for preventing state updates after unmount (this one is local since it's component-specific)
  const isMountedRef = useRef<boolean>(true);
  const attemptRef = useRef<RecordingAttempt | null>(null);

  // Use attempt-owned resources: late startup cleanup must never stop a replacement.
  const release = useCallback(
    (attempt: RecordingAttempt) => {
      if (attempt.timer) clearInterval(attempt.timer);
      attempt.capture?.stop();
      attempt.socket?.disconnect();
      if (audioCaptureRef.current === attempt.capture) audioCaptureRef.current = null;
      if (transcriptionSocketRef.current === attempt.socket)
        transcriptionSocketRef.current = null;
      if (durationIntervalRef.current === attempt.timer)
        durationIntervalRef.current = null;
    },
    [audioCaptureRef, transcriptionSocketRef, durationIntervalRef],
  );

  // Start recording
  const startRecording = useCallback(
    async (overrideMode?: AudioMode) => {
      if (attemptRef.current) return;
      if (!isAudioCaptureSupported()) {
        setError('Audio recording is not supported in this browser');
        return;
      }

      // Use override mode if provided, otherwise use context audioMode
      const effectiveMode = overrideMode ?? audioMode;

      // Claim ownership before any await, including preferences and permissions.
      const attempt: RecordingAttempt = {
        socket: null,
        capture: null,
        timer: null,
        conversationId: null,
        started: false,
        paused: false,
      };
      attemptRef.current = attempt;
      const isCurrent = () => isMountedRef.current && attemptRef.current === attempt;
      setState('initializing');
      setSegments([]);
      setBatchSession(false);
      setDuration(0);
      setError(null);
      startTimeRef.current = Date.now();

      try {
        // Fetch user's transcription preferences to get language and single_language_mode
        // If single_language_mode is true, we must send the specific language (not 'multi')
        // to avoid the backend falling back to English
        let language = 'multi';
        const reconnectDisabled = PostHogManager.isFeatureEnabled(killSwitchFlag);
        try {
          const prefs = await getTranscriptionPreferences();
          // Use user's language if set, or 'multi' for multi-language detection
          // When single_language_mode is true, the backend needs the specific language
          language = prefs.language || 'multi';
        } catch (langErr) {
          console.warn(
            'Failed to fetch transcription preferences, using multi:',
            langErr,
          );
        }

        const surviveOutages = !(await reconnectDisabled);
        if (!isCurrent()) return;

        // Create transcription socket
        const clientConversationId = crypto.randomUUID();
        attempt.conversationId = clientConversationId;
        const socket = createTranscriptionSocket({
          language,
          clientConversationId,
          surviveOutages,
          onReconnecting: () => {
            if (isCurrent()) setReconnecting(true);
          },
          onOutageEnd: (report) => {
            setReconnecting(false);
            PostHogManager.track('Recording Outage Ended', {
              outcome: report.outcome,
              outage_seconds: Math.round(report.outageSeconds),
              delivered_seconds: Math.round(report.deliveredSeconds),
              unsaved_seconds: Math.round(report.unsavedSeconds),
            });
            // A failed outage reports its loss through onError below.
            const notice = unsavedAudioNotice(report.unsavedSeconds);
            if (notice && report.outcome === 'recovered')
              showToast(`Reconnected. ${notice}`, 'error', 0);
            if (notice && report.outcome === 'stopped')
              showToast(`Recording stopped while reconnecting. ${notice}`, 'error', 0);
          },
          onSegment: (segment: TranscriptSegment) => {
            if (!isCurrent()) return;
            // Bound the live UI list so ~1h sessions do not freeze Chrome (#5399).
            // Server audio still holds the full session for finalize-on-stop.
            setSegments((prev) => applyLiveTranscriptSegment(prev, segment));
          },
          onServerBatch: (isBatch) => {
            if (isCurrent()) setBatchSession(isBatch);
          },
          onConversationSession: (conversationId) => {
            if (isCurrent()) attempt.conversationId = conversationId;
          },
          onError: (err) => {
            if (!isCurrent()) return;
            console.error('Transcription socket error:', err);
            // Socket errors mean audio is no longer reaching transcription: stop and say so
            // instead of showing "recording" while the transcript silently drops.
            setError(err);
            // The recording page hides `error` once idle, so the reason needs a toast.
            if (surviveOutages) showToast(err, 'error', 0);
            attemptRef.current = null;
            release(attempt);
            setMicLevel(0);
            setSystemLevel(0);
            setState('idle');
            setBatchSession(false);
          },
          onConnected: () => {
            // Socket connected
          },
          onDisconnected: () => {
            // Surface disconnects that leave recording "alive" while audio drops
            // (#5399 / #10941). Token-refresh close events are ignored inside the socket.
            if (!isCurrent()) return;
            console.warn(
              'Transcription socket disconnected while recording may still be active',
            );
          },
        });

        attempt.socket = socket;
        transcriptionSocketRef.current = socket;

        // Connect WebSocket
        await socket.connect();
        if (!isCurrent()) {
          release(attempt);
          return;
        }

        // Create audio capture
        const audioCapture = createAudioCapture({
          mode: effectiveMode,
          onAudioData: (pcmData) => {
            if (isCurrent()) socket.sendAudio(pcmData);
          },
          onMicLevel: (level) => {
            if (isCurrent()) setMicLevel(level);
          },
          onSystemLevel: (level) => {
            if (isCurrent()) setSystemLevel(level);
          },
          onError: (err) => {
            if (!isCurrent()) return;
            setError(err);
            if (attempt.started) showToast(err, 'error', 0);
          },
          onMicrophoneLost: () => {
            if (!isCurrent()) return;
            const message =
              'Recording stopped because the microphone was disconnected. Reconnect it and start again.';
            setError(message);
            showToast(message, 'error', 0);
            void stopRecordingRef.current?.();
          },
        });

        attempt.capture = audioCapture;
        audioCaptureRef.current = audioCapture;

        // Start audio capture
        await audioCapture.start();
        if (!isCurrent()) {
          release(attempt);
          return;
        }
        attempt.started = true;

        // Start duration timer
        attempt.timer = durationIntervalRef.current = setInterval(() => {
          if (!isCurrent() || attempt.paused) return;
          const elapsed = Math.floor((Date.now() - startTimeRef.current) / 1000);
          setDuration(elapsed);
        }, 1000);

        setState('recording');

        // Expand widget when recording starts
        setWidgetExpanded(true);
      } catch (err) {
        const current = isCurrent();
        if (current) attemptRef.current = null;
        release(attempt);
        if (!current) return;
        console.error('Failed to start recording:', err);
        const message = err instanceof Error ? err.message : 'Failed to start recording';
        setError(message);
        setState('idle');
        setBatchSession(false);
      }
    },
    [
      audioMode,
      release,
      setState,
      setSegments,
      setBatchSession,
      setDuration,
      setError,
      setMicLevel,
      setSystemLevel,
      setWidgetExpanded,
      setReconnecting,
      showToast,
      startTimeRef,
      stopRecordingRef,
    ],
  );

  // Pause recording
  const pauseRecording = useCallback(() => {
    if (state !== 'recording') return;

    if (audioCaptureRef.current) {
      audioCaptureRef.current.pause();
    }

    if (attemptRef.current) attemptRef.current.paused = true;

    setState('paused');
    setMicLevel(0);
    setSystemLevel(0);
  }, [state, setState, setMicLevel, setSystemLevel]);

  // Resume recording
  const resumeRecording = useCallback(() => {
    if (state !== 'paused') return;

    if (audioCaptureRef.current) {
      audioCaptureRef.current.resume();
    }

    if (attemptRef.current) attemptRef.current.paused = false;

    // Adjust start time to account for pause
    startTimeRef.current = Date.now() - duration * 1000;

    setState('recording');
  }, [state, duration, setState]);

  // Stop recording
  const stopRecording = useCallback(async () => {
    const attempt = attemptRef.current;
    if (!attempt) return;
    attemptRef.current = null;
    release(attempt);

    // Reset levels and state immediately - user can start a new recording
    setMicLevel(0);
    setSystemLevel(0);
    setState('idle');
    setBatchSession(false);

    // Process this web conversation by ID — never the shared Redis pointer (#5388).
    if (!attempt.started || !attempt.conversationId) return;
    const finalize = finalizeConversationById(attempt.conversationId);
    finalize
      .then(() => {
        // Conversation processed - could show a toast notification here
      })
      .catch((err) => {
        console.error('Failed to process conversation:', err);
        // Optionally show an error toast here
      });
  }, [release, setState, setMicLevel, setSystemLevel, setBatchSession]);

  // Register action handlers with context
  // The root controller stays mounted across route navigation.
  useEffect(() => {
    startRecordingRef.current = startRecording;
    pauseRecordingRef.current = pauseRecording;
    resumeRecordingRef.current = resumeRecording;
    stopRecordingRef.current = stopRecording;
  }, [
    startRecording,
    pauseRecording,
    resumeRecording,
    stopRecording,
    startRecordingRef,
    pauseRecordingRef,
    resumeRecordingRef,
    stopRecordingRef,
  ]);

  // Track mounted state for this hook instance
  // The root controller survives route navigation; provider teardown retires its attempt.
  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      const attempt = attemptRef.current;
      attemptRef.current = null;
      if (attempt) release(attempt);
    };
  }, [release]);

  // Warn before closing tab during recording and cleanup on page hide
  useEffect(() => {
    const handleBeforeUnload = (e: BeforeUnloadEvent) => {
      if (state === 'recording' || state === 'paused') {
        e.preventDefault();
        e.returnValue = 'Recording in progress. Are you sure you want to leave?';
        return e.returnValue;
      }
    };

    // Cleanup resources when page is actually hidden/closed
    const handlePageHide = () => {
      const attempt = attemptRef.current;
      attemptRef.current = null;
      if (attempt) release(attempt);
      setState('idle');
      setBatchSession(false);
      setMicLevel(0);
      setSystemLevel(0);
    };

    window.addEventListener('beforeunload', handleBeforeUnload);
    window.addEventListener('pagehide', handlePageHide);
    return () => {
      window.removeEventListener('beforeunload', handleBeforeUnload);
      window.removeEventListener('pagehide', handlePageHide);
    };
  }, [state, release, setState, setMicLevel, setSystemLevel, setBatchSession]);

  return {
    // State
    state,
    audioMode,
    segments,
    isBatchSession,
    duration,
    micLevel,
    systemLevel,
    error,
    isWidgetExpanded,

    // Actions
    setAudioMode,
    startRecording,
    pauseRecording,
    resumeRecording,
    stopRecording,
    setWidgetExpanded,
    clearError: context.clearError,

    // Computed
    isRecording: state === 'recording',
    isPaused: state === 'paused',
    isIdle: state === 'idle',
    isInitializing: state === 'initializing',
    isProcessing: state === 'processing',
  };
}
