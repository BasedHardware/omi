'use client';

import { useEffect, useState, useRef, memo } from 'react';
import { motion } from 'framer-motion';
import { Star, Check, CheckSquare, Users } from 'lucide-react';
import { cn } from '@/lib/utils';
import { isRetryNotRetryable } from '@/lib/attentionItems';
import { reprocessConversation } from '@/lib/api';
import { formatTime, formatDuration } from '@/lib/utils';
import { conversationSignals } from '@/lib/conversationTimeline';
import {
  conversationDisplayTitle,
  isTitledDeviceRecording,
} from '@/lib/conversationTitle';
import {
  isConversationProcessing,
  isFailedConversation,
  transcriptNotice,
} from '@/lib/conversationHome';
import type { Conversation } from '@/types/conversation';
import { PostHogManager } from '@/lib/analytics/posthog';

interface ConversationTileProps {
  showFailedStatus?: boolean;
  conversation: Conversation;
  onClick?: () => void;
  // Rejects when the server did not save the change, so the tile can take it back
  onStarToggle?: (id: string, starred: boolean) => Promise<void> | void;
  onConversationUpdate?: (conversation: Conversation) => void;
  onRetryResolved?: (id: string) => void;
  isSelected?: boolean;
  // Selection mode props for merge feature
  isSelectionMode?: boolean;
  isChecked?: boolean;
  onSelect?: (id: string) => void;
  isMerging?: boolean;
  // Double-click to enter selection mode
  onEnterSelectionMode?: (id: string) => void;
}

