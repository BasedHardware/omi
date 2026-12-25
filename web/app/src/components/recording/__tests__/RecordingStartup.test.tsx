import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { RecordingController } from '../RecordingController';
import { RecordingProvider, useRecordingContext } from '../RecordingContext';
import { ToastProvider } from '@/components/ui/Toast';

const fakes = vi.hoisted(() => ({
  sockets: [] as Array<{
    connect: ReturnType<typeof vi.fn>;
    disconnect: ReturnType<typeof vi.fn>;
    sendAudio: ReturnType<typeof vi.fn>;
  }>,
  captures: [] as Array<{
    start: ReturnType<typeof vi.fn>;
    stop: ReturnType<typeof vi.fn>;
    pause: ReturnType<typeof vi.fn>;
    resume: ReturnType<typeof vi.fn>;
  }>,
  getPreferences: vi.fn(),
  connect: vi.fn(),
  startCapture: vi.fn(),
  realCapture: false,
  socketOptions: [] as Array<
    Parameters<typeof import('@/lib/transcriptionSocket').createTranscriptionSocket>[0]
  >,
  reconnectDisabled: false,
  track: vi.fn(),
  finalize: vi.fn(),
  fallbackFinalize: vi.fn(),
  processors: [] as Array<{
    onaudioprocess:
      | null
      | ((event: { inputBuffer: { getChannelData: () => Float32Array } }) => void);
  }>,
}));

vi.mock('@/lib/api', () => ({
  getTranscriptionPreferences: fakes.getPreferences,
  finalizeConversationById: fakes.finalize,
  processInProgressConversation: fakes.fallbackFinalize,
}));
vi.mock('@/lib/analytics/posthog', () => ({
  PostHogManager: {
    isFeatureEnabled: async (key: string) =>
      key === 'web-recorder-reconnect-disabled' && fakes.reconnectDisabled,
    track: fakes.track,
  },
}));
vi.mock('@/lib/recordingBroadcast', () => ({
  createRecordingChannel: () => null,
  broadcastStateUpdate: vi.fn(),
  broadcastSegmentsUpdate: vi.fn(),
}));
vi.mock('@/lib/transcriptionSocket', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/transcriptionSocket')>()),
  createTranscriptionSocket: (
    options: Parameters<
      typeof import('@/lib/transcriptionSocket').createTranscriptionSocket
    >[0],
  ) => {
    fakes.socketOptions.push(options);
    const socket = {
      connect: vi.fn(() => fakes.connect()),
      disconnect: vi.fn(),
      sendAudio: vi.fn(),
    };
    fakes.sockets.push(socket);
    return socket;
  },
}));
vi.mock('@/lib/audioCapture', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/audioCapture')>();
  return {
    isAudioCaptureSupported: () => true,
    createAudioCapture: (
      options: Parameters<typeof import('@/lib/audioCapture').createAudioCapture>[0],
    ) => {
      if (fakes.realCapture) return actual.createAudioCapture(options);
      const capture = {
        start: vi.fn(() => fakes.startCapture()),
        stop: vi.fn(),
        pause: vi.fn(),
        resume: vi.fn(),
      };
      fakes.captures.push(capture);
      return capture;
    },
  };
});

let context: ReturnType<typeof useRecordingContext>;
function Harness() {
  context = useRecordingContext();
  return <p>{context.state}</p>;
}
function mount() {
  render(
    <RecordingProvider>
      <ToastProvider>
        <RecordingController />
        <Harness />
      </ToastProvider>
    </RecordingProvider>,
  );
}
function deferred() {
  let resolve!: () => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<void>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
}

