import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { MessageFile } from '@/types/conversation';

vi.mock('@/lib/api', () => ({
  getMessages: vi.fn(),
  sendMessageStream: vi.fn(),
  clearMessages: vi.fn(),
  saveRealtimeMessage: vi.fn(),
}));

const { getMessages, sendMessageStream, saveRealtimeMessage } = await import('@/lib/api');
const { useChat } = await import('@/hooks/useChat');

type Deferred<T> = { promise: Promise<T>; resolve: (value: T) => void };

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

function aiMessage(id: string, text: string) {
  return {
    id,
    created_at: new Date().toISOString(),
    text,
    sender: 'ai' as const,
    type: 'text' as const,
    from_external_integration: false,
    files: [],
    memories: [],
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getMessages).mockReset().mockResolvedValue({ items: [], status: 'complete' });
});

describe('useChat session ownership', () => {
  it('drops a history response that belongs to the previously selected session', async () => {
    const first = deferred<Awaited<ReturnType<typeof getMessages>>>();
    const second = deferred<Awaited<ReturnType<typeof getMessages>>>();
    vi.mocked(getMessages)
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise);

    const { result, rerender } = renderHook(
      ({ sessionId }: { sessionId: string }) => useChat({ chatSessionId: sessionId }),
      { initialProps: { sessionId: 'sess-a' } },
    );

    await act(async () => {
      void result.current.loadHistory();
    });

    rerender({ sessionId: 'sess-b' });

    await act(async () => {
      void result.current.loadHistory();
      // The abandoned session answers last — the case where an unguarded
      // response overwrites the transcript of the session now on screen.
      second.resolve({ items: [aiMessage('b1', 'from session B')], status: 'complete' });
      await Promise.resolve();
      first.resolve({ items: [aiMessage('a1', 'from session A')], status: 'complete' });
      await Promise.resolve();
    });

    await waitFor(() => expect(result.current.messages).toHaveLength(1));
    expect(result.current.messages[0]?.text).toBe('from session B');
  });

  it.each(['switch', 'clear'])('drops late stream chunks after %s', async (action) => {
    let emit: (chunk: {
      type: string;
      text: string;
      message?: unknown;
    }) => void = () => {};
    const streamDone = deferred<void>();
    vi.mocked(sendMessageStream).mockImplementation((async (
      _text: string,
      onChunk: (chunk: { type: string; text: string; message?: unknown }) => void,
    ) => {
      emit = onChunk;
      await streamDone.promise;
    }) as never);

    const { result, rerender } = renderHook(
      ({ sessionId }: { sessionId: string }) => useChat({ chatSessionId: sessionId }),
      { initialProps: { sessionId: 'sess-a' } },
    );

    await act(async () => {
      void result.current.sendMessage('hello');
    });

    if (action === 'clear') await act(() => result.current.clearHistory());
    else rerender({ sessionId: 'sess-b' });
    expect(result.current.isStreaming).toBe(false);

    await act(async () => {
      emit({ type: 'data', text: 'late answer for A' });
      emit({ type: 'done', text: '', message: aiMessage('a-final', 'A final') });
      streamDone.resolve();
      await Promise.resolve();
    });

    expect(result.current.streamingText).toBe('');
    expect(result.current.messages).toHaveLength(0);
  });

  it('adds and persists Gemini Live turns in the selected chat session', async () => {
    vi.mocked(saveRealtimeMessage).mockImplementation(async (params) => ({
      id: params.clientMessageId,
      created_at: '2026-08-11T00:00:00Z',
      session_id: 'sess-live',
    }));
    const { result } = renderHook(() =>
      useChat({ appId: 'app-1', chatSessionId: 'sess-live' }),
    );

    await act(async () => {
      await result.current.appendRealtimeExchange('Hello Omi', 'Hello there');
    });

    expect(result.current.messages.map((message) => message.text)).toEqual([
      'Hello Omi',
      'Hello there',
    ]);
    expect(saveRealtimeMessage).toHaveBeenNthCalledWith(
      1,
      expect.objectContaining({
        text: 'Hello Omi',
        sender: 'human',
        appId: 'app-1',
        sessionId: 'sess-live',
      }),
    );
    expect(saveRealtimeMessage).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({
        text: 'Hello there',
        sender: 'ai',
        appId: 'app-1',
        sessionId: 'sess-live',
      }),
    );
  });

  it('renders uploaded files in an optimistic attachment-only message', async () => {
    vi.mocked(sendMessageStream).mockResolvedValue(undefined as never);
    const attachment: MessageFile = {
      id: 'file-1',
      name: 'notes.txt',
      created_at: '2026-08-11T00:00:00Z',
      mime_type: 'text/plain',
      openai_file_id: 'openai-file-1',
    };
    const { result } = renderHook(() => useChat());

    await act(async () => {
      await result.current.sendMessage('', [attachment.id], undefined, [attachment]);
    });

    expect(result.current.messages).toHaveLength(1);
    expect(result.current.messages[0]).toMatchObject({
      text: '',
      sender: 'human',
      files: [attachment],
    });
  });

  it('keeps ID-only attachment sends visible in the optimistic message', async () => {
    vi.mocked(sendMessageStream).mockResolvedValue(undefined as never);
    const { result } = renderHook(() => useChat());

    await act(async () => {
      await result.current.sendMessage('', ['file-2']);
    });

    expect(result.current.messages[0]?.files).toEqual([
      expect.objectContaining({ id: 'file-2', name: 'Attached file' }),
    ]);
  });

  it('replaces streamed marker text with the citation-stripped final message and memories on done', async () => {
    vi.mocked(sendMessageStream).mockImplementation((async (
      _text: string,
      onChunk: (chunk: { type: string; text: string; message?: unknown }) => void,
    ) => {
      onChunk({ type: 'think', text: 'Searching conversations' });
      onChunk({ type: 'data', text: 'I can name them.[1][2][4][' });
      onChunk({ type: 'data', text: '6][7]' });
      onChunk({
        type: 'done',
        text: '',
        message: {
          ...aiMessage('fixture-ai', 'I can name them.'),
          memories_id: ['conversation-1', 'conversation-2'],
          memories: [
            {
              id: 'conversation-1',
              created_at: '2026-10-12T00:00:00Z',
              structured: { title: 'Conversation 1', emoji: '📝' },
            },
            {
              id: 'conversation-2',
              created_at: '2026-10-12T00:00:00Z',
              structured: { title: 'Conversation 2', emoji: '📝' },
            },
          ],
        },
      });
    }) as never);

    const { result } = renderHook(() => useChat());

    await act(async () => {
      await result.current.sendMessage('Who did I meet?');
    });

    expect(result.current.streamingText).toBe('');
    expect(result.current.messages).toHaveLength(2);
    const aiReply = result.current.messages[1];
    expect(aiReply?.text).toBe('I can name them.');
    expect(aiReply?.memories).toEqual([
      {
        id: 'conversation-1',
        created_at: '2026-10-12T00:00:00Z',
        structured: { title: 'Conversation 1', emoji: '📝' },
      },
      {
        id: 'conversation-2',
        created_at: '2026-10-12T00:00:00Z',
        structured: { title: 'Conversation 2', emoji: '📝' },
      },
    ]);
  });
});

