import { afterEach, describe, expect, it, vi } from 'vitest';
import { payloadToNotification } from '@/hooks/useNotifications';
import { waitUntilActive } from '@/lib/firebase';

function worker(state: ServiceWorkerState) {
  const target = Object.assign(new EventTarget(), { state });
  return {
    worker: target as unknown as ServiceWorker,
    become: (next: ServiceWorkerState) => {
      target.state = next;
      target.dispatchEvent(new Event('statechange'));
    },
  };
}

describe('waitUntilActive', () => {
  afterEach(() => vi.useRealTimers());

  it('resolves for an activated worker', async () => {
    await expect(waitUntilActive(worker('activated').worker)).resolves.toBeUndefined();
  });

  it('resolves once the worker activates', async () => {
    const pending = worker('installing');
    const result = waitUntilActive(pending.worker);
    pending.become('activated');
    await expect(result).resolves.toBeUndefined();
  });

  it('rejects a redundant worker', async () => {
    await expect(waitUntilActive(worker('redundant').worker)).rejects.toThrow(
      'redundant',
    );
  });

  it('rejects a worker that turns redundant', async () => {
    const pending = worker('installing');
    const result = waitUntilActive(pending.worker);
    pending.become('redundant');
    await expect(result).rejects.toThrow('redundant');
  });

  it('rejects a stalled worker after the timeout', async () => {
    vi.useFakeTimers();
    const result = expect(waitUntilActive(worker('installing').worker)).rejects.toThrow(
      'timed out',
    );
    await vi.advanceTimersByTimeAsync(10_000);
    await result;
  });
});

describe('payloadToNotification', () => {
  it('takes the body of a chat answer from its text', () => {
    const notification = payloadToNotification({
      data: { title: 'Omi', text: 'answer', navigate_to: '/chat/omi' },
    } as unknown as Parameters<typeof payloadToNotification>[0]);
    expect(notification.body).toBe('answer');
  });
});