describe('recording startup ownership', () => {
  beforeEach(() => {
    fakes.realCapture = false;
    fakes.reconnectDisabled = false;
    fakes.processors.length = 0;
    fakes.socketOptions.length = 0;
    fakes.finalize.mockResolvedValue(undefined);
    fakes.fallbackFinalize.mockResolvedValue(undefined);
    fakes.sockets.length = 0;
    fakes.captures.length = 0;
    fakes.getPreferences.mockResolvedValue({ language: 'en' });
    fakes.connect.mockResolvedValue(undefined);
    fakes.startCapture.mockResolvedValue(undefined);
  });
  afterEach(() => {
    if (context.durationIntervalRef.current)
      clearInterval(context.durationIntervalRef.current);
    cleanup();
    vi.clearAllTimers();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('control: one start followed by stop releases its socket and capture', async () => {
    mount();
    await act(async () => {
      await context.startRecording();
    });
    expect(context.state).toBe('recording');
    await act(async () => {
      await context.stopRecording();
    });
    expect(fakes.sockets[0].disconnect).toHaveBeenCalledOnce();
    expect(fakes.captures[0].stop).toHaveBeenCalledOnce();
  });

  it('keeps the microphone on while reconnecting and reports the outage', async () => {
    mount();
    await act(async () => {
      await context.startRecording();
    });
    const options = fakes.socketOptions[0];
    expect(options.surviveOutages).toBe(true);
    act(() => options.onReconnecting?.());
    expect(context.state).toBe('recording');
    expect(context.isReconnecting).toBe(true);
    expect(fakes.captures[0].stop).not.toHaveBeenCalled();
    act(() =>
      options.onOutageEnd?.({
        outcome: 'recovered',
        outageSeconds: 150,
        deliveredSeconds: 120,
        unsavedSeconds: 30,
      }),
    );
    expect(context.isReconnecting).toBe(false);
    expect(screen.getByText(/^Reconnected\. About 30 sec/)).toBeInTheDocument();
    expect(fakes.track).toHaveBeenCalledWith('Recording Outage Ended', {
      outcome: 'recovered',
      outage_seconds: 150,
      delivered_seconds: 120,
      unsaved_seconds: 30,
    });
  });

  it('releases the microphone and says why when the socket gives up', async () => {
    mount();
    await act(async () => {
      await context.startRecording();
    });
    act(() => fakes.socketOptions[0].onError('Recording stopped. Lost audio.'));
    expect(context.state).toBe('idle');
    expect(fakes.captures[0].stop).toHaveBeenCalledOnce();
    expect(screen.getByText('Recording stopped. Lost audio.')).toBeInTheDocument();
  });

  it('the kill switch turns outage handling off', async () => {
    fakes.reconnectDisabled = true;
    mount();
    await act(async () => {
      await context.startRecording();
    });
    expect(fakes.socketOptions[0].surviveOutages).toBe(false);
  });

  it('two overlapping Starts leave no recording resources alive after Stop', async () => {
    const gate = deferred();
    fakes.connect.mockReturnValue(gate.promise);
    mount();
    let first!: Promise<void>;
    let second!: Promise<void>;
    act(() => {
      first = context.startRecording();
      second = context.startRecording();
    });
    await waitFor(() => expect(fakes.sockets.length).toBeGreaterThan(0));
    await act(async () => {
      gate.resolve();
      await Promise.all([first, second]);
    });
    await act(async () => {
      await context.stopRecording();
    });
    expect(context.state).toBe('idle');
    expect(
      fakes.sockets.filter((socket) => socket.disconnect.mock.calls.length === 0),
    ).toHaveLength(0);
    expect(
      fakes.captures.filter((capture) => capture.stop.mock.calls.length === 0),
    ).toHaveLength(0);
  });

  it('Stop while connecting cancels startup before microphone capture', async () => {
    const gate = deferred();
    fakes.connect.mockReturnValue(gate.promise);
    mount();
    let starting!: Promise<void>;
    act(() => {
      starting = context.startRecording();
    });
    await waitFor(() => expect(fakes.sockets).toHaveLength(1));
    await act(async () => {
      await context.stopRecording();
    });
    await act(async () => {
      gate.resolve();
      await starting;
    });
    expect(context.state).toBe('idle');
    expect(fakes.captures).toHaveLength(0);
    expect(fakes.sockets[0].disconnect).toHaveBeenCalled();
    expect(fakes.finalize).not.toHaveBeenCalled();
    expect(fakes.fallbackFinalize).not.toHaveBeenCalled();
  });

  it('pagehide while connecting prevents a late startup from acquiring the microphone', async () => {
    const gate = deferred();
    fakes.connect.mockReturnValue(gate.promise);
    mount();
    let starting!: Promise<void>;
    act(() => {
      starting = context.startRecording();
    });
    await waitFor(() => expect(fakes.sockets).toHaveLength(1));
    act(() => {
      window.dispatchEvent(new Event('pagehide'));
    });
    await act(async () => {
      gate.resolve();
      await starting;
    });
    expect(fakes.captures).toHaveLength(0);
    expect(fakes.sockets[0].disconnect).toHaveBeenCalled();
    expect(fakes.finalize).not.toHaveBeenCalled();
    expect(fakes.fallbackFinalize).not.toHaveBeenCalled();
  });
  it('real audio capture control: normal Stop ends the microphone track', async () => {
    const tracks = fakeAudioDevices();
    mount();
    await act(async () => {
      await context.startRecording();
    });
    await act(async () => {
      await context.stopRecording();
    });
    expect(tracks).toHaveLength(1);
    expect(tracks[0].stop).toHaveBeenCalledOnce();
  });
  it('real audio capture: two Starts followed by Stop leave no live microphone track', async () => {
    const tracks = fakeAudioDevices();
    mount();
    await act(async () => {
      await Promise.all([context.startRecording(), context.startRecording()]);
    });
    await act(async () => {
      await context.stopRecording();
    });
    expect(context.state).toBe('idle');
    expect
      .soft(tracks.filter((track) => track.stop.mock.calls.length === 0))
      .toHaveLength(0);
    // Only a live track can deliver another audio event after Stop.
    if (tracks[0].stop.mock.calls.length === 0) {
      fakes.processors[0].onaudioprocess?.({
        inputBuffer: { getChannelData: () => new Float32Array([0.2, 0.3, 0.4]) },
      });
    }
    expect.soft(fakes.sockets[0].sendAudio).not.toHaveBeenCalled();
  });

  it('stops, saves and says why when the microphone disconnects', async () => {
    const tracks = fakeAudioDevices();
    mount();
    await act(async () => {
      await context.startRecording();
    });
    expect(context.state).toBe('recording');
    await act(async () => {
      tracks[0].dispatchEvent(new Event('ended'));
    });
    expect(context.state).toBe('idle');
    expect(fakes.finalize).toHaveBeenCalledWith(
      fakes.socketOptions[0].clientConversationId,
    );
    expect(screen.getByText(/microphone was disconnected/)).toBeInTheDocument();
  });

  it('keeps recording the microphone and says so when computer audio stops', async () => {
    const tracks = fakeAudioDevices();
    mount();
    await act(async () => {
      await context.startRecording('mic-and-system');
    });
    await act(async () => {
      tracks[1].dispatchEvent(new Event('ended'));
    });
    expect(context.state).toBe('recording');
    expect(screen.getByText(/Computer audio stopped/)).toBeInTheDocument();
  });

  it('does not count paused time in the duration', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] });
    mount();
    await act(async () => {
      await context.startRecording();
    });
    act(() => void vi.advanceTimersByTime(10_000));
    expect(context.duration).toBe(10);
    act(() => context.pauseRecording());
    act(() => void vi.advanceTimersByTime(300_000));
    expect(context.duration).toBe(10);
    act(() => context.resumeRecording());
    act(() => void vi.advanceTimersByTime(5_000));
    expect(context.duration).toBe(15);
  });

  it('Stop before preferences resolve acquires no recording resources', async () => {
    const gate = deferred();
    fakes.getPreferences.mockReturnValue(gate.promise.then(() => ({ language: 'en' })));
    mount();
    let starting!: Promise<void>;
    act(() => {
      starting = context.startRecording();
    });
    await act(async () => {
      await context.stopRecording();
      gate.resolve();
      await starting;
    });
    expect(context.state).toBe('idle');
    expect(fakes.sockets).toHaveLength(0);
    expect(fakes.finalize).not.toHaveBeenCalled();
  });

  it.each(['resolve', 'reject'] as const)(
    'a cancelled capture that later %ss cannot affect a replacement',
    async (outcome) => {
      const gate = deferred();
      fakes.startCapture.mockReturnValueOnce(gate.promise);
      mount();
      let first!: Promise<void>;
      act(() => {
        first = context.startRecording();
      });
      await waitFor(() => expect(fakes.captures).toHaveLength(1));
      const retiredCallbacks = fakes.socketOptions[0];
      await act(async () => {
        await context.stopRecording();
        await context.startRecording();
      });
      expect(context.state).toBe('recording');
      act(() => {
        retiredCallbacks.onConversationSession?.('old-id');
      });
      await act(async () => {
        if (outcome === 'resolve') gate.resolve();
        else gate.reject(new Error('late failure'));
        await first;
      });
      expect(context.state).toBe('recording');
      expect(context.error).toBeNull();
      expect(fakes.captures[1].stop).not.toHaveBeenCalled();
      expect(fakes.sockets[1].disconnect).not.toHaveBeenCalled();
      const newId = fakes.socketOptions[1].clientConversationId;
      await act(async () => {
        await context.stopRecording();
      });
      expect(fakes.finalize).toHaveBeenCalledWith(newId);
      expect(fakes.fallbackFinalize).not.toHaveBeenCalled();
    },
  );

  it('provider teardown retires pending startup', async () => {
    const gate = deferred();
    fakes.connect.mockReturnValue(gate.promise);
    mount();
    let starting!: Promise<void>;
    act(() => {
      starting = context.startRecording();
    });
    await waitFor(() => expect(fakes.sockets).toHaveLength(1));
    cleanup();
    await act(async () => {
      gate.resolve();
      await starting;
    });
    expect(fakes.captures).toHaveLength(0);
    expect(fakes.sockets[0].disconnect).toHaveBeenCalled();
  });
});

