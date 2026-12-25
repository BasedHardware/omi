'use client';

import { useState, useRef, useEffect } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { MoreVertical, Copy, FileText, RefreshCw, Trash2, Check } from 'lucide-react';
import { cn } from '@/lib/utils';
import { deleteConversation, reprocessConversation } from '@/lib/api';
import type { Conversation, TranscriptSegment } from '@/types/conversation';
import { anonymousSpeakerName } from '@/lib/speakerLabel';
import type { Person } from '@/types/user';
import { PostHogManager } from '@/lib/analytics/posthog';
import { selectConversationSummary } from '@/lib/conversationSummarySelection';
import {
  isNotTranscribed,
  NOT_TRANSCRIBED_BODY,
  NOT_TRANSCRIBED_TITLE,
} from '@/lib/conversationHome';

interface ConversationActionsMenuProps {
  conversation: Conversation;
  people?: Person[];
  onConversationUpdate?: (conversation: Conversation) => void;
  onDelete?: () => void;
  className?: string;
}

/**
 * Generate transcript text from segments, resolving speaker names from people list
 */
function generateTranscript(segments: TranscriptSegment[], people?: Person[]): string {
  if (!segments || segments.length === 0) return '';

  return segments
    .map((segment) => {
      let speaker: string;
      if (segment.is_user) {
        speaker = 'You';
      } else if (segment.person_id && people) {
        const person = people.find((p) => p.id === segment.person_id);
        speaker = person
          ? person.name
          : segment.speaker_name || anonymousSpeakerName(segment);
      } else if (segment.speaker_name) {
        speaker = segment.speaker_name;
      } else {
        speaker = anonymousSpeakerName(segment);
      }
      return `${speaker}: ${segment.text}`;
    })
    .join('\n\n');
}

function getSummaryContent(conversation: Conversation): string {
  return selectConversationSummary(conversation).content;
}

