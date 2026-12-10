/** @jest-environment node */

const mockGetItem = jest.fn();
const mockSetItem = jest.fn();
const mockRemoveItem = jest.fn();
const mockIsConnected = jest.fn();
const mockSpeakOnOmi = jest.fn();

jest.mock('@react-native-async-storage/async-storage', () => ({
  __esModule: true,
  default: {
    getItem: (...args: unknown[]) => mockGetItem(...args),
    setItem: (...args: unknown[]) => mockSetItem(...args),
    removeItem: (...args: unknown[]) => mockRemoveItem(...args),
  },
}));

jest.mock('./omiBle', () => ({
  omiBle: {
    isConnected: (...args: unknown[]) => mockIsConnected(...args),
  },
}));

jest.mock('./tts', () => ({
  tts: {
    speakOnOmi: (...args: unknown[]) => mockSpeakOnOmi(...args),
  },
}));

async function waitFor(cond: () => void, tries = 100): Promise<void> {
  for (let i = 0; i < tries; i++) {
    try {
      cond();
      return;
    } catch {
      await new Promise((r) => setTimeout(r, 5));
    }
  }
  cond();
}

describe('devkitNotificationSpeaker', () => {
  beforeEach(() => {
    jest.resetModules();
    jest.clearAllMocks();
    mockGetItem.mockResolvedValue(null);
    mockSetItem.mockResolvedValue(undefined);
    mockRemoveItem.mockResolvedValue(undefined);
    mockIsConnected.mockResolvedValue(false);
    mockSpeakOnOmi.mockResolvedValue(true);
  });

  it('normalizes and formats notification speech text', async () => {
    const { __test__ } = await import('./devkitNotificationSpeaker');
    expect(__test__.notificationSpeechText({ id: '1', title: 'Meeting', body: 'Starts now', createdAt: 1 })).toBe(
      'Meeting. Starts now'
    );
    expect(__test__.normalizeNotification({ id: ' 1 ', title: ' Hi ', createdAt: 1 })).toEqual({
      id: '1',
      title: 'Hi',
      body: undefined,
      source: 'other',
      createdAt: 1,
    });
  });

  it('prunes stale and over-limit notifications', async () => {
    const { __test__ } = await import('./devkitNotificationSpeaker');
    const now = 1_000_000;
    const queue = Array.from({ length: __test__.MAX_QUEUE + 2 }, (_, i) => ({
      id: String(i),
      title: `n${i}`,
      createdAt: now - i,
    }));
    const pruned = __test__.prune(queue, now);
    expect(pruned.length).toBe(__test__.MAX_QUEUE);
    // FIFO queue: keep the newest tail, drop the oldest two.
    expect(pruned[0]?.id).toBe('2');
    expect(pruned[pruned.length - 1]?.id).toBe(String(__test__.MAX_QUEUE + 1));
  });

  it('speaks immediately when enabled and connected', async () => {
    mockGetItem.mockImplementation(async (key: string) => (key.endsWith('enabled.v1') ? 'true' : null));
    mockIsConnected.mockResolvedValue(true);
    const { enqueueDevkitNotification } = await import('./devkitNotificationSpeaker');

    const result = await enqueueDevkitNotification({ id: 'n1', title: 'Calendar', body: 'Standup', createdAt: Date.now() });

    expect(result).toBe('spoken');
    expect(mockSpeakOnOmi).toHaveBeenCalledWith('Calendar. Standup');
    expect(mockSetItem).not.toHaveBeenCalledWith(expect.stringContaining('queue.v1'), expect.anything());
  });

  it('queues when disconnected and flushes on reconnect', async () => {
    mockGetItem.mockImplementation(async (key: string) => {
      if (key.endsWith('enabled.v1')) return 'true';
      if (key.endsWith('queue.v1')) {
        return JSON.stringify([{ id: 'n1', title: 'Calendar', body: 'Standup', createdAt: Date.now(), source: 'calendar' }]);
      }
      return null;
    });
    mockIsConnected.mockResolvedValue(false);
    const { enqueueDevkitNotification, flushDevkitNotificationQueue } = await import('./devkitNotificationSpeaker');

    const queued = await enqueueDevkitNotification({ id: 'n2', title: 'Reminder', body: 'Stretch', createdAt: Date.now() });
    expect(queued).toBe('queued');

    mockIsConnected.mockResolvedValue(true);
    const spoken = await flushDevkitNotificationQueue();
    expect(spoken).toBe(1);
    expect(mockSpeakOnOmi).toHaveBeenCalled();
  });

  it('keeps a notification enqueued while a flush is speaking', async () => {
    const store = new Map<string, string>();
    store.set('devkit.notificationSpeaker.enabled.v1', 'true');
    store.set(
      'devkit.notificationSpeaker.queue.v1',
      JSON.stringify([{ id: 'n1', title: 'Calendar', body: 'Standup', createdAt: Date.now() }])
    );
    mockGetItem.mockImplementation(async (key: string) => store.get(key) ?? null);
    mockSetItem.mockImplementation(async (key: string, value: string) => {
      store.set(key, value);
    });
    mockRemoveItem.mockImplementation(async (key: string) => {
      store.delete(key);
    });

    // The flush starts connected; the enqueue that races it sees a disconnect.
    let connected = true;
    mockIsConnected.mockImplementation(async () => connected);

    let finishSpeaking!: () => void;
    mockSpeakOnOmi.mockImplementationOnce(
      () =>
        new Promise<boolean>((resolve) => {
          finishSpeaking = () => resolve(true);
        })
    );

    const { enqueueDevkitNotification, flushDevkitNotificationQueue } = await import('./devkitNotificationSpeaker');
    const flush = flushDevkitNotificationQueue();
    await waitFor(() => expect(mockSpeakOnOmi).toHaveBeenCalledTimes(1));

    connected = false;
    await enqueueDevkitNotification({ id: 'n2', title: 'Reminder', body: 'Stretch', createdAt: Date.now() });

    connected = true;
    finishSpeaking();
    await expect(flush).resolves.toBe(1);

    const persisted = JSON.parse(store.get('devkit.notificationSpeaker.queue.v1') ?? '[]') as { id: string }[];
    expect(persisted.map((n) => n.id)).toEqual(['n2']);
  });
});