function fakeAudioDevices() {
  fakes.realCapture = true;
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
  const tracks: Array<EventTarget & { stop: ReturnType<typeof vi.fn> }> = [];
  const node = () => ({
    connect: vi.fn(),
    disconnect: vi.fn(),
    fftSize: 256,
    gain: { value: 1 },
    getFloatTimeDomainData: vi.fn(),
  });
  class FakeAudioContext {
    sampleRate = 48000;
    destination = node();
    audioWorklet = { addModule: vi.fn().mockResolvedValue(undefined) };
    createMediaStreamSource = node;
    createAnalyser = node;
    createGain = node;
    createScriptProcessor = () => {
      const processor = {
        ...node(),
        onaudioprocess: null as
          | null
          | ((event: { inputBuffer: { getChannelData: () => Float32Array } }) => void),
      };
      fakes.processors.push(processor);
      return processor;
    };
    close = vi.fn().mockResolvedValue(undefined);
  }
  vi.stubGlobal('AudioContext', FakeAudioContext);
  vi.stubGlobal(
    'AudioWorkletNode',
    class {
      connect = vi.fn();
      disconnect = vi.fn();
      port = { onmessage: null };
    },
  );
  vi.stubGlobal('navigator', {
    mediaDevices: {
      getDisplayMedia: vi.fn(async () => {
        const track = Object.assign(new EventTarget(), { stop: vi.fn() });
        tracks.push(track);
        return {
          getTracks: () => [track],
          getAudioTracks: () => [track],
          getVideoTracks: () => [],
        };
      }),
      getUserMedia: vi.fn(async () => {
        const track = Object.assign(new EventTarget(), { stop: vi.fn() });
        tracks.push(track);
        return { getTracks: () => [track] };
      }),
    },
  });
  return tracks;
}
