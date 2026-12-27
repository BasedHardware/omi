'use client';

import { ChatBudgetPause, useChatBudgetPause } from './ChatBudgetPause';
import {
  chatDraftKeys,
  chatDraftRevision,
  chatDraftOwner,
  clearChatDraft,
  readChatDraft,
  restoreChatDraft,
  writeChatDraft,
} from './chatDraft';
import { ChatHistoryButton } from './ChatHistoryButton';
import { useRef, useEffect, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { X, Send, Sparkles, Trash2, Brain, Paperclip, ArrowLeft } from 'lucide-react';
import { useChat as useChatContext } from './ChatContext';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { FilePreview, ALLOWED_EXTENSIONS, MAX_FILES } from './FilePreview';
import { InlineVoiceRecorder } from './VoiceRecorder';
import { uploadChatFiles, getChatApps } from '@/lib/api';
import type { App } from '@/lib/api';
import { cn } from '@/lib/utils';
import { PostHogManager } from '@/lib/analytics/posthog';
import { shouldSubmitComposerKey } from '@/lib/chatComposerKey';
import { parseChatEvidenceFromRecord } from '@/lib/chatEvidence';
import { ChatMarkdown } from './ChatMarkdown';
import { ChatCitationCards } from './ChatCitationCards';
import { ChatEvidenceCard } from './ChatEvidenceCard';
import { PanelReveal } from '@/components/ui/PanelReveal';

interface FilePreviewItem {
  file: File;
  preview?: string;
  uploading?: boolean;
  uploadedId?: string;
}

// Quick prompts based on context
function getQuickPrompts(contextType: string | undefined): string[] {
  switch (contextType) {
    case 'conversation':
      return [
        'Summarize this conversation',
        'What action items came from this?',
        'What were the key decisions?',
      ];
    case 'task':
      return [
        'Help me complete this task',
        'Break this down into steps',
        'Set a reminder for this',
      ];
    case 'memory':
      return ['Tell me more about this', 'When did I mention this?', 'Related memories'];
    default:
      return [
        'What did I talk about today?',
        'Show my pending tasks',
        'What should I remember?',
      ];
  }
}

export function ChatPanel() {
  const budget = useChatBudgetPause();
  const { isOpen, closeChat, currentContext, selectedAppId, chat, clearAppContext } =
    useChatContext();
  const {
    messages,
    isLoading,
    isStreaming,
    streamingText,
    currentThinking,
    error,
    sendMessage,
    clearHistory,
    loadHistory,
  } = chat;

  const [input, setInput] = useState(() => readChatDraft(chatDraftKeys.panel));
  const [showClearDialog, setShowClearDialog] = useState(false);
  const [isClearing, setIsClearing] = useState(false);
  const [selectedFiles, setSelectedFiles] = useState<FilePreviewItem[]>([]);
  const [isUploading, setIsUploading] = useState(false);
  const [selectedApp, setSelectedApp] = useState<App | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Hydrate before enabling persistence so an empty initial render cannot
  // clear a durable encrypted draft before it has been decrypted.
  useEffect(() => {
    if (!isOpen) return;
    const cachedDraft = readChatDraft(chatDraftKeys.panel);
    if (cachedDraft) {
      setInput((current) => current || cachedDraft);
      return;
    }
    let active = true;
    const revision = chatDraftRevision(chatDraftKeys.panel);
    void restoreChatDraft(chatDraftKeys.panel).then((draft) => {
      if (!active) return;
      if (chatDraftRevision(chatDraftKeys.panel) === revision && draft) {
        setInput((current) => current || draft);
      }
    });
    return () => {
      active = false;
    };
  }, [isOpen]);

  const updateDraftInput = (value: string) => {
    setInput(value);
    if (value) {
      void writeChatDraft(chatDraftKeys.panel, value);
    } else {
      clearChatDraft(chatDraftKeys.panel);
    }
  };

  // Fetch app info when selectedAppId changes
  useEffect(() => {
    if (selectedAppId) {
      getChatApps()
        .then((apps) => {
          const app = apps.find((a) => a.id === selectedAppId);
          setSelectedApp(app || null);
        })
        .catch(() => setSelectedApp(null));
    } else {
      setSelectedApp(null);
    }
  }, [selectedAppId]);

  // Load history when panel opens
  useEffect(() => {
    if (isOpen) {
      loadHistory();
    }
  }, [isOpen, loadHistory]);

  // Prepending older history must not scroll the reader back to the bottom.
  const newest = messages.at(-1)?.id;
  const noMessages = messages.length === 0 && chat.historyStatus !== 'unavailable';
  const empty = noMessages && !isLoading;
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [newest, streamingText]);

  // Focus input when panel opens
  useEffect(() => {
    if (isOpen) {
      setTimeout(() => inputRef.current?.focus(), 300);
    }
  }, [isOpen]);

  const quickPrompts = getQuickPrompts(currentContext?.type);

  // Handle file selection
  const handleFileSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    if (files.length === 0) return;

    // Limit to MAX_FILES
    const availableSlots = MAX_FILES - selectedFiles.length;
    const filesToAdd = files.slice(0, availableSlots);

    // Create preview items
    const newItems: FilePreviewItem[] = await Promise.all(
      filesToAdd.map(async (file) => {
        let preview: string | undefined;
        if (file.type.startsWith('image/')) {
          preview = URL.createObjectURL(file);
        }
        return { file, preview, uploading: true };
      }),
    );

    setSelectedFiles((prev) => [...prev, ...newItems]);

    // Upload files
    setIsUploading(true);
    try {
      const uploadedFiles = await uploadChatFiles(filesToAdd);

      // Update items with uploaded IDs
      setSelectedFiles((prev) =>
        prev.map((item) => {
          const fileIndex = filesToAdd.indexOf(item.file);
          const uploadedFile = fileIndex >= 0 ? uploadedFiles[fileIndex] : undefined;
          if (uploadedFile) {
            return { ...item, uploading: false, uploadedId: uploadedFile.id };
          }
          return item;
        }),
      );
    } catch (err) {
      console.error('Failed to upload files:', err);
      // Remove failed uploads
      setSelectedFiles((prev) => prev.filter((item) => !filesToAdd.includes(item.file)));
    } finally {
      setIsUploading(false);
    }

    // Reset input
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  };

  // Remove file from selection
  const handleRemoveFile = (index: number) => {
    setSelectedFiles((prev) => {
      const item = prev[index];
      // Revoke object URL if it was an image
      if (item.preview) {
        URL.revokeObjectURL(item.preview);
      }
      return prev.filter((_, i) => i !== index);
    });
  };

  // Handle voice transcript - append to input and focus
  const handleVoiceTranscript = (transcript: string) => {
    updateDraftInput(input ? `${input} ${transcript}` : transcript);
    inputRef.current?.focus();
  };

  const handleSend = async (text: string = input) => {
    if (
      (!text.trim() && !selectedFiles.some((item) => item.uploadedId)) ||
      isLoading ||
      isStreaming ||
      budget.state !== null
    )
      return;

    // Get file IDs from uploaded files
    const fileIds = selectedFiles
      .filter((item) => item.uploadedId)
      .map((item) => item.uploadedId as string);

    PostHogManager.track('Chat Message Sent', {
      message_length: text.length,
      has_files: fileIds.length > 0,
      file_count: fileIds.length,
    });

    setInput('');
    setSelectedFiles([]);
    const ownerAtSend = chatDraftOwner();
    const accepted = await sendMessage(text, fileIds, currentContext);
    // A different account may have signed in while this send ran; the
    // continuation must not write the previous account's prompt under the new
    // owner's draft key.
    if (chatDraftOwner() !== ownerAtSend) return;
    // Only this send's own draft is retired on acceptance; a newer draft the
    // user typed while the reply streamed is never clobbered. The persist
    // effect may have already cleared the composer's own copy, so an empty
    // persisted draft on failure still restores this send's text.
    const persisted = readChatDraft(chatDraftKeys.panel);
    if (persisted === text) {
      if (accepted) clearChatDraft(chatDraftKeys.panel);
    } else if (persisted === '') {
      if (!accepted) writeChatDraft(chatDraftKeys.panel, text);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (shouldSubmitComposerKey(e)) {
      e.preventDefault();
      handleSend();
    }
  };

  const handleClear = async () => {
    setIsClearing(true);
    try {
      await clearHistory();
      setShowClearDialog(false);
    } finally {
      setIsClearing(false);
    }
  };

  const canSend =
    (input.trim() || selectedFiles.some((f) => f.uploadedId)) &&
    !isLoading &&
    !isStreaming &&
    budget.state === null &&
    !isUploading;

  return (
    <AnimatePresence>
      {isOpen && (
        <>
          {/* Mobile backdrop */}
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            className="fixed inset-0 z-40 bg-black/30 sm:hidden"
            onClick={closeChat}
          />

          {/* Panel - push/slide animation */}
          <motion.div
            initial={{ width: 0 }}
            animate={{ width: 400 }}
            exit={{ width: 0 }}
            transition={{ type: 'spring', damping: 30, stiffness: 300 }}
            className={cn(
              'h-full flex-shrink-0 overflow-hidden',
              'border-l border-bg-tertiary bg-bg-secondary',
              'max-sm:fixed max-sm:inset-0 max-sm:z-50 max-sm:w-full',
            )}
          >
            <PanelReveal
              className={cn('flex h-full w-[400px] flex-col', 'max-sm:w-full')}
            >
              {/* Header */}
              <div className="flex items-center justify-between border-b border-bg-tertiary p-4">
                <div className="flex items-center gap-3">
                  {/* Back button when in app-specific chat */}
                  {selectedAppId && (
                    <button
                      onClick={clearAppContext}
                      className="-ml-1 rounded-lg p-1.5 transition-colors hover:bg-bg-tertiary"
                      aria-label="Back to Omi chat"
                      title="Back to Omi"
                    >
                      <ArrowLeft className="h-4 w-4 text-text-tertiary" />
                    </button>
                  )}
                  <div className="flex h-8 w-8 items-center justify-center rounded-full bg-white/[0.14]">
                    <Sparkles className="h-4 w-4 text-text-primary" />
                  </div>
                  <div>
                    <h2 className="font-semibold text-text-primary">
                      {selectedApp ? `Chat with ${selectedApp.name}` : 'Chat with Omi'}
                    </h2>
                    {currentContext?.title && !selectedAppId && (
                      <p className="max-w-[250px] truncate text-xs text-text-tertiary">
                        Context: {currentContext.title}
                      </p>
                    )}
                  </div>
                </div>
                <div className="flex items-center gap-1">
                  {messages.length > 0 && (
                    <button
                      onClick={() => setShowClearDialog(true)}
                      className="rounded-lg p-2 transition-colors hover:bg-bg-tertiary"
                      aria-label="Clear chat"
                      title="Clear chat history"
                    >
                      <Trash2 className="h-4 w-4 text-text-quaternary hover:text-text-secondary" />
                    </button>
                  )}
                  <button
                    onClick={closeChat}
                    className="rounded-lg p-2 transition-colors hover:bg-bg-tertiary"
                    aria-label="Close chat"
                  >
                    <X className="h-5 w-5 text-text-secondary" />
                  </button>
                </div>
              </div>

              {/* Error banner */}
              {error && (
                <div className="border-b border-error/20 bg-error/10 px-4 py-2">
                  <p className="text-sm text-error">{error}</p>
                </div>
              )}

              {/* Quick prompts (shown when no messages) */}
              {empty && (
                <div className="border-b border-bg-tertiary p-4">
                  <p className="mb-2 text-xs text-text-quaternary">Quick prompts:</p>
                  <div className="flex flex-wrap gap-2">
                    {quickPrompts.map((prompt, i) => (
                      <button
                        key={i}
                        onClick={() => handleSend(prompt)}
                        disabled={isLoading || isStreaming || budget.state !== null}
                        className={cn(
                          'rounded-full px-3 py-1.5 text-sm',
                          'bg-bg-tertiary hover:bg-bg-quaternary',
                          'text-text-secondary hover:text-text-primary',
                          'transition-colors',
                          'disabled:cursor-not-allowed disabled:opacity-50',
                        )}
                      >
                        {prompt}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {/* Messages */}
              <div className="flex-1 space-y-4 overflow-y-auto p-4 [overflow-anchor:none]">
                {empty ? (
                  <div className="flex h-full flex-col items-center justify-center text-center">
                    <div className="mb-4 flex h-16 w-16 items-center justify-center rounded-full bg-white/[0.08]">
                      <Sparkles className="h-8 w-8 text-text-primary" />
                    </div>
                    <h3 className="mb-2 text-lg font-medium text-text-primary">
                      Hi! I&apos;m Omi
                    </h3>
                    <p className="max-w-[280px] text-text-tertiary">
                      Ask me anything about your conversations, tasks, or memories.
                    </p>
                  </div>
                ) : (
                  <>
                    <ChatHistoryButton />
                    {/* Rendered messages */}
                    {messages.map((message) => (
                      <div
                        key={message.id}
                        className={cn(
                          'flex',
                          message.sender === 'human' ? 'justify-end' : 'justify-start',
                        )}
                      >
                        {message.sender === 'human' ? (
                          <div className="max-w-[80%] rounded-2xl bg-text-primary px-4 py-2.5 text-bg-primary">
                            <p className="whitespace-pre-wrap text-sm">{message.text}</p>
                          </div>
                        ) : (
                          <div className="min-w-0 max-w-[80%]">
                            <div className="rounded-2xl bg-bg-tertiary px-4 py-2.5 text-text-primary">
                              <ChatMarkdown memories={message.memories}>
                                {message.text}
                              </ChatMarkdown>
                            </div>
                            <ChatCitationCards memories={message.memories} />
                            <ChatEvidenceCard
                              envelope={parseChatEvidenceFromRecord(message)}
                            />
                          </div>
                        )}
                      </div>
                    ))}

                    {/* Thinking indicator */}
                    {currentThinking && (
                      <div className="flex justify-start">
                        <div className="max-w-[80%] rounded-2xl border border-white/20 bg-bg-tertiary/50 px-4 py-2.5">
                          <div className="mb-1 flex items-center gap-2 text-text-primary">
                            <Brain className="h-3 w-3" />
                            <span className="text-xs font-medium">Thinking...</span>
                          </div>
                          <p className="line-clamp-3 whitespace-pre-wrap text-xs text-text-quaternary">
                            {currentThinking}
                          </p>
                        </div>
                      </div>
                    )}

                    {/* Streaming text (AI response in progress) */}
                    {streamingText && (
                      <div className="flex justify-start">
                        <div className="max-w-[80%] rounded-2xl bg-bg-tertiary px-4 py-2.5 text-text-primary">
                          <ChatMarkdown isStreaming>{streamingText}</ChatMarkdown>
                        </div>
                      </div>
                    )}

                    {/* Loading indicator (before streaming starts) */}
                    {isStreaming && !streamingText && !currentThinking && (
                      <div className="flex justify-start">
                        <div className="rounded-2xl bg-bg-tertiary px-4 py-3">
                          <div className="flex gap-1">
                            <div
                              className="h-2 w-2 animate-bounce rounded-full bg-text-quaternary"
                              style={{ animationDelay: '0ms' }}
                            />
                            <div
                              className="h-2 w-2 animate-bounce rounded-full bg-text-quaternary"
                              style={{ animationDelay: '150ms' }}
                            />
                            <div
                              className="h-2 w-2 animate-bounce rounded-full bg-text-quaternary"
                              style={{ animationDelay: '300ms' }}
                            />
                          </div>
                        </div>
                      </div>
                    )}
                  </>
                )}

                {/* Loading state when fetching history */}
                {isLoading && noMessages && (
                  <div className="flex justify-center py-8">
                    <div className="flex gap-1">
                      <div
                        className="h-2 w-2 animate-bounce rounded-full bg-text-quaternary"
                        style={{ animationDelay: '0ms' }}
                      />
                      <div
                        className="h-2 w-2 animate-bounce rounded-full bg-text-quaternary"
                        style={{ animationDelay: '150ms' }}
                      />
                      <div
                        className="h-2 w-2 animate-bounce rounded-full bg-text-quaternary"
                        style={{ animationDelay: '300ms' }}
                      />
                    </div>
                  </div>
                )}

                <div ref={messagesEndRef} />
              </div>

              <ChatBudgetPause budget={budget} />
              {/* Input area */}
              <div className="border-t border-bg-tertiary">
                {/* File preview bar */}
                {selectedFiles.length > 0 && (
                  <FilePreview
                    files={selectedFiles}
                    onRemove={handleRemoveFile}
                    disabled={isLoading || isStreaming || budget.state !== null}
                  />
                )}

                <div className="p-4">
                  <div className="flex items-center gap-2">
                    {/* File attach button */}
                    <button
                      onClick={() => fileInputRef.current?.click()}
                      disabled={
                        isLoading ||
                        isStreaming ||
                        budget.state !== null ||
                        selectedFiles.length >= MAX_FILES
                      }
                      className={cn(
                        'flex-shrink-0 rounded-lg p-2',
                        'text-text-tertiary hover:bg-bg-tertiary hover:text-text-primary',
                        'disabled:cursor-not-allowed disabled:opacity-50',
                        'transition-colors',
                      )}
                      title={
                        selectedFiles.length >= MAX_FILES
                          ? `Max ${MAX_FILES} files`
                          : 'Attach file'
                      }
                    >
                      <Paperclip className="h-5 w-5" />
                    </button>
                    <input
                      ref={fileInputRef}
                      type="file"
                      multiple
                      accept={ALLOWED_EXTENSIONS}
                      onChange={handleFileSelect}
                      className="hidden"
                    />

                    {/* Text input */}
                    <input
                      ref={inputRef}
                      type="text"
                      value={input}
                      onChange={(e) => updateDraftInput(e.target.value)}
                      onKeyDown={handleKeyDown}
                      placeholder="Ask anything..."
                      disabled={isLoading || isStreaming || budget.state !== null}
                      className={cn(
                        'flex-1 rounded-xl px-4 py-3',
                        'border border-bg-quaternary bg-bg-tertiary',
                        'text-text-primary placeholder:text-text-quaternary',
                        'focus:outline-none focus:ring-2 focus:ring-white/25',
                        'transition-shadow',
                        'disabled:cursor-not-allowed disabled:opacity-50',
                      )}
                    />

                    {/* Inline voice recorder */}
                    <InlineVoiceRecorder
                      onTranscript={handleVoiceTranscript}
                      disabled={isLoading || isStreaming || budget.state !== null}
                    />

                    {/* Send button */}
                    <button
                      onClick={() => handleSend()}
                      disabled={!canSend}
                      className={cn(
                        'flex-shrink-0 rounded-xl p-3',
                        'bg-text-primary text-bg-primary hover:bg-text-primary/90',
                        'disabled:cursor-not-allowed disabled:opacity-50',
                        'transition-colors',
                      )}
                      aria-label="Send message"
                    >
                      <Send className="h-5 w-5 text-white" />
                    </button>
                  </div>
                </div>
              </div>
            </PanelReveal>
          </motion.div>

          {/* Clear chat confirmation dialog */}
          <ConfirmDialog
            open={showClearDialog}
            onOpenChange={setShowClearDialog}
            title="Clear chat history?"
            description="This will permanently delete all messages in this conversation. This action cannot be undone."
            confirmLabel="Clear history"
            cancelLabel="Cancel"
            variant="danger"
            onConfirm={handleClear}
            isLoading={isClearing}
          />
        </>
      )}
    </AnimatePresence>
  );
}
