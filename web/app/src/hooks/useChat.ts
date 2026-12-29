'use client';

import { useState, useCallback, useRef, useLayoutEffect } from 'react';
import {
  getMessages,
  type ListPage,
  sendMessageStream,
  clearMessages as clearMessagesApi,
  saveRealtimeMessage,
} from '@/lib/api';
import { cacheSession } from '@/lib/cache';
import type { ClientMessage, MessageChunk, MessageFile } from '@/types/conversation';
import type { ChatContextInfo } from '@/components/chat/ChatContext';
import { useRequestOwner } from '@/hooks/useRequestOwner';

interface UseChatOptions {
  appId?: string;
  /**
   * Which chat session to read. `null` is the default shared thread every
   * client sees through `/v2/messages`; an id targets that one thread.
   */
  chatSessionId?: string | null;
}

interface UseChatReturn {
  messages: ClientMessage[];
  /** Number of prepended rows, excluding duplicates and reconciled live turns. */
  historyLength: number;
  isLoading: boolean;
  isStreaming: boolean;
  streamingText: string;
  currentThinking: string;
  error: string | null;
  sendMessage: (
    text: string,
    fileIds?: string[],
    context?: ChatContextInfo | null,
    optimisticFiles?: MessageFile[],
  ) => Promise<boolean>;
  clearHistory: () => Promise<void>;
  loadHistory: () => Promise<void>;
  historyStatus: ListPage<ClientMessage>['status'];
  loadOlder: () => Promise<void>;
  appendRealtimeExchange: (humanText: string, aiText: string) => Promise<void>;
}

