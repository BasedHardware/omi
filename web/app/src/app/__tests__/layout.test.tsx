import { act, render, screen } from '@testing-library/react';
import { useEffect } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useToast } from '@/components/ui/Toast';
import { useRecordingContext } from '@/components/recording';
import RootLayout from '../layout';

const fakes = vi.hoisted(() => ({
  notify: (_user: unknown) => {},
  deleteFCMToken: vi.fn(async () => {}),
  mounts: 0,
}));

vi.mock('@/lib/firebase', () => ({
  auth: { currentUser: null },
  getIdToken: async () => null,
  onAuthStateChange: (callback: (user: unknown) => void) => {
    fakes.notify = callback;
    return () => {};
  },
  completeRedirectSignIn: async () => null,
  deleteFCMToken: fakes.deleteFCMToken,
}));
vi.mock('@/lib/analytics/posthog', () => ({
  PostHogManager: { init: vi.fn(), identify: vi.fn(), track: vi.fn(), reset: vi.fn() },
}));
vi.mock('@/components/public-build-canary', () => ({ PublicBuildCanary: () => null }));

let recording: ReturnType<typeof useRecordingContext>;
let toast: ReturnType<typeof useToast>;
function Page() {
  recording = useRecordingContext();
  toast = useToast();
  useEffect(() => {
    fakes.mounts += 1;
  }, []);
  return <p data-testid="words">{recording.segments.map((s) => s.text).join()}</p>;
}
const signIn = (uid: string | null) => act(async () => fakes.notify(uid && { uid }));

describe('session state above the pages', () => {
  beforeEach(() => {
    fakes.mounts = 0;
    fakes.deleteFCMToken.mockClear();
    localStorage.clear();
  });

  it('starts recording state and toasts over when a sign-in ends', async () => {
    render(
      <RootLayout>
        <Page />
      </RootLayout>,
    );
    await signIn(null);
    await signIn('first');
    expect(fakes.mounts).toBe(1); // signing in keeps the page that did it
    act(() => {
      recording.setSegments([
        { id: '1', text: 'spoken', speaker: 0, isUser: true, timestamp: 0 },
      ]);
      toast.showToast('Saved', 'success', 0);
    });
    expect(screen.getByTestId('words')).toHaveTextContent('spoken');
    await signIn('first');
    expect(screen.getByText('Saved')).toBeInTheDocument();

    await signIn('second');
    expect(screen.getByTestId('words')).toBeEmptyDOMElement();
    expect(screen.queryByText('Saved')).toBeNull();
    expect(fakes.mounts).toBe(2);
  });

  it('deletes the push token of a sign-in that ended', async () => {
    render(
      <RootLayout>
        <Page />
      </RootLayout>,
    );
    await signIn('first');
    localStorage.setItem(
      'omi-fcm-token',
      JSON.stringify({ owner: 'first', token: 'token' }),
    );
    await signIn('first');
    expect(fakes.deleteFCMToken).not.toHaveBeenCalled();
    await signIn(null);
    expect(fakes.deleteFCMToken).toHaveBeenCalledOnce();
    expect(localStorage.getItem('omi-fcm-token')).toBeNull();
  });
});
