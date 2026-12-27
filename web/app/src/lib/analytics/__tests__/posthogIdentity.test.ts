import { PostHog, type CaptureResult } from 'posthog-js';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/omiFlags', () => ({ omiFlagEnabled: vi.fn(), resetOmiFlags: vi.fn() }));

let sent: CaptureResult[];

/** A page load: a new SDK that reads the identity the last one stored. */
async function openPage(posthog = new PostHog()) {
  vi.resetModules();
  vi.doMock('posthog-js', () => ({ default: posthog }));
  posthog.on('eventCaptured', (event: CaptureResult) => sent.push(event));
  return (await import('@/lib/analytics/posthog')).PostHogManager;
}

const senders = (name: string) =>
  sent
    .filter((event) => event.event === name)
    .map((event) => event.properties.distinct_id);
const mergedInto = (account: string) =>
  sent
    .filter((event) => event.event === '$identify')
    .filter((event) => event.properties.distinct_id === account)
    .map((event) => event.properties.$anon_distinct_id);

beforeEach(() => {
  sent = [];
  localStorage.clear();
  sessionStorage.clear();
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response('{}', { status: 200 })),
  );
});
afterEach(() => vi.unstubAllGlobals());

describe('whose events they are', () => {
  it('follows a direct account switch', async () => {
    const analytics = await openPage();
    analytics.identify('first');
    analytics.track('Seen');
    analytics.identify('second');
    analytics.track('Seen');
    expect(senders('Seen')).toEqual(['first', 'second']);
    const sessions = sent
      .filter((event) => event.event === 'Seen')
      .map((event) => event.properties.$session_id);
    expect(sessions[0]).not.toBe(sessions[1]);
    expect(mergedInto('second')).not.toContain('first');
  });

  it('is nobody after the sign-in ended', async () => {
    const analytics = await openPage();
    analytics.identify('first');
    analytics.reset();
    analytics.track('Seen');
    expect(senders('Seen')).toHaveLength(1);
    expect(senders('Seen')).not.toContain('first');
  });

  it.each([
    ['another account', 'second'],
    ['nobody', undefined],
  ])('holds early events until auth answers with %s', async (_name, next) => {
    (await openPage()).identify('first');
    sent = [];
    const analytics = await openPage();
    analytics.pageView('Login');
    expect(sent).toEqual([]);
    if (next) analytics.identify(next);
    else analytics.reset();
    analytics.track('Seen');
    analytics.identify('third');
    expect(senders('Login Page Viewed')).toEqual(senders('Seen'));
    expect(senders('Seen')).toHaveLength(1);
    expect(senders('Seen')).not.toContain('first');
    if (next) expect(senders('Seen')).toEqual([next]);
  });

  it('drops early events when the SDK does not start', async () => {
    const posthog = new PostHog();
    vi.spyOn(posthog, 'init').mockImplementationOnce(() => {
      throw new Error('blocked');
    });
    const analytics = await openPage(posthog);
    analytics.pageView('Login');
    analytics.identify('first');
    analytics.track('Seen');
    analytics.identify('second');
    analytics.track('Seen');
    expect(senders('Login Page Viewed')).toEqual([]);
    expect(senders('Seen')).toEqual(['second']);
  });

  it('keeps the time of a held event', async () => {
    const analytics = await openPage();
    vi.useFakeTimers({ now: new Date('2026-01-01T00:00:00Z'), toFake: ['Date'] });
    analytics.pageView('Login');
    vi.setSystemTime(new Date('2026-01-01T00:00:05Z'));
    analytics.identify('first');
    vi.useRealTimers();
    const event = sent.find(({ event }) => event === 'Login Page Viewed');
    expect(event?.timestamp).toEqual(new Date('2026-01-01T00:00:00Z'));
  });

  it('keeps one identity for the same account and one for a signed-out browser', async () => {
    (await openPage()).identify('first');
    const again = await openPage();
    again.identify('first');
    again.track('Seen');
    expect(senders('Seen')).toEqual(['first']);
    expect(mergedInto('first')).toHaveLength(1);

    again.reset();
    again.track('Signed out');
    const later = await openPage();
    later.reset();
    later.track('Signed out');
    expect(new Set(senders('Signed out')).size).toBe(1);
  });
});