describe('useChat sendMessage acceptance', () => {
  it('rejects an empty stream without starting another history read', async () => {
    vi.mocked(sendMessageStream).mockResolvedValueOnce(undefined);
    const { result } = renderHook(() => useChat());
    await act(async () => {
      expect(await result.current.sendMessage('hello')).toBe(false);
    });
    expect(getMessages).not.toHaveBeenCalled();
  });

  it('keeps partial text and rejects a stream ending before done', async () => {
    vi.mocked(sendMessageStream).mockImplementationOnce(async (_, emit) => {
      emit({ type: 'data', text: 'first words' });
    });
    const { result } = renderHook(() => useChat());
    await act(async () => {
      expect(await result.current.sendMessage('hello')).toBe(false);
    });
    expect(result.current.messages[1].text).toBe('first words\n\n[Message interrupted]');
  });

  it('accepts a saved answer from an older server that only streams data', async () => {
    vi.mocked(sendMessageStream).mockImplementationOnce(async (_, emit) => {
      emit({ type: 'data', text: 'first words' });
    });
    vi.mocked(getMessages).mockImplementationOnce(async () => ({
      items: [
        aiMessage('saved', 'first words and the rest'),
        { ...aiMessage('question', 'hello'), sender: 'human' as const },
      ],
      status: 'complete',
    }));
    const { result } = renderHook(() =>
      useChat({ appId: 'app', chatSessionId: 'thread' }),
    );
    await act(async () => {
      expect(await result.current.sendMessage('hello')).toBe(true);
    });
    expect(getMessages).toHaveBeenCalledWith('app', 'thread');
    expect(result.current.messages.map((row) => row.text)).toEqual([
      'hello',
      'first words and the rest',
    ]);
    expect(result.current.error).toBeNull();
  });

  it('does not accept an earlier identical turn as proof of completion', async () => {
    vi.mocked(sendMessageStream).mockImplementationOnce(async (_, emit) => {
      emit({ type: 'data', text: 'same' });
    });
    vi.mocked(getMessages).mockResolvedValueOnce({
      items: [
        aiMessage('old', 'same answer'),
        {
          ...aiMessage('q', 'hello'),
          sender: 'human',
          created_at: '2020-01-01T00:00:00Z',
        },
      ],
      status: 'complete',
    });
    const { result } = renderHook(() => useChat());
    await act(async () => {
      expect(await result.current.sendMessage('hello')).toBe(false);
    });
    expect(result.current.messages[1].text).toBe('same\n\n[Message interrupted]');
  });

  it('drops a recovered answer if the reader changed threads during the read', async () => {
    const history = deferred<Awaited<ReturnType<typeof getMessages>>>();
    vi.mocked(getMessages).mockReturnValueOnce(history.promise);
    vi.mocked(sendMessageStream).mockImplementationOnce(async (_, emit) => {
      emit({ type: 'data', text: 'first' });
    });
    const { result, rerender } = renderHook(
      (chatSessionId: string) => useChat({ chatSessionId }),
      { initialProps: 'first' },
    );
    let sent!: Promise<boolean>;
    await act(async () => {
      sent = result.current.sendMessage('hello');
    });
    rerender('second');
    await act(async () => {
      history.resolve({
        items: [
          aiMessage('saved', 'first answer'),
          { ...aiMessage('q', 'hello'), sender: 'human' },
        ],
        status: 'complete',
      });
      expect(await sent).toBe(false);
    });
    expect(result.current.messages).toEqual([]);
    expect(result.current.error).toBeNull();
  });

  it('keeps a completed reply accepted if the connection resets after done', async () => {
    vi.mocked(sendMessageStream).mockImplementationOnce(async (_, emit) => {
      emit({ type: 'data', text: 'draft' });
      emit({ type: 'done', text: '', message: aiMessage('reply', 'final') });
      throw new Error('reset');
    });
    const { result } = renderHook(() => useChat());
    await act(async () => {
      expect(await result.current.sendMessage('hello')).toBe(true);
    });
    expect(result.current.messages.map((row) => row.text)).toEqual(['hello', 'final']);
    expect(result.current.error).toBeNull();
  });

  it('resolves true when the stream completes without an error chunk', async () => {
    vi.mocked(sendMessageStream).mockImplementation((async (
      _text: string,
      onChunk: (chunk: { type: string; text: string; message?: unknown }) => void,
    ) => {
      onChunk({ type: 'done', text: '', message: aiMessage('ok-1', 'Answer') });
    }) as never);

    const { result } = renderHook(() => useChat());

    let accepted: boolean | undefined;
    await act(async () => {
      accepted = await result.current.sendMessage('hello');
    });

    expect(accepted).toBe(true);
  });

  it('resolves false on an error chunk and on a transport failure', async () => {
    vi.mocked(sendMessageStream).mockImplementation((async (
      _text: string,
      onChunk: (chunk: { type: string; text: string }) => void,
    ) => {
      onChunk({ type: 'error', text: 'quota' });
    }) as never);

    const { result } = renderHook(() => useChat());

    let accepted: boolean | undefined;
    await act(async () => {
      accepted = await result.current.sendMessage('hello');
    });
    expect(accepted).toBe(false);

    vi.mocked(sendMessageStream).mockImplementation((async () => {
      throw new Error('offline');
    }) as never);

    await act(async () => {
      accepted = await result.current.sendMessage('again');
    });
    expect(accepted).toBe(false);
  });

  it('resolves false when nothing could be sent', async () => {
    const { result } = renderHook(() => useChat());

    let accepted: boolean | undefined;
    await act(async () => {
      accepted = await result.current.sendMessage('   ');
    });
    expect(accepted).toBe(false);
  });
});

it('reconciles a sent turn on history retry without dropping an older identical question', async () => {
  const human = { ...aiMessage('saved', 'Hello'), sender: 'human' as const };
  const reply = aiMessage('answer', 'Hi back');
  vi.mocked(getMessages)
    .mockResolvedValueOnce({ items: [], status: 'unavailable' })
    .mockResolvedValueOnce({
      items: [reply, human, { ...human, id: 'older' }],
      status: 'complete',
    });
  vi.mocked(sendMessageStream).mockImplementationOnce(async (_, emit) => {
    emit({ type: 'done', text: '', message: reply });
  });
  const { result } = renderHook(() => useChat());
  await act(() => result.current.loadHistory());
  await act(async () => {
    await result.current.sendMessage('Hello');
  });
  await act(() => result.current.loadHistory());
  expect(result.current.messages.map((m) => m.id)).toEqual(['older', 'saved', 'answer']);
});
