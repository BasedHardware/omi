'use client';

import { useState, useRef, useEffect } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  Mic,
  Pause,
  Play,
  Square,
  ChevronDown,
  ExternalLink,
  PanelTop,
  FileText,
  Monitor,
} from 'lucide-react';
import Link from '@tschk/moonshine-next/link';
import { usePathname } from '@tschk/moonshine-next/navigation';
import { useRecordingContext } from './RecordingContext';
import type { AudioMode } from './RecordingContext';
import { LiveTranscriptCompact } from './LiveTranscript';
import { openRecordingWidget, openTranscriptWindow } from '@/lib/popout';
import { useNotificationContext } from '@/components/notifications/NotificationContext';
import { useChat } from '@/components/chat/ChatContext';
import { cn } from '@/lib/utils';
import {
  getRecordControlRightOffset,
  RECORD_CONTROL_EDGE_OFFSET,
} from '@/lib/desktopChrome';

/**
 * Format duration in seconds to MM:SS format
 */
function formatDuration(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
}

/**
 * Header recording indicator - always visible.
 * When idle: shows mic icon to start recording
 * When recording: shows timer with dropdown for controls and transcript
 */
export function HeaderRecordingIndicator() {
  const {
    state,
    audioMode,
    duration,
    segments,
    isBatchSession,
    isReconnecting,
    micLevel,
    setAudioMode,
    startRecording,
    pauseRecording,
    resumeRecording,
    stopRecording,
  } = useRecordingContext();

  const { isOpen: isNotificationOpen } = useNotificationContext();
  const { isOpen: isChatOpen } = useChat();
  const pathname = usePathname();

  const [isExpanded, setIsExpanded] = useState(false);
  const [showModeSelector, setShowModeSelector] = useState(false);
  const dropdownRef = useRef<HTMLDivElement>(null);

  // Calculate right offset based on which panels are open (panel width is ~404px each)
  const rightOffset = getRecordControlRightOffset(isChatOpen, isNotificationOpen);
  const horizontalShift = rightOffset - RECORD_CONTROL_EDGE_OFFSET;

  const isRecording = state === 'recording';
  const isPaused = state === 'paused';
  const isInitializing = state === 'initializing';
  const isIdle = state === 'idle';
  const isActive = isRecording || isPaused;

  // Close dropdown when clicking outside
  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setIsExpanded(false);
        setShowModeSelector(false);
      }
    }

    if (isExpanded || showModeSelector) {
      document.addEventListener('mousedown', handleClickOutside);
      return () => document.removeEventListener('mousedown', handleClickOutside);
    }
  }, [isExpanded, showModeSelector]);

  const handleStartRecording = () => {
    setShowModeSelector(false);
    startRecording();
  };

  const handleModeSelect = (mode: AudioMode) => {
    setAudioMode(mode);
  };

  // Starting a recording belongs to Home, so the idle affordance appears there
  // and nowhere else. The active states stay global: once something is
  // recording you must be able to stop it from wherever you have navigated to.
  if (isIdle && pathname !== '/home') return null;

  return (
    <motion.div
      className="fixed top-6 z-[9999]"
      style={{ right: RECORD_CONTROL_EDGE_OFFSET }}
      animate={{ transform: `translateX(-${horizontalShift}px)` }}
      transition={{ type: 'spring', stiffness: 300, damping: 30 }}
    >
      <div className="relative" ref={dropdownRef}>
        {/* Idle state - Start recording button */}
        {isIdle && (
          <>
            <button
              onClick={() => setShowModeSelector(!showModeSelector)}
              className={cn(
                'flex items-center gap-2 rounded-full px-4 py-2',
                'border border-stroke bg-white/[0.08]',
                'transition-colors hover:bg-white/[0.14]',
                'text-sm font-medium',
              )}
            >
              <Mic className="h-4 w-4 text-text-primary" />
              <span className="text-text-primary">Record</span>
              <ChevronDown
                className={cn(
                  'h-3.5 w-3.5 text-text-tertiary transition-transform',
                  showModeSelector && 'rotate-180',
                )}
              />
            </button>

            {/* Mode selector dropdown */}
            <AnimatePresence>
              {showModeSelector && (
                <motion.div
                  initial={{ opacity: 0, y: -10, scale: 0.95 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  exit={{ opacity: 0, y: -10, scale: 0.95 }}
                  transition={{ duration: 0.15 }}
                  className={cn(
                    'absolute right-0 top-full z-50 mt-2',
                    'w-72 rounded-xl p-4',
                    'border border-bg-tertiary bg-bg-secondary',
                    'shadow-lg shadow-black/20',
                  )}
                >
                  <h3 className="mb-3 text-sm font-medium text-text-primary">
                    Start Recording
                  </h3>

                  {/* Audio mode options */}
                  <div className="mb-4 space-y-2">
                    <button
                      onClick={() => handleModeSelect('mic-only')}
                      className={cn(
                        'flex w-full items-center gap-3 rounded-lg p-3 text-left transition-colors',
                        audioMode === 'mic-only'
                          ? 'border border-stroke bg-white/[0.08]'
                          : 'border border-transparent bg-bg-tertiary hover:bg-bg-quaternary',
                      )}
                    >
                      <div
                        className={cn(
                          'flex h-8 w-8 items-center justify-center rounded-lg',
                          audioMode === 'mic-only'
                            ? 'bg-white/[0.14]'
                            : 'bg-bg-secondary',
                        )}
                      >
                        <Mic
                          className={cn(
                            'h-4 w-4',
                            audioMode === 'mic-only'
                              ? 'text-text-primary'
                              : 'text-text-tertiary',
                          )}
                        />
                      </div>
                      <div className="min-w-0 flex-1">
                        <p
                          className={cn(
                            'text-sm font-medium',
                            audioMode === 'mic-only'
                              ? 'text-text-primary'
                              : 'text-text-primary',
                          )}
                        >
                          Microphone Only
                        </p>
                        <p className="text-xs text-text-tertiary">
                          Record from your microphone
                        </p>
                      </div>
                    </button>

                    <button
                      onClick={() => handleModeSelect('mic-and-system')}
                      className={cn(
                        'flex w-full items-center gap-3 rounded-lg p-3 text-left transition-colors',
                        audioMode === 'mic-and-system'
                          ? 'border border-stroke bg-white/[0.08]'
                          : 'border border-transparent bg-bg-tertiary hover:bg-bg-quaternary',
                      )}
                    >
                      <div
                        className={cn(
                          'flex h-8 w-8 items-center justify-center rounded-lg',
                          audioMode === 'mic-and-system'
                            ? 'bg-white/[0.14]'
                            : 'bg-bg-secondary',
                        )}
                      >
                        <Monitor
                          className={cn(
                            'h-4 w-4',
                            audioMode === 'mic-and-system'
                              ? 'text-text-primary'
                              : 'text-text-tertiary',
                          )}
                        />
                      </div>
                      <div className="min-w-0 flex-1">
                        <p
                          className={cn(
                            'text-sm font-medium',
                            audioMode === 'mic-and-system'
                              ? 'text-text-primary'
                              : 'text-text-primary',
                          )}
                        >
                          Mic + System Audio
                        </p>
                        <p className="text-xs text-text-tertiary">
                          Record both mic and system audio
                        </p>
                      </div>
                    </button>
                  </div>

                  {/* Start button */}
                  <button
                    onClick={handleStartRecording}
                    className={cn(
                      'w-full rounded-lg px-4 py-2.5 font-medium',
                      'bg-text-primary text-bg-primary hover:opacity-90',
                      'flex items-center justify-center gap-2 transition-colors',
                    )}
                  >
                    <Mic className="h-4 w-4" />
                    <span>Start Recording</span>
                  </button>
                </motion.div>
              )}
            </AnimatePresence>
          </>
        )}

        {/* Initializing state */}
        {isInitializing && (
          <div
            className={cn(
              'flex items-center gap-2 rounded-full px-3 py-1.5',
              'border border-bg-tertiary bg-bg-secondary',
              'text-sm font-medium',
            )}
          >
            <motion.div
              className="h-4 w-4 rounded-full border-2 border-text-primary border-t-transparent"
              animate={{ rotate: 360 }}
              transition={{ duration: 1, repeat: Infinity, ease: 'linear' }}
            />
            <span className="text-text-secondary">Starting...</span>
          </div>
        )}

        {/* Recording/Paused state */}
        {isActive && (
          <>
            <button
              onClick={() => setIsExpanded(!isExpanded)}
              className={cn(
                'flex items-center gap-2 rounded-full px-3 py-1.5',
                'border border-bg-tertiary bg-bg-secondary',
                'transition-colors hover:bg-bg-tertiary',
                'text-sm font-medium',
              )}
            >
              {/* Recording dot */}
              {isRecording && (
                <motion.div
                  className="h-2 w-2 rounded-full bg-error"
                  animate={{ opacity: [1, 0.5, 1] }}
                  transition={{ duration: 1, repeat: Infinity }}
                />
              )}
              {isPaused && <div className="h-2 w-2 rounded-full bg-yellow-500" />}

              {isReconnecting && (
                <span className="text-text-secondary">Reconnecting</span>
              )}

              {/* Timer */}
              <span className="font-mono tabular-nums text-text-primary">
                {formatDuration(duration)}
              </span>

              {/* Chevron */}
              <ChevronDown
                className={cn(
                  'h-4 w-4 text-text-tertiary transition-transform',
                  isExpanded && 'rotate-180',
                )}
              />
            </button>

            {/* Expanded dropdown */}
            <AnimatePresence>
              {isExpanded && (
                <motion.div
                  initial={{ opacity: 0, y: -10, scale: 0.95 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  exit={{ opacity: 0, y: -10, scale: 0.95 }}
                  transition={{ duration: 0.15 }}
                  className={cn(
                    'absolute right-0 top-full z-50 mt-2',
                    'w-80 rounded-xl p-4',
                    'border border-bg-tertiary bg-bg-secondary',
                    'shadow-lg shadow-black/20',
                  )}
                >
                  {/* Header */}
                  <div className="mb-3 flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      {isRecording && (
                        <motion.div
                          className="h-2.5 w-2.5 rounded-full bg-error"
                          animate={{ opacity: [1, 0.5, 1] }}
                          transition={{ duration: 1, repeat: Infinity }}
                        />
                      )}
                      {isPaused && (
                        <div className="h-2.5 w-2.5 rounded-full bg-yellow-500" />
                      )}
                      <span className="text-sm font-medium text-text-primary">
                        {isReconnecting
                          ? 'Reconnecting'
                          : isRecording
                          ? 'Recording'
                          : 'Paused'}
                      </span>
                    </div>
                    <span className="font-mono text-lg tabular-nums text-text-primary">
                      {formatDuration(duration)}
                    </span>
                  </div>

                  {/* Level meter */}
                  <div className="mb-4">
                    <div className="flex items-center gap-2">
                      <Mic className="h-3 w-3 text-text-quaternary" />
                      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-bg-tertiary">
                        <motion.div
                          className="h-full rounded-full bg-text-primary"
                          initial={{ width: 0 }}
                          animate={{ width: `${Math.min(100, micLevel * 100)}%` }}
                          transition={{ duration: 0.1 }}
                        />
                      </div>
                    </div>
                  </div>

                  {/* Compact transcript */}
                  <div className="mb-4 max-h-32 overflow-y-auto">
                    <LiveTranscriptCompact
                      segments={segments}
                      isBatchSession={isBatchSession}
                      maxItems={3}
                    />
                  </div>

                  {/* Controls */}
                  <div className="flex items-center justify-between border-t border-bg-tertiary pt-3">
                    <div className="flex items-center gap-2">
                      {/* Pause/Resume */}
                      <button
                        onClick={isPaused ? resumeRecording : pauseRecording}
                        className={cn(
                          'rounded-lg p-2 transition-colors',
                          'bg-bg-tertiary text-text-primary hover:bg-bg-quaternary',
                        )}
                        title={isPaused ? 'Resume' : 'Pause'}
                      >
                        {isPaused ? (
                          <Play className="h-4 w-4" />
                        ) : (
                          <Pause className="h-4 w-4" />
                        )}
                      </button>

                      {/* Stop */}
                      <button
                        onClick={() => {
                          stopRecording();
                          setIsExpanded(false);
                        }}
                        className={cn(
                          'rounded-lg p-2 transition-colors',
                          'bg-error/10 text-error hover:bg-error/20',
                        )}
                        title="Stop recording"
                      >
                        <Square className="h-4 w-4 fill-current" />
                      </button>
                    </div>

                    {/* View full / Pop-out options */}
                    <div className="flex items-center gap-1">
                      {/* Pop-out widget */}
                      <button
                        onClick={() => {
                          openRecordingWidget();
                        }}
                        className={cn(
                          'rounded-lg p-2 transition-colors',
                          'text-text-tertiary hover:text-text-primary',
                          'hover:bg-bg-tertiary',
                        )}
                        title="Pop-out widget"
                      >
                        <PanelTop className="h-4 w-4" />
                      </button>

                      {/* Pop-out transcript */}
                      <button
                        onClick={() => {
                          openTranscriptWindow();
                        }}
                        className={cn(
                          'rounded-lg p-2 transition-colors',
                          'text-text-tertiary hover:text-text-primary',
                          'hover:bg-bg-tertiary',
                        )}
                        title="Pop-out transcript"
                      >
                        <FileText className="h-4 w-4" />
                      </button>

                      {/* View full page */}
                      <Link
                        href="/record"
                        onClick={() => setIsExpanded(false)}
                        className={cn(
                          'rounded-lg p-2 transition-colors',
                          'text-text-tertiary hover:text-text-primary',
                          'hover:bg-bg-tertiary',
                        )}
                        title="View full page"
                      >
                        <ExternalLink className="h-4 w-4" />
                      </Link>
                    </div>
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </>
        )}
      </div>
    </motion.div>
  );
}
