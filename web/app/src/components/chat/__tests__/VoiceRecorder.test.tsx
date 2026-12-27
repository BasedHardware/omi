import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ChatPanel } from '@/components/chat/ChatPanel';
import { ChatComposer } from '@/components/chat/ChatComposer';
import { ChatProvider, useChat } from '@/components/chat/ChatContext';
import {
  chatDraftKeys,
  clearChatDraft,
  readChatDraft,
} from '@/components/chat/chatDraft';
import { InlineVoiceRecorder } from '@/components/chat/VoiceRecorder';
import { transcribeVoiceMessage } from '@/lib/api';
import { setCacheOwner } from '@/lib/cache';

vi.mock('@/lib/api', () => ({
  transcribeVoiceMessage: vi.fn(),
  getMessages: vi.fn(async () => ({ items: [], status: 'complete' })),
}));
vi.mock('@/lib/analytics/posthog', () => ({ PostHogManager: { track: vi.fn() } }));
vi.mock('@tschk/moonshine-next/navigation', () => ({ useRouter: () => ({}) }));

class FakeRecorder {
  static isTypeSupported = () => true;
  state = 'inactive';
  mimeType = 'audio/webm';
  ondataavailable = (_event: { data: Blob }) => {};
  onstop = () => {};
  start() {
    this.state = 'recording';
  }
  stop() {
    this.state = 'inactive';
    this.ondataavailable({ data: new Blob(['audio']) });
    this.onstop();
  }
}

const stopTrack = vi.fn();
const getUserMedia = vi.fn();
const onTranscript = vi.fn();
const click = () => act(async () => void fireEvent.click(screen.getByRole('button')));

beforeEach(() => {
  vi.clearAllMocks();
  getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: stopTrack }] });
  vi.stubGlobal('MediaRecorder', FakeRecorder);
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } });
  setCacheOwner('first');
  clearChatDraft(chatDraftKeys.panel);
  clearChatDraft(chatDraftKeys.home);
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('InlineVoiceRecorder', () => {
  it('appends to the draft edited while transcription was pending', async () => {
    let finish = (_text: string) => {};
    vi.mocked(transcribeVoiceMessage).mockReturnValue(
      new Promise((resolve) => (finish = resolve)),
    );
    const composer = (draft: string) => (
      <InlineVoiceRecorder onTranscript={(words) => onTranscript(draft + words)} />
    );
    const { rerender } = render(composer('old '));
    await click();
    await click();
    rerender(composer('edited '));
    await act(async () => finish('words'));
    expect(onTranscript).toHaveBeenCalledWith('edited words');
  });

  it('hands over the transcript', async () => {
    vi.mocked(transcribeVoiceMessage).mockResolvedValue('hello');
    render(<InlineVoiceRecorder onTranscript={onTranscript} />);
    await click();
    await click();
    expect(onTranscript).toHaveBeenCalledWith('hello');
  });

  it('drops a transcript that arrives after its sign-in ended', async () => {
    let answer = (_text: string) => {};
    vi.mocked(transcribeVoiceMessage).mockReturnValue(
      new Promise((done) => (answer = done)),
    );
    render(<InlineVoiceRecorder onTranscript={onTranscript} />);
    await click();
    await click();
    setCacheOwner('second');
    await act(async () => answer('hello'));
    expect(onTranscript).not.toHaveBeenCalled();
  });

  it('sends nothing recorded before the account changed', async () => {
    const { unmount } = render(<InlineVoiceRecorder onTranscript={onTranscript} />);
    await click();
    setCacheOwner('second');
    unmount();
    expect(stopTrack).toHaveBeenCalled();
    expect(transcribeVoiceMessage).not.toHaveBeenCalled();
  });

  it('releases a microphone granted after it has unmounted', async () => {
    let grant = (_stream: unknown) => {};
    getUserMedia.mockReturnValue(new Promise((done) => (grant = done)));
    const { unmount } = render(<InlineVoiceRecorder onTranscript={onTranscript} />);
    await click();
    unmount();
    await act(async () => grant({ getTracks: () => [{ stop: stopTrack }] }));
    expect(stopTrack).toHaveBeenCalled();
  });
});

