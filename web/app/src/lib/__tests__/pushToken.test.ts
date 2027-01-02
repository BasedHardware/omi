import { beforeEach, describe, expect, it, vi } from 'vitest';

const firebase = vi.hoisted(() => ({ deleteFCMToken: vi.fn() }));
vi.mock('@/lib/firebase', () => firebase);

async function load() {
  vi.resetModules();
  return import('@/lib/pushToken');
}

describe('push token ownership', () => {
  beforeEach(() => {
    localStorage.clear();
    firebase.deleteFCMToken.mockReset().mockResolvedValue(undefined);
  });

  it('keeps the token of the account that owns it', async () => {
    const push = await load();
    push.storePushToken('first', 'token');
    await push.releaseOtherPushToken('first');
    expect(firebase.deleteFCMToken).not.toHaveBeenCalled();
    expect(push.registeredPushToken('first')).toBe('token');
    expect(push.registeredPushToken('second')).toBeNull();
  });

  it('is due again after a day, or when the clock went back', async () => {
    const push = await load();
    const now = vi.spyOn(Date, 'now').mockReturnValue(1e12);
    push.storePushToken('first', 'token');
    for (const [hours, token] of [
      [23, 'token'],
      [24, null],
      [-1, null],
    ] as const) {
      now.mockReturnValue(1e12 + hours * 60 * 60 * 1000);
      expect(push.registeredPushToken('first')).toBe(token);
    }
    now.mockRestore();
  });

  it.each([null, 'second'])(
    'deletes the token when the account becomes %s',
    async (next) => {
      const push = await load();
      push.storePushToken('first', 'token');
      await push.releaseOtherPushToken(next);
      expect(firebase.deleteFCMToken).toHaveBeenCalledOnce();
      expect(localStorage.length).toBe(0);
    },
  );

  it('deletes a token whose registration did not finish', async () => {
    const push = await load();
    push.storePushToken('first', null);
    expect(push.registeredPushToken('first')).toBeNull();
    await push.releaseOtherPushToken(null);
    expect(firebase.deleteFCMToken).toHaveBeenCalledOnce();
  });

  it('replaces a token stored without an owner', async () => {
    const push = await load();
    localStorage.setItem('omi-fcm-token', 'bare:token');
    await push.releaseOtherPushToken('first');
    expect(firebase.deleteFCMToken).toHaveBeenCalledOnce();
  });

  it('tries again after a failed delete', async () => {
    const push = await load();
    push.storePushToken('first', 'token');
    firebase.deleteFCMToken.mockRejectedValueOnce(new Error('offline'));
    await expect(push.releaseOtherPushToken(null)).rejects.toThrow('offline');
    await push.releaseOtherPushToken('second');
    expect(firebase.deleteFCMToken).toHaveBeenCalledTimes(2);
    expect(localStorage.length).toBe(0);
  });

  it('keeps a token another tab stored during the delete', async () => {
    const push = await load();
    push.storePushToken('first', 'token');
    firebase.deleteFCMToken.mockImplementationOnce(async () =>
      push.storePushToken('second', 'next'),
    );
    await push.releaseOtherPushToken(null);
    expect(push.registeredPushToken('second')).toBe('next');
  });

  it('finishes one release before the next account asks', async () => {
    const push = await load();
    let done = () => {};
    firebase.deleteFCMToken.mockReturnValueOnce(new Promise<void>((r) => (done = r)));
    push.storePushToken('first', 'token');
    void push.releaseOtherPushToken(null);
    const ready = vi.fn();
    const next = push.releaseOtherPushToken('second').then(ready);
    await Promise.resolve();
    expect(ready).not.toHaveBeenCalled();
    done();
    await next;
    expect(firebase.deleteFCMToken).toHaveBeenCalledOnce();
  });
});