export function ConversationActionsMenu({
  conversation,
  people,
  onConversationUpdate,
  onDelete,
  className,
}: ConversationActionsMenuProps) {
  const [isOpen, setIsOpen] = useState(false);
  const [copiedItem, setCopiedItem] = useState<'transcript' | 'summary' | null>(null);
  const [isReprocessing, setIsReprocessing] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  // Close menu on outside click
  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setIsOpen(false);
        setShowDeleteConfirm(false);
      }
    }

    if (isOpen) {
      document.addEventListener('mousedown', handleClickOutside);
      return () => document.removeEventListener('mousedown', handleClickOutside);
    }
  }, [isOpen]);

  const handleCopyTranscript = async () => {
    const transcript = generateTranscript(conversation.transcript_segments ?? [], people);
    if (!transcript) return;

    await navigator.clipboard.writeText(transcript);
    setCopiedItem('transcript');
    setTimeout(() => setCopiedItem(null), 2000);
  };

  const handleCopySummary = async () => {
    const summary = getSummaryContent(conversation);
    if (!summary) return;

    await navigator.clipboard.writeText(summary);
    setCopiedItem('summary');
    setTimeout(() => setCopiedItem(null), 2000);
  };

  const handleReprocess = async () => {
    if (isReprocessing) return;

    setIsReprocessing(true);
    try {
      const updated = await reprocessConversation(conversation.id);
      onConversationUpdate?.(updated);
      setIsOpen(false);
    } catch (error) {
      console.error('Failed to reprocess conversation:', error);
    } finally {
      setIsReprocessing(false);
    }
  };

  const handleDelete = async () => {
    if (isDeleting) return;

    setIsDeleting(true);
    try {
      await deleteConversation(conversation.id);
      PostHogManager.track('Conversation Deleted', {
        conversation_id: conversation.id,
      });
      setIsOpen(false);
      onDelete?.();
    } catch (error) {
      console.error('Failed to delete conversation:', error);
    } finally {
      setIsDeleting(false);
    }
  };

  const hasTranscript = (conversation.transcript_segments?.length ?? 0) > 0;
  const hasSummary = Boolean(getSummaryContent(conversation));

  return (
    <div ref={menuRef} className={cn('relative', className)}>
      {/* Trigger button */}
      <button
        onClick={() => setIsOpen(!isOpen)}
        className={cn(
          'rounded-lg p-2 transition-colors',
          'text-text-secondary hover:bg-bg-tertiary hover:text-text-primary',
          isOpen && 'bg-bg-tertiary text-text-primary',
        )}
        aria-label="Conversation actions"
      >
        <MoreVertical className="h-5 w-5" />
      </button>

      {/* Dropdown menu */}
      <AnimatePresence>
        {isOpen && (
          <motion.div
            initial={{ opacity: 0, scale: 0.95, y: -10 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.95, y: -10 }}
            transition={{ duration: 0.15 }}
            className={cn(
              'absolute right-0 top-full z-50 mt-2',
              'min-w-[200px] rounded-xl py-2',
              'border border-bg-tertiary bg-bg-secondary shadow-xl',
            )}
          >
            {/* Copy Transcript */}
            {hasTranscript && (
              <button
                onClick={handleCopyTranscript}
                className={cn(
                  'flex w-full items-center gap-3 px-4 py-2.5',
                  'text-sm text-text-secondary hover:text-text-primary',
                  'transition-colors hover:bg-bg-tertiary',
                )}
              >
                {copiedItem === 'transcript' ? (
                  <Check className="h-4 w-4 text-success" />
                ) : (
                  <Copy className="h-4 w-4" />
                )}
                <span>{copiedItem === 'transcript' ? 'Copied!' : 'Copy Transcript'}</span>
              </button>
            )}

            {/* Copy Summary */}
            {hasSummary && (
              <button
                onClick={handleCopySummary}
                className={cn(
                  'flex w-full items-center gap-3 px-4 py-2.5',
                  'text-sm text-text-secondary hover:text-text-primary',
                  'transition-colors hover:bg-bg-tertiary',
                )}
              >
                {copiedItem === 'summary' ? (
                  <Check className="h-4 w-4 text-success" />
                ) : (
                  <FileText className="h-4 w-4" />
                )}
                <span>{copiedItem === 'summary' ? 'Copied!' : 'Copy Summary'}</span>
              </button>
            )}

            {/* Divider */}
            {(hasTranscript || hasSummary) && (
              <div className="my-2 border-t border-bg-tertiary" />
            )}

            {/* Reprocess */}
            {!conversation.discarded && isNotTranscribed(conversation) && (
              <div className="max-w-[240px] px-4 py-2.5">
                <p className="text-sm text-text-secondary">{NOT_TRANSCRIBED_TITLE}</p>
                <p className="mt-1 text-xs text-text-tertiary">{NOT_TRANSCRIBED_BODY}</p>
              </div>
            )}
            {!conversation.discarded && !isNotTranscribed(conversation) && (
              <button
                onClick={handleReprocess}
                disabled={isReprocessing}
                className={cn(
                  'flex w-full items-center gap-3 px-4 py-2.5',
                  'text-sm text-text-secondary hover:text-text-primary',
                  'transition-colors hover:bg-bg-tertiary',
                  'disabled:cursor-not-allowed disabled:opacity-50',
                )}
              >
                <RefreshCw className={cn('h-4 w-4', isReprocessing && 'animate-spin')} />
                <span>
                  {isReprocessing ? 'Reprocessing...' : 'Reprocess Conversation'}
                </span>
              </button>
            )}

            {/* Divider before delete */}
            <div className="my-2 border-t border-bg-tertiary" />

            {/* Delete */}
            {showDeleteConfirm ? (
              <div className="px-4 py-2">
                <p className="mb-2 text-sm text-text-secondary">
                  Delete this conversation?
                </p>
                <div className="flex gap-2">
                  <button
                    onClick={() => setShowDeleteConfirm(false)}
                    className="flex-1 rounded-lg bg-bg-tertiary px-3 py-1.5 text-sm text-text-secondary transition-colors hover:text-text-primary"
                  >
                    Cancel
                  </button>
                  <button
                    onClick={handleDelete}
                    disabled={isDeleting}
                    className="flex-1 rounded-lg bg-error/20 px-3 py-1.5 text-sm text-error transition-colors hover:bg-error/30 disabled:opacity-50"
                  >
                    {isDeleting ? 'Deleting...' : 'Delete'}
                  </button>
                </div>
              </div>
            ) : (
              <button
                onClick={() => setShowDeleteConfirm(true)}
                className={cn(
                  'flex w-full items-center gap-3 px-4 py-2.5',
                  'text-sm text-error hover:bg-error/10',
                  'transition-colors',
                )}
              >
                <Trash2 className="h-4 w-4" />
                <span>Delete Conversation</span>
              </button>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
