import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const doubles = vi.hoisted(() => ({
  clients: [] as Array<{
    callbacks: {
      onReady: () => void;
      onClose: () => void;
      onExchange: (human: string, ai: string) => void;
      onUsage: (report: unknown) => void;
    };
    connect: ReturnType<typeof vi.fn>;
    stop: ReturnType<typeof vi.fn>;
    pause: ReturnType<typeof vi.fn>;
    resume: ReturnType<typeof vi.fn>;
  }>,
}));

vi.mock('@/lib/api', () => ({
  createGeminiLiveSession: vi.fn(async () => ({ token: 'session-token' })),
  reportGeminiLiveUsage: vi.fn(async () => undefined),
}));

vi.mock('@/lib/geminiLive', () => ({
  GeminiLiveClient: class {
    connect = vi.fn();
    stop = vi.fn();
    pause = vi.fn();
    resume = vi.fn();

    constructor(
      readonly callbacks: {
        onReady: () => void;
        onClose: () => void;
        onExchange: (human: string, ai: string) => void;
        onUsage: (report: unknown) => void;
      },
    ) {
      doubles.clients.push(this);
    }
  },
}));

const { useGeminiLive } = await import('@/hooks/useGeminiLive');
const { createGeminiLiveSession, reportGeminiLiveUsage } = await import('@/lib/api');
const { setCacheOwner } = await import('@/lib/cache');

beforeEach(() => {
  vi.clearAllMocks();
  doubles.clients = [];
});

describe('useGeminiLive session ownership', () => {
  it('ignores a retired client closing after its replacement becomes live', async () => {
    const { result } = renderHook(() =>
      useGeminiLive({ messages: [], onExchange: vi.fn(async () => undefined) }),
    );

    await act(async () => {
      await result.current.start();
    });
    const retired = doubles.clients[0]!;

    act(() => result.current.stop());
    await act(async () => {
      await result.current.start();
    });
    const replacement = doubles.clients[1]!;
    act(() => replacement.callbacks.onReady());
    await waitFor(() => expect(result.current.state).toBe('listening'));

    act(() => retired.callbacks.onClose());

    expect(result.current.state).toBe('listening');
    expect(replacement.connect).toHaveBeenCalledWith('session-token');
  });

  it('saves an exchange only within the sign-in that spoke it', async () => {
    setCacheOwner('first');
    const onExchange = vi.fn(async () => undefined);
    const { result } = renderHook(() => useGeminiLive({ messages: [], onExchange }));
    await act(async () => {
      await result.current.start();
    });
    const { callbacks } = doubles.clients[0]!;
    callbacks.onExchange('question', 'answer');
    expect(onExchange).toHaveBeenCalledOnce();

    setCacheOwner('second');
    callbacks.onExchange('late question', 'late answer');
    callbacks.onUsage({});
    expect(onExchange).toHaveBeenCalledOnce();
    expect(reportGeminiLiveUsage).not.toHaveBeenCalled();
  });

  it('does not start once its sign-in has ended', async () => {
    setCacheOwner('first');
    type Session = Awaited<ReturnType<typeof createGeminiLiveSession>>;
    let answer = (_session: Session) => {};
    vi.mocked(createGeminiLiveSession).mockReturnValueOnce(
      new Promise((done) => (answer = done)) as ReturnType<
        typeof createGeminiLiveSession
      >,
    );
    const { result, unmount } = renderHook(() =>
      useGeminiLive({ messages: [], onExchange: vi.fn(async () => undefined) }),
    );
    let started = Promise.resolve();
    act(() => {
      started = result.current.start();
    });
    setCacheOwner(null);
    unmount();
    answer({ token: 'session-token' } as Session);
    await started;
    expect(doubles.clients[0]!.stop).toHaveBeenCalled();
    expect(doubles.clients[0]!.connect).not.toHaveBeenCalled();
  });
});