export const ConversationTile = memo(function ConversationTile({
  showFailedStatus = false,
  conversation,
  onClick,
  onStarToggle,
  onConversationUpdate,
  onRetryResolved,
  isSelected = false,
  isSelectionMode = false,
  isChecked = false,
  onSelect,
  isMerging = false,
  onEnterSelectionMode,
}: ConversationTileProps) {
  const [isStarred, setIsStarred] = useState(conversation.starred);
  const [isHovered, setIsHovered] = useState(false);
  const [isRetrying, setIsRetrying] = useState(false);
  const [retryFailed, setRetryFailed] = useState(false);
  const retryPending = useRef(false);
  const isFailed =
    conversation.home_step === 'failed' ||
    (showFailedStatus && conversation.status === 'failed');
  // One star request at a time, so a failed one puts back the value it replaced
  const starRequestPending = useRef(false);

  useEffect(() => {
    if (!starRequestPending.current) {
      setIsStarred(conversation.starred);
    }
  }, [conversation.starred]);

  const startedAt = new Date(conversation.started_at || conversation.created_at);
  const finishedAt = conversation.finished_at ? new Date(conversation.finished_at) : null;

  // Calculate duration in seconds
  const durationSeconds = finishedAt
    ? Math.round((finishedAt.getTime() - startedAt.getTime()) / 1000)
    : 0;

  const {
    excerpt: summary,
    category,
    actionItemCount,
    speakerCount,
  } = conversationSignals(conversation);

  const displayTitle = conversationDisplayTitle(conversation);
  const listening = isTitledDeviceRecording(conversation);
  const gist = conversation.structured.overview?.trim();
  const excerpt = listening
    ? gist ||
      (durationSeconds > 0
        ? `Listening · ${formatDuration(durationSeconds)}`
        : 'Listening')
    : summary;
  const notice = transcriptNotice(conversation);
  // "Couldn't transcribe" already says it all; a recording someone named still needs a line
  const noticeBody =
    notice && !(notice.gaveUp && displayTitle === notice.title) ? notice.body : null;

  const handleStarClick = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (starRequestPending.current) return;
    starRequestPending.current = true;
    const newStarred = !isStarred;
    setIsStarred(newStarred);
    PostHogManager.track('Conversation Starred', {
      conversation_id: conversation.id,
      starred: newStarred,
    });
    try {
      await onStarToggle?.(conversation.id, newStarred);
    } catch {
      // The server kept the old value, so the tile must not keep showing the new one
      setIsStarred(!newStarred);
    } finally {
      starRequestPending.current = false;
    }
  };

  const handleRetry = async (event: React.MouseEvent) => {
    event.stopPropagation();
    if (retryPending.current) return;
    retryPending.current = true;
    setIsRetrying(true);
    setRetryFailed(false);
    try {
      const updated = await reprocessConversation(conversation.id);
      setRetryFailed(isFailedConversation(updated));
      onConversationUpdate?.(updated);
    } catch (error) {
      if (isRetryNotRetryable(error) && onRetryResolved) onRetryResolved(conversation.id);
      else setRetryFailed(true);
    } finally {
      retryPending.current = false;
      setIsRetrying(false);
    }
  };

  const handleClick = () => {
    if (isSelectionMode && onSelect) {
      onSelect(conversation.id);
    } else {
      PostHogManager.track('Conversation Viewed', {
        conversation_id: conversation.id,
      });
      onClick?.();
    }
  };

  const handleDoubleClick = () => {
    // Double-click enters selection mode and selects this card
    if (!isSelectionMode && onEnterSelectionMode) {
      onEnterSelectionMode(conversation.id);
    }
  };

  return (
    <motion.div
      whileHover={listening ? undefined : { y: -2 }}
      transition={{ duration: 0.15, ease: 'easeOut' }}
      onHoverStart={() => setIsHovered(true)}
      onHoverEnd={() => setIsHovered(false)}
      onClick={listening ? undefined : handleClick}
      onDoubleClick={listening ? undefined : handleDoubleClick}
      className={cn(
        'noise-overlay group relative flex flex-col overflow-hidden rounded-card',
        listening ? 'pointer-events-none' : 'cursor-pointer',
        'border p-4 transition-all duration-150',
        'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/40',
        isChecked
          ? 'border-white/60 bg-bg-quaternary'
          : isSelected
          ? 'border-white/40 bg-bg-raised'
          : 'border-stroke bg-bg-secondary hover:border-white/20 hover:bg-bg-tertiary',
        // Merging state - dim the card
        isMerging && 'pointer-events-none opacity-50',
      )}
      tabIndex={listening ? undefined : 0}
      role={listening ? 'group' : 'button'}
      aria-label={`Conversation: ${displayTitle}`}
      aria-selected={listening ? undefined : isSelected || isChecked}
    >
      {/* Top row: Time + Star */}
      <div className="mb-2 flex items-center justify-between">
        <span className="text-[11px] tabular-nums text-text-tertiary">
          {formatTime(startedAt)}
          {durationSeconds > 0 && !listening && (
            <span className="text-text-quaternary">
              {' · '}
              {formatDuration(durationSeconds)}
            </span>
          )}
        </span>

        <button
          disabled={listening}
          aria-hidden={listening || undefined}
          onClick={handleStarClick}
          className={cn(
            'rounded-element p-0.5 transition-all duration-150',
            isStarred || isHovered ? 'opacity-100' : 'opacity-0',
            'hover:bg-bg-quaternary',
          )}
          aria-label={isStarred ? 'Unstar conversation' : 'Star conversation'}
        >
          <Star
            className={cn(
              'h-3.5 w-3.5 transition-colors',
              isStarred
                ? 'fill-text-primary text-text-primary'
                : 'text-text-quaternary hover:text-text-secondary',
            )}
          />
        </button>
      </div>

      {/* Headline row: Checkbox + Emoji + Title */}
      <div className="flex items-start gap-2.5">
        {isSelectionMode && !listening && (
          <motion.div
            initial={{ opacity: 0, scale: 0.8 }}
            animate={{ opacity: 1, scale: 1 }}
            className={cn(
              'flex h-5 w-5 flex-shrink-0 items-center justify-center rounded-element border-2',
              'transition-all duration-150',
              isChecked
                ? 'border-white bg-white'
                : 'border-text-quaternary bg-transparent',
            )}
          >
            {isChecked && (
              <Check className="h-3.5 w-3.5 text-bg-primary" strokeWidth={3} />
            )}
          </motion.div>
        )}

        <div className="flex h-9 w-9 flex-shrink-0 select-none items-center justify-center rounded-chip bg-bg-tertiary text-xl transition-transform duration-150 group-hover:scale-105">
          {listening ? (
            <span
              role="img"
              aria-label="Listening"
              className="h-2 w-2 rounded-full bg-text-primary"
            />
          ) : (
            conversation.structured.emoji || '💬'
          )}
        </div>

        <h3
          className={cn(
            'min-w-0 flex-1 text-sm font-medium leading-snug text-text-primary',
            listening ? 'truncate' : 'line-clamp-2',
          )}
        >
          {isFailed && !notice
            ? "Omi couldn't finish"
            : displayTitle || 'Untitled conversation'}
        </h3>
      </div>

      {noticeBody && <p className="mt-3 text-xs text-text-tertiary">{noticeBody}</p>}

      {isFailed && !notice && (
        <div
          className="mt-3 flex flex-wrap items-center gap-2"
          onClick={(event) => event.stopPropagation()}
        >
          <button
            onClick={handleRetry}
            disabled={isRetrying || isSelectionMode}
            className="rounded-element border border-stroke px-3 py-1 text-xs text-text-primary hover:bg-bg-quaternary disabled:opacity-50"
          >
            {isRetrying ? 'Retrying…' : 'Retry'}
          </button>
          {retryFailed && (
            <p role="alert" className="text-xs text-text-secondary">
              Retry failed. Please try again.
            </p>
          )}
        </div>
      )}

      {/* Excerpt — the scannable payload of a gallery tile */}
      {excerpt && (
        <p
          className={cn(
            'mt-3 text-xs leading-relaxed text-text-tertiary',
            listening ? 'truncate' : 'line-clamp-3',
          )}
        >
          {excerpt}
        </p>
      )}

      {/* Structured signal row */}
      <div
        className={cn(
          'mt-auto flex flex-wrap items-center gap-1.5 pt-3',
          // Reserve the ordinary processing/category chip's space while listening.
          listening && 'min-h-[31px]',
        )}
      >
        {category && (
          <span className="rounded-chip bg-bg-tertiary px-2 py-0.5 text-[10px] capitalize text-text-secondary">
            {category}
          </span>
        )}
        {actionItemCount > 0 && (
          <span className="flex items-center gap-1 rounded-chip bg-bg-tertiary px-2 py-0.5 text-[10px] text-text-secondary">
            <CheckSquare className="h-3 w-3" />
            {actionItemCount}
          </span>
        )}
        {speakerCount > 1 && (
          <span className="flex items-center gap-1 rounded-chip bg-bg-tertiary px-2 py-0.5 text-[10px] text-text-secondary">
            <Users className="h-3 w-3" />
            {speakerCount}
          </span>
        )}
        {isConversationProcessing(conversation) && (
          <span className="flex items-center gap-1.5 rounded-chip bg-bg-tertiary px-2 py-0.5 text-[10px] text-text-secondary">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-text-primary" />
            Processing
          </span>
        )}
      </div>
    </motion.div>
  );
});

// Skeleton loader for timeline tiles - matches the gallery tile layout
export function ConversationTileSkeleton() {
  return (
    <div className="animate-pulse rounded-card border border-stroke bg-bg-secondary p-4">
      <div className="mb-3 h-3 w-16 rounded bg-bg-tertiary" />
      <div className="flex items-start gap-2.5">
        <div className="h-9 w-9 flex-shrink-0 rounded-chip bg-bg-tertiary" />
        <div className="flex-1 space-y-2">
          <div className="h-4 w-3/4 rounded bg-bg-tertiary" />
          <div className="h-3 w-1/2 rounded bg-bg-tertiary" />
        </div>
      </div>
      <div className="mt-4 space-y-2">
        <div className="h-3 w-full rounded bg-bg-tertiary" />
        <div className="h-3 w-4/5 rounded bg-bg-tertiary" />
      </div>
    </div>
  );
}