export function useChat(options: UseChatOptions = {}): UseChatReturn {
  const { appId, chatSessionId = null } = options;

  const [{ messages, historyLength }, setTranscript] = useState({
    messages: [] as ClientMessage[],
    historyLength: 0,
  });
  const [isLoading, setIsLoading] = useState(false);
  const [isStreaming, setIsStreaming] = useState(false);
  const [streamingText, setStreamingText] = useState('');
  const [currentThinking, setCurrentThinking] = useState('');
  const [error, setError] = useState<string | null>(null);

  const key = JSON.stringify([appId, chatSessionId]);
  const claimHistory = useRequestOwner(key);
  const claimStream = useRequestOwner(key);
  const claimRealtime = useRequestOwner(key);
  const [historyStatus, setHistoryStatus] =
    useState<UseChatReturn['historyStatus']>('complete');
  const historyOffset = useRef<number | null>(null);
  const pending = useRef<Promise<void> | null>(null);

  // Reset before Home or the panel can start the new thread's first read.
  useLayoutEffect(() => {
    historyOffset.current = null;
    pending.current = null;
    setHistoryStatus('complete');
    setTranscript({ messages: [], historyLength: 0 });
    setError(null);
    setStreamingText('');
    setCurrentThinking('');
    setIsStreaming(false);
    setIsLoading(false);
  }, [key]);

  const readPage = useCallback(() => {
    // Both Home and the panel can ask for the same shared transcript.
    if (pending.current) return pending.current;
    const isCurrent = claimHistory();
    const offset = historyOffset.current;
    setIsLoading(true);
    setError(null);
    const read = async () => {
      try {
        const page = await getMessages(appId, chatSessionId, offset ?? 0);
        if (!isCurrent()) return;
        if (page.status === 'unavailable')
          throw new Error('Failed to load message history');
        historyOffset.current = (offset ?? 0) + page.items.length;
        setHistoryStatus(page.status);
        // New turns may arrive during a read, and can shift the next offset.
        // Prepend only unseen ids; never replace the live end of the thread.
        setTranscript(({ messages: current, historyLength }) => {
          // A send returns the reply's id, but the question still has a
          // temporary id. Match it to the question before that same reply,
          // so repeated questions and unsaved turns stay distinct.
          const byReply = new Map(
            page.items.map((row, i) => [row.id, page.items[i + 1]]),
          );
          const live = current.map((row, i) => {
            if (!row.id.startsWith('temp-')) return row;
            const saved = byReply.get(current[i + 1]?.id);
            return saved?.sender === 'human' && saved.text === row.text ? saved : row;
          });
          const seen = new Set(live.map((message) => message.id));
          const older = page.items.filter((message) => !seen.has(message.id));
          return {
            messages: [...older.reverse(), ...live],
            historyLength: historyLength + older.length,
          };
        });
      } catch (err) {
        if (!isCurrent()) return;
        console.error('Failed to load message history:', err);
        setHistoryStatus('unavailable');
      } finally {
        if (isCurrent()) {
          pending.current = null;
          setIsLoading(false);
        }
      }
    };
    pending.current = read();
    return pending.current;
  }, [appId, chatSessionId, claimHistory]);

  const loadHistory = useCallback(
    () => (historyOffset.current === null ? readPage() : Promise.resolve()),
    [readPage],
  );

  /**
   * Send a message and handle streaming response. Resolves false when the
   * stream reported an error or the transport failed, so callers can keep
   * restorable state (e.g. the composer draft) for a retry.
   */
  const sendMessage = useCallback(
    async (
      text: string,
      fileIds?: string[],
      context?: ChatContextInfo | null,
      optimisticFiles?: MessageFile[],
    ): Promise<boolean> => {
      if ((!text.trim() && !fileIds?.length) || isStreaming) return false;

      const isCurrent = claimStream();
      const sameAccount = cacheSession();
      let failed = false;
      setError(null);
      setIsStreaming(true);
      setStreamingText('');
      setCurrentThinking('');

      // Add user message to the list immediately (optimistic update).
      // Client-only fields (`ask_for_nps`) live on ClientMessage; backend REST
      // authority for messages is the generated `Message` schema.
      const createdAt = new Date().toISOString();
      const uploadedFilesById = new Map(
        optimisticFiles?.map((file) => [file.id, file]) ?? [],
      );
      const userMessage: ClientMessage = {
        id: `temp-${Date.now()}`,
        created_at: createdAt,
        text: text.trim(),
        sender: 'human',
        type: 'text',
        from_external_integration: false,
        files: (fileIds ?? []).map(
          (id) =>
            uploadedFilesById.get(id) ?? {
              id,
              created_at: createdAt,
              mime_type: 'application/octet-stream',
              name: 'Attached file',
              openai_file_id: '',
            },
        ),
        memories: [],
        ask_for_nps: false,
      };

      setTranscript((prev) => ({ ...prev, messages: [...prev.messages, userMessage] }));

      let accumulatedText = '';
      let completed = false;
      const finish = (reply: ClientMessage) => {
        completed = true;
        setTranscript((prev) => ({ ...prev, messages: [...prev.messages, reply] }));
        setStreamingText('');
        setCurrentThinking('');
      };

      try {
        await sendMessageStream(
          text.trim(),
          (chunk: MessageChunk) => {
            // Chunks that arrive after the reader moved to another thread
            // belong to the thread they were requested for, not this one.
            if (!isCurrent() || !sameAccount() || completed) return;
            switch (chunk.type) {
              case 'think':
                setCurrentThinking((prev) => prev + chunk.text);
                break;

              case 'data':
                accumulatedText += chunk.text;
                setStreamingText(accumulatedText);
                break;

              case 'done':
                if (chunk.message?.id && typeof chunk.message.text === 'string') {
                  finish(chunk.message);
                }
                break;

              case 'message':
                // Handle related memory messages if needed
                // chunk.message contains related memory data
                break;

              case 'error':
                failed = true;
                setError(chunk.text);
                break;
            }
          },
          { appId, chatSessionId, fileIds, context: context || null },
        );
        if (!completed && !failed && isCurrent() && sameAccount()) {
          if (!accumulatedText) throw new Error('Failed to send message');
          // Older streams may end without a final frame. Only accept a new,
          // matching turn saved in this thread, never an earlier repeated prompt.
          const { items } = await getMessages(appId, chatSessionId);
          if (!isCurrent() || !sameAccount()) return false;
          const [reply, question] = items;
          if (
            question?.sender === 'human' &&
            question.text === userMessage.text &&
            Date.parse(question.created_at) >= Date.parse(createdAt) &&
            reply?.sender === 'ai' &&
            reply.id &&
            reply.text &&
            reply.text.startsWith(accumulatedText)
          ) {
            finish(reply);
          } else {
            throw new Error('Failed to send message');
          }
        }
      } catch (err) {
        if (!isCurrent() || !sameAccount()) return false;
        if (completed) return !failed;
        failed = true;
        console.error('Failed to send message:', err);
        setError(err instanceof Error ? err.message : 'Failed to send message');

        // If we have accumulated text, add it as a partial message
        if (accumulatedText) {
          const partialMessage: ClientMessage = {
            id: `error-${Date.now()}`,
            created_at: new Date().toISOString(),
            text: accumulatedText + '\n\n[Message interrupted]',
            sender: 'ai',
            type: 'text',
            from_external_integration: false,
            files: [],
            memories: [],
            ask_for_nps: false,
          };
          setTranscript((prev) => ({
            ...prev,
            messages: [...prev.messages, partialMessage],
          }));
        }
      } finally {
        if (isCurrent()) {
          setIsStreaming(false);
          setStreamingText('');
          setCurrentThinking('');
        }
      }
      return completed && !failed;
    },
    [appId, chatSessionId, isStreaming, claimStream],
  );

  /**
   * Clear all message history
   */
  const clearHistory = useCallback(async () => {
    const isCurrent = claimHistory();
    pending.current = null;
    setIsLoading(true);
    setError(null);

    try {
      await clearMessagesApi(appId, chatSessionId);
      if (!isCurrent()) return;
      claimStream();
      setIsStreaming(false);
      setStreamingText('');
      setCurrentThinking('');
      setTranscript({ messages: [], historyLength: 0 });
      historyOffset.current = 0;
      setHistoryStatus('complete');
    } catch (err) {
      if (!isCurrent()) return;
      console.error('Failed to clear messages:', err);
      setError('Failed to clear message history');
    } finally {
      if (isCurrent()) setIsLoading(false);
    }
  }, [appId, chatSessionId, claimHistory, claimStream]);

  const appendRealtimeExchange = useCallback(
    async (humanText: string, aiText: string) => {
      const isCurrent = claimRealtime();
      const entries = [
        { text: humanText.trim(), sender: 'human' as const },
        { text: aiText.trim(), sender: 'ai' as const },
      ].filter((entry) => entry.text);
      if (entries.length === 0) return;

      const optimistic = entries.map((entry) => ({
        id: crypto.randomUUID(),
        created_at: new Date().toISOString(),
        text: entry.text,
        sender: entry.sender,
        type: 'text' as const,
        from_external_integration: false,
        files: [],
        memories: [],
        ask_for_nps: false,
        message_source: 'realtime_voice',
        chat_session_id: chatSessionId,
        app_id: appId,
      }));

      setTranscript((prev) => ({ ...prev, messages: [...prev.messages, ...optimistic] }));
      setError(null);

      const isCurrentSession = cacheSession();
      try {
        for (const message of optimistic) {
          if (!isCurrentSession()) return;
          await saveRealtimeMessage({
            text: message.text,
            sender: message.sender,
            clientMessageId: message.id,
            appId,
            sessionId: chatSessionId,
          });
        }
      } catch (err) {
        console.error('Failed to save live conversation:', err);
        if (isCurrent()) setError('Live conversation was not saved to chat history');
        throw err;
      }
    },
    [appId, chatSessionId, claimRealtime],
  );

  return {
    messages,
    historyLength,
    isLoading,
    isStreaming,
    streamingText,
    currentThinking,
    error,
    sendMessage,
    clearHistory,
    loadHistory,
    historyStatus,
    loadOlder: readPage,
    appendRealtimeExchange,
  };
}