function PanelControls() {
  const { toggleChat, selectChatSession } = useChat();
  return (
    <>
      <button onClick={toggleChat}>Toggle panel</button>
      <button onClick={() => selectChatSession('other')}>Switch thread</button>
      <ChatPanel />
    </>
  );
}

const toggle = () => fireEvent.click(screen.getByText('Toggle panel'));
const input = () => screen.getByPlaceholderText('Ask anything...');

async function dictate() {
  let finish!: (text: string) => void;
  vi.mocked(transcribeVoiceMessage).mockReturnValueOnce(
    new Promise((resolve) => (finish = resolve)),
  );
  await act(
    async () => void fireEvent.click(screen.getByTitle('Click to start recording')),
  );
  fireEvent.click(screen.getByTitle('Click to stop and transcribe'));
  expect(transcribeVoiceMessage).toHaveBeenCalledOnce();
  return () => act(async () => finish('words'));
}

describe('dictation across navigation', () => {
  async function closeDuringTranscription() {
    render(
      <ChatProvider>
        <PanelControls />
      </ChatProvider>,
    );
    await act(async () => void toggle());
    fireEvent.change(input(), { target: { value: 'before' } });
    const finish = await dictate();
    toggle();
    await waitFor(() => expect(screen.queryByTitle('Transcribing...')).toBeNull());
    return finish;
  }

  it('keeps words that arrive while the panel is closed', async () => {
    const finish = await closeDuringTranscription();
    await finish();
    expect(readChatDraft(chatDraftKeys.panel)).toBe('before words');
    toggle();
    expect(input()).toHaveValue('before words');
  });

  it('appends to edits made after reopening the panel', async () => {
    const finish = await closeDuringTranscription();
    toggle();
    fireEvent.change(input(), { target: { value: 'after' } });
    await finish();
    expect(input()).toHaveValue('after words');
  });

  it('drops words if the account changes while the panel is closed', async () => {
    const finish = await closeDuringTranscription();
    setCacheOwner('second');
    await finish();
    expect(readChatDraft(chatDraftKeys.panel)).toBe('before');
  });

  it('releases the recorder if the chat changes before stop', async () => {
    render(
      <ChatProvider>
        <PanelControls />
      </ChatProvider>,
    );
    await act(async () => void toggle());
    await act(
      async () => void fireEvent.click(screen.getByTitle('Click to start recording')),
    );
    await act(async () => void fireEvent.click(screen.getByText('Switch thread')));
    fireEvent.click(screen.getByTitle('Click to stop and transcribe'));
    expect(transcribeVoiceMessage).not.toHaveBeenCalled();
    expect(screen.getByTitle('Click to start recording')).toBeEnabled();
  });

  it('drops words if the chat changes while the panel is closed', async () => {
    const finish = await closeDuringTranscription();
    fireEvent.click(screen.getByText('Switch thread'));
    await finish();
    expect(readChatDraft(chatDraftKeys.panel)).toBe('before');
  });

  it('appends to edits made after returning to Home', async () => {
    const home = <ChatComposer onSend={vi.fn()} isStreaming={false} />;
    const { unmount } = render(home);
    const finish = await dictate();
    unmount();
    render(home);
    fireEvent.change(input(), { target: { value: 'new draft' } });
    await finish();
    expect(input()).toHaveValue('new draft words');
    expect(readChatDraft(chatDraftKeys.home)).toBe('new draft words');
  });

  it('keeps words after leaving Home', async () => {
    const { unmount } = render(<ChatComposer onSend={vi.fn()} isStreaming={false} />);
    fireEvent.change(input(), { target: { value: 'home' } });
    const finish = await dictate();
    unmount();
    await finish();
    expect(readChatDraft(chatDraftKeys.home)).toBe('home words');
  });
});
