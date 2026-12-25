/**
 * WebSocket client for real-time transcription.
 * Connects to the Omi transcription API and streams audio data.
 */

import { getIdToken, auth } from './firebase';
import { getWebDeviceIdHash } from './clientDevice';

export interface TranscriptSegment {
  id: string;
  text: string;
  speaker: number;
  isUser: boolean;
  timestamp: number;
}

/** What happened to the audio captured while the connection was down. */
export interface OutageReport {
  outcome: 'recovered' | 'expired' | 'refused' | 'stopped';
  outageSeconds: number;
  /** Held in memory and queued for sending once the server was ready again. */
  deliveredSeconds: number;
  /** Never sent: past the memory limit, or still held when the recording ended. */
  unsavedSeconds: number;
}

export interface TranscriptionSocketOptions {
  language?: string;
  sampleRate?: number;
  /** Stable UUID so /v4/web/listen creates its own conversation (#5388). */
  clientConversationId?: string;
  onSegment: (segment: TranscriptSegment) => void;
  onError: (error: string) => void;
  onConnected: () => void;
  onDisconnected: () => void;
  /** Authoritative conversation id from conversation_session events. */
  onConversationSession?: (conversationId: string) => void;
  /** Explicit ready-event mode; absent on older servers means live. */
  onServerBatch?: (isBatch: boolean) => void;
  /** Hold audio and keep retrying through a dropped connection. Off: three quick retries. */
  surviveOutages?: boolean;
  /** An established connection dropped; audio is being held. */
  onReconnecting?: () => void;
  /** Called once per outage, before onError when the outage ended the recording. */
  onOutageEnd?: (report: OutageReport) => void;
}

type ConnectionState = 'disconnected' | 'connecting' | 'connected';

/** Plain words for lost audio, or '' when nothing was lost. */
export function unsavedAudioNotice(seconds: number): string {
  const total = Math.round(seconds);
  if (total < 1) return '';
  const minutes = Math.floor(total / 60);
  const parts = [minutes ? `${minutes} min` : '', total % 60 ? `${total % 60} sec` : ''];
  return `About ${parts.filter(Boolean).join(' ')} of audio was not saved.`;
}

/** Closes that repeat on every attempt: sign-in, quota, policy, unsupported audio. */
function isRefusal(event: CloseEvent): boolean {
  if (event.code === 1008) return event.reason !== 'Auth timeout';
  return event.code === 1003 || event.code >= 4000;
}

const WS_BASE_URL = process.env.NEXT_PUBLIC_WS_BASE_URL || 'wss://api.omi.me';

export class TranscriptionSocket {
  private ws: WebSocket | null = null;
  private options: TranscriptionSocketOptions;
  private state: ConnectionState = 'disconnected';
  private reconnectAttempts = 0;
  private maxReconnectAttempts = 3;
  private audioBuffer: Int16Array[] = [];
  private isBuffering = false;
  private connectionTimeout: ReturnType<typeof setTimeout> | null = null;
  private tokenRefreshInterval: ReturnType<typeof setInterval> | null = null;
  private isRefreshing = false; // Flag to indicate token refresh in progress
  private isAuthenticated = false; // Flag to indicate WebSocket auth completed
  private pendingToken: string | null = null; // Token for first-message auth
  // connect() settles on auth_response, so capture never starts into an unauthenticated ring.
  private pendingConnect: {
    resolve: () => void;
    reject: (error: Error) => void;
  } | null = null;
  // Set once audio was lost or the session failed for good; this instance never sends again.
  private sendBlocked = false;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  // Outage handling (surviveOutages). `outage` is set from the drop until audio flows again.
  private wasLive = false;
  private ownerUid: string | null = null; // Audio only ever goes to the account that recorded it
  private refused = false; // The server said the next attempt would fail too
  private outage: { startedAt: number; deadline: ReturnType<typeof setTimeout> } | null =
    null;
  private refreshNotice: ReturnType<typeof setTimeout> | null = null;
  private droppedSamples = 0;
  // Chunks handed to the browser that may still be in its send buffer.
  private inFlight: Int16Array[] = [];
  private inFlightBytes = 0;
  // Set while held audio is still going out; live audio queues behind it.
  private replayTimer: ReturnType<typeof setInterval> | null = null;
  private static readonly MAX_OUTAGE_MS = 5 * 60 * 1000;
  // The whole outage and some margin. At most 10.6 MB at 16 kHz.
  private static readonly MAX_HELD_SECONDS = 330;
  // Held audio leaves as 5 s at once, then 1.43x real time with live audio included. The
  // server hands audio to live transcription at 1.5x and holds 26 s; faster loses words.
  private static readonly REPLAY_BURST_SECONDS = 5;
  private static readonly REPLAY_TICK_MS = 700;
  private static readonly CONNECTION_TIMEOUT_MS = 15000; // 15 seconds
  private static readonly TOKEN_REFRESH_INTERVAL_MS = 50 * 60 * 1000; // 50 minutes (tokens expire at 60 min)

  constructor(options: TranscriptionSocketOptions) {
    this.options = {
      language: 'multi',
      sampleRate: 16000,
      ...options,
    };
  }

  private settleConnect(error?: Error): void {
    const pending = this.pendingConnect;
    this.pendingConnect = null;
    if (!pending) return;
    if (error) pending.reject(error);
    else pending.resolve();
  }

  private fail(message: string): void {
    this.isBuffering = false;
    this.audioBuffer = [];
    if (this.sendBlocked) return;
    this.sendBlocked = true;
    this.settleConnect(new Error(message));
    this.options.onError(message);
  }

  /** True once an established recording must outlive a dropped connection. */
  private get holdsAudio(): boolean {
    return this.options.surviveOutages === true && this.wasLive;
  }

  private seconds(samples: number): number {
    return samples / (this.options.sampleRate || 16000);
  }

  private heldSamples(): number {
    return this.audioBuffer.reduce((total, chunk) => total + chunk.length, 0);
  }

  /** Keep the newest audio up to the limit and count what falls out. */
  private trimHeldAudio(): void {
    let held = this.heldSamples();
    while (this.seconds(held) > TranscriptionSocket.MAX_HELD_SECONDS) {
      const dropped = this.audioBuffer.shift()!;
      held -= dropped.length;
      this.droppedSamples += dropped.length;
    }
  }

  /** Forget chunks the browser has already put on the network. */
  private trimInFlight(socket: WebSocket): void {
    while (
      this.inFlight.length > 0 &&
      this.inFlightBytes - this.inFlight[0].byteLength >= (socket.bufferedAmount || 0)
    ) {
      this.inFlightBytes -= this.inFlight.shift()!.byteLength;
    }
  }

  private beginOutage(): void {
    this.outage = {
      startedAt: Date.now(),
      deadline: setTimeout(() => {
        // Already back and only waiting for `ready`: send rather than give up.
        if (this.isAuthenticated) this.goLive();
        else
          this.giveUp('expired', 'Recording stopped. The connection did not come back.');
      }, TranscriptionSocket.MAX_OUTAGE_MS),
    };
  }

  private announceRefreshDelay(): void {
    this.clearRefreshNotice();
    this.options.onReconnecting?.();
  }

  private clearRefreshNotice(): void {
    if (this.refreshNotice !== null) clearTimeout(this.refreshNotice);
    this.refreshNotice = null;
  }

  /** The connection failed: hold audio and try again unless the server refused us. */
  private handleOutage(refusal?: string): void {
    this.state = 'disconnected';
    this.isAuthenticated = false;
    this.isRefreshing = false;
    this.isBuffering = true;
    this.stopReplay();
    this.audioBuffer = this.inFlight.concat(this.audioBuffer);
    this.inFlight = [];
    this.inFlightBytes = 0;
    this.trimHeldAudio();
    if (!this.outage) {
      this.beginOutage();
      this.options.onReconnecting?.();
    } else if (this.refreshNotice !== null) {
      this.announceRefreshDelay();
    }
    if (refusal) {
      this.giveUp('refused', refusal);
      return;
    }
    this.scheduleRetry();
  }

  private giveUp(outcome: 'expired' | 'refused', message: string): void {
    const socket = this.ws;
    this.ws = null;
    this.state = 'disconnected';
    this.isAuthenticated = false;
    this.clearConnectionTimeout();
    this.clearRetry();
    socket?.close();
    const unsavedSeconds = this.endOutage(outcome, this.heldSamples());
    this.fail(`${message} ${unsavedAudioNotice(unsavedSeconds)}`.trim());
  }

  private endOutage(outcome: OutageReport['outcome'], unsentSamples: number): number {
    if (!this.outage) return 0;
    const { startedAt, deadline } = this.outage;
    this.outage = null;
    clearTimeout(deadline);
    const unsavedSeconds = this.seconds(this.droppedSamples + unsentSamples);
    this.droppedSamples = 0;
    if (this.refreshNotice !== null) {
      this.clearRefreshNotice();
      if (!unsavedSeconds && outcome === 'recovered') return 0;
    }
    this.options.onOutageEnd?.({
      outcome,
      outageSeconds: (Date.now() - startedAt) / 1000,
      deliveredSeconds: this.seconds(this.heldSamples() - unsentSamples),
      unsavedSeconds,
    });
    return unsavedSeconds;
  }

  private scheduleRetry(): void {
    this.reconnectAttempts++;
    this.isBuffering = true;
    // Failures surface through onError; the rejected promise has no other reader.
    this.retryTimer = setTimeout(
      () => this.connect().catch(() => {}),
      1000 * this.reconnectAttempts,
    );
  }

  private clearRetry(): void {
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.retryTimer = null;
  }

  private stopReplay(): void {
    if (this.replayTimer !== null) clearInterval(this.replayTimer);
    this.replayTimer = null;
  }

  /** Everything held is sent. An uplink slower than speech can still have cost audio. */
  private finishReplay(): void {
    this.stopReplay();
    if (this.droppedSamples === 0) return;
    this.beginOutage();
    this.endOutage('recovered', 0);
  }

  /** Send up to `seconds` of held audio, oldest first. */
  private sendHeld(seconds: number): void {
    let budget = seconds * (this.options.sampleRate || 16000);
    while (budget > 0 && this.audioBuffer.length > 0) {
      const chunk = this.audioBuffer.shift()!;
      budget -= chunk.length;
      this.transmit(chunk);
    }
  }

  /** Send held audio in order at a pace the server can take, then stream directly. */
  private goLive(): void {
    // The account can change between sign-in and `ready`.
    if (this.holdsAudio && auth.currentUser?.uid !== this.ownerUid) {
      this.giveUp('refused', 'Recording stopped. You are signed out.');
      return;
    }
    this.clearConnectionTimeout();
    this.reconnectAttempts = 0;
    this.isRefreshing = false;
    this.isBuffering = false;
    this.wasLive = true;
    this.endOutage('recovered', 0);
    // Kill switch off-path: a short pre-connect buffer, sent at once.
    this.sendHeld(
      this.options.surviveOutages ? TranscriptionSocket.REPLAY_BURST_SECONDS : Infinity,
    );
    if (this.audioBuffer.length === 0) return;
    this.replayTimer = setInterval(() => {
      // A slow uplink: keep the audio here, where it is bounded and counted.
      const burst = TranscriptionSocket.REPLAY_BURST_SECONDS;
      if (this.seconds((this.ws?.bufferedAmount || 0) / 2) > burst) return;
      this.sendHeld(1);
      if (this.audioBuffer.length === 0) this.finishReplay();
    }, TranscriptionSocket.REPLAY_TICK_MS);
  }

  private clearConnectionTimeout(): void {
    if (this.connectionTimeout) {
      clearTimeout(this.connectionTimeout);
      this.connectionTimeout = null;
    }
  }

  private startTokenRefresh(): void {
    // Clear any existing interval
    this.stopTokenRefresh();

    // Set up periodic token refresh to handle long recordings
    this.tokenRefreshInterval = setInterval(() => {
      this.refreshConnection();
    }, TranscriptionSocket.TOKEN_REFRESH_INTERVAL_MS);
  }

  private stopTokenRefresh(): void {
    if (this.tokenRefreshInterval) {
      clearInterval(this.tokenRefreshInterval);
      this.tokenRefreshInterval = null;
    }
  }

  /**
   * Reconnect with a fresh token to handle token expiration for long recordings.
   * This gracefully closes the current connection and opens a new one.
   * The refresh is seamless - audio is buffered during the brief reconnection.
   */
  private async refreshConnection(): Promise<void> {
    if (this.state !== 'connected') {
      return;
    }

    // Set refreshing flag to prevent onDisconnected callback during refresh
    this.isRefreshing = true;

    // Buffer audio during reconnection
    this.isBuffering = true;
    this.stopReplay();

    // Token and device lookup happen before the socket timeout starts. Bound the
    // entire gap, but keep a normal refresh silent unless audio was lost.
    if (this.holdsAudio) {
      this.beginOutage();
      this.refreshNotice = setTimeout(
        () => this.announceRefreshDelay(),
        TranscriptionSocket.CONNECTION_TIMEOUT_MS,
      );
    }

    // Close current connection gracefully
    if (this.ws) {
      this.ws.close(1000, 'Token refresh');
      this.ws = null;
    }

    this.state = 'disconnected';
    this.isAuthenticated = false;
    // The browser delivers what it already buffered before that close completes.
    this.inFlight = [];
    this.inFlightBytes = 0;

    // Small delay to ensure clean disconnect
    await new Promise((resolve) => setTimeout(resolve, 100));
    if (!this.isRefreshing) return; // Stopped while waiting

    // A held recording retries through handleOutage, so there is nothing to report here.
    if (this.holdsAudio) {
      this.connect().catch(() => {});
      return;
    }

    // Reconnect with fresh token
    try {
      await this.connect();
    } catch (err) {
      console.error('TranscriptionSocket: Failed to refresh connection', err);
      this.isBuffering = false;
      this.isRefreshing = false;
      this.options.onError('Failed to refresh connection - please restart recording');
    }
  }

  async connect(): Promise<void> {
    if (this.state !== 'disconnected') {
      console.warn('TranscriptionSocket: Already connecting or connected');
      return;
    }

    this.state = 'connecting';

    let token: string | null;
    let deviceIdHash: string | null;
    let uid: string | undefined;
    try {
      token = await getIdToken();
      if (!token) {
        throw new Error('Not authenticated');
      }
      deviceIdHash = await getWebDeviceIdHash();
      if (!deviceIdHash) {
        throw new Error('Browser device identity is unavailable');
      }

      uid = auth.currentUser?.uid;
      if (!uid) {
        throw new Error('User ID not available');
      }
      this.ownerUid ??= uid;
      if (uid !== this.ownerUid) {
        throw new Error('Signed in to a different account');
      }
    } catch (err) {
      if ((this.state as ConnectionState) !== 'connecting') throw err; // Stopped meanwhile
      this.clearConnectionTimeout();
      this.state = 'disconnected';
      const message = err instanceof Error ? err.message : 'Failed to connect';
      if (this.holdsAudio) {
        // Offline token reads fail too; only a missing or different account is a real sign-out.
        this.handleOutage(
          auth.currentUser?.uid === this.ownerUid
            ? undefined
            : 'Recording stopped. You are signed out.',
        );
      } else {
        this.options.onError(message);
      }
      throw err;
    }
    // Stopped while reading the token: do not open a socket nobody owns.
    if ((this.state as ConnectionState) !== 'connecting') {
      throw new Error('Transcription disconnected');
    }

    // Resolve only once the server accepts auth; a reconnect inherits a caller still waiting.
    const previous = this.pendingConnect;
    return await new Promise<void>((resolve, reject) => {
      this.pendingConnect = {
        resolve: () => {
          previous?.resolve();
          resolve();
        },
        reject: (error) => {
          previous?.reject(error);
          reject(error);
        },
      };
      // Build WebSocket URL with query parameters (auth via first message)
      const params = new URLSearchParams({
        language: this.options.language || 'multi',
        sample_rate: String(this.options.sampleRate || 16000),
        codec: 'pcm16',
        uid: uid,
        source: 'web',
        include_speech_profile: 'true',
      });
      // Own a conversation independent of an active pendant session (#5388).
      if (this.options.clientConversationId) {
        params.set('client_conversation_id', this.options.clientConversationId);
      }

      // Store token for first-message auth
      this.pendingToken = token;

      const wsUrl = `${WS_BASE_URL}/v4/web/listen?${params.toString()}`;

      // Every handler below is bound to THIS socket and must ignore events once it
      // has been superseded (`this.ws !== socket`). A token refresh closes the old
      // socket and opens a new one ~100ms later, but `close()` only queues the close
      // event — on a slow round trip it is delivered after the replacement socket is
      // live, and an unguarded handler then tears down the healthy connection
      // (state -> disconnected, this.ws -> null). Audio is silently buffered into the
      // 100-chunk ring from then on while the UI still shows "recording": the ~50
      // minute refresh is why a long session loses its transcript (#5399).
      const socket = new WebSocket(wsUrl);
      this.ws = socket;
      this.isAuthenticated = false;

      socket.binaryType = 'arraybuffer';

      // The timeout covers the open AND the auth_response: connect() waits for both.
      this.connectionTimeout = setTimeout(() => {
        if (this.ws === socket && !this.isAuthenticated) {
          console.error('TranscriptionSocket: Connection timeout');
          this.ws = null;
          socket.close();
          this.state = 'disconnected';
          if (this.holdsAudio) {
            this.handleOutage();
            return;
          }
          this.fail('Connection timeout - server unreachable');
        }
      }, TranscriptionSocket.CONNECTION_TIMEOUT_MS);

      socket.onopen = () => {
        if (this.ws !== socket) return;
        this.state = 'connected';

        // Send first-message authentication
        if (this.pendingToken) {
          try {
            socket.send(
              JSON.stringify({
                type: 'auth',
                token: this.pendingToken,
                device_id_hash: deviceIdHash,
              }),
            );
          } catch (err) {
            console.error(
              'TranscriptionSocket: Failed to send auth message, closing socket.',
              err,
            );
            socket.close();
          }
        }
        // Note: onConnected() and buffer flush happen after auth_response in handleMessage
      };

      socket.onmessage = (event) => {
        if (this.ws !== socket) return;
        this.handleMessage(event);
      };

      socket.onerror = (event) => {
        if (this.ws !== socket) return;
        this.clearConnectionTimeout();
        console.error('TranscriptionSocket: Error', event);
      };

      socket.onclose = (event) => {
        if (this.ws !== socket) return;
        this.clearConnectionTimeout();
        this.state = 'disconnected';
        this.isAuthenticated = false;
        this.ws = null;

        if (this.holdsAudio) {
          this.trimInFlight(socket);
          if (!this.outage || this.isRefreshing) this.options.onDisconnected();
          this.handleOutage(
            this.refused || isRefusal(event)
              ? 'Recording stopped. The server refused the connection.'
              : undefined,
          );
          return;
        }

        // Don't call onDisconnected during token refresh - it's a seamless reconnection
        if (!this.isRefreshing) {
          this.options.onDisconnected();
        }

        // Auto-reconnect on unexpected close (but not during token refresh)
        if (!this.isRefreshing && event.code !== 1000) {
          if (this.reconnectAttempts < this.maxReconnectAttempts) {
            this.scheduleRetry();
          } else {
            this.fail('Transcription disconnected');
          }
        } else {
          this.settleConnect(new Error('Transcription disconnected'));
        }
      };
    });
  }

  private handleMessage(event: MessageEvent): void {
    try {
      // Handle text messages (JSON)
      if (typeof event.data === 'string') {
        // Ignore keepalive ping messages
        if (event.data === 'ping') return;

        const data = JSON.parse(event.data);

        // Helper to parse speaker ID from various formats (e.g., "SPEAKER_01" -> 0, "1" -> 1)
        const parseSpeakerId = (id: string | number | undefined): number => {
          if (typeof id === 'number') return id;
          if (typeof id === 'string') {
            // Handle "SPEAKER_01" format - convert 1-indexed to 0-indexed
            const speakerMatch = id.match(/^SPEAKER_(\d+)$/);
            if (speakerMatch) return Math.max(0, parseInt(speakerMatch[1], 10) - 1);
            // Handle plain numeric strings (already 0-indexed)
            const num = parseInt(id, 10);
            if (!isNaN(num)) return num;
          }
          return 0;
        };

        // Handle segment array
        if (Array.isArray(data)) {
          data.forEach((segmentData) => {
            const segment: TranscriptSegment = {
              id: segmentData.id || `seg-${Date.now()}-${Math.random()}`,
              text: segmentData.text || '',
              speaker: parseSpeakerId(
                segmentData.speakerId ?? segmentData.speaker_id ?? segmentData.speaker,
              ),
              isUser: segmentData.isUser ?? segmentData.is_user ?? false,
              timestamp: Date.now(),
            };

            if (segment.text.trim()) {
              this.options.onSegment(segment);
            }
          });
        }
        // Handle single segment object
        else if (data.text) {
          const segment: TranscriptSegment = {
            id: data.id || `seg-${Date.now()}-${Math.random()}`,
            text: data.text,
            speaker: parseSpeakerId(data.speakerId ?? data.speaker_id ?? data.speaker),
            isUser: data.isUser ?? data.is_user ?? false,
            timestamp: Date.now(),
          };

          if (segment.text.trim()) {
            this.options.onSegment(segment);
          }
        } else if (data.type === 'service_status' && data.status === 'ready') {
          this.options.onServerBatch?.(data.server_batch_only === true);
          this.refused = false;
          if (this.holdsAudio && this.isBuffering && this.isAuthenticated) this.goLive();
        } else if (data.type === 'service_status' && data.status === 'stt_failed') {
          this.refused = data.retryable === false;
        }
        // Handle auth response (first-message authentication)
        else if (data.type === 'auth_response') {
          if (data.success) {
            if (this.sendBlocked) return;
            this.clearConnectionTimeout();
            this.isAuthenticated = true;
            this.pendingToken = null;
            this.options.onConnected();

            // Start token refresh timer for long recordings
            this.startTokenRefresh();

            if (this.holdsAudio) {
              // The server can still close between auth and `ready`, which would lose
              // everything held. Wait for `ready`; if it never comes, send anyway.
              this.connectionTimeout = setTimeout(
                () => this.goLive(),
                TranscriptionSocket.CONNECTION_TIMEOUT_MS,
              );
            } else {
              this.goLive();
            }
            this.settleConnect();
          } else {
            console.error('TranscriptionSocket: Auth failed');
            if (this.holdsAudio) {
              this.handleOutage(
                'Recording stopped. The server did not accept your sign-in.',
              );
              return;
            }
            this.fail('Authentication failed');
            this.ws?.close(1000, 'Auth failed');
          }
        } else if (
          data.type === 'conversation_session' &&
          typeof data.conversation_id === 'string' &&
          data.status === 'in_progress'
        ) {
          this.options.onConversationSession?.(data.conversation_id);
        }
        // Handle other event messages (silently ignore for now)
      }
    } catch (err) {
      console.error('TranscriptionSocket: Failed to parse message', err);
    }
  }

  sendAudio(pcmData: Int16Array): void {
    if (this.sendBlocked) return;
    // Buffer if not connected or not authenticated yet
    if (
      this.isBuffering ||
      this.replayTimer !== null ||
      this.state !== 'connected' ||
      !this.ws ||
      !this.isAuthenticated
    ) {
      if (this.holdsAudio) {
        this.audioBuffer.push(pcmData);
        this.trimHeldAudio();
        return;
      }
      // A full ring means audio is being lost: fail loudly instead of dropping the oldest chunk.
      if (this.audioBuffer.length >= 100) {
        this.fail('Audio stopped reaching transcription');
        return;
      }
      this.audioBuffer.push(pcmData);
      return;
    }
    this.transmit(pcmData);
  }

  private transmit(pcmData: Int16Array): void {
    if (!this.ws) return;
    try {
      // Send as binary
      this.ws.send(pcmData.buffer);
      if (this.options.surviveOutages) {
        this.inFlight.push(pcmData);
        this.inFlightBytes += pcmData.byteLength;
        this.trimInFlight(this.ws);
      }
    } catch (err) {
      console.error('TranscriptionSocket: Failed to send audio', err);
    }
  }

  disconnect(): void {
    // Back online but still waiting for `ready`: hand over held audio before closing.
    if (this.holdsAudio && this.isBuffering && this.isAuthenticated) this.goLive();
    if (this.replayTimer !== null) {
      // Stopped mid-replay: the browser delivers the rest before the close completes.
      this.sendHeld(Infinity);
      this.finishReplay();
    }
    this.endOutage('stopped', this.heldSamples());
    this.clearRetry();
    this.isRefreshing = false;
    this.inFlight = [];
    this.inFlightBytes = 0;
    this.clearConnectionTimeout();
    this.stopTokenRefresh();
    this.isBuffering = false;
    this.isAuthenticated = false;
    this.pendingToken = null;
    this.audioBuffer = [];
    this.reconnectAttempts = this.maxReconnectAttempts; // Prevent auto-reconnect
    this.settleConnect(new Error('Transcription disconnected'));

    if (this.ws) {
      this.ws.close(1000, 'User stopped recording');
      this.ws = null;
      // The retired socket's onclose is ignored now that it is superseded, so
      // report the disconnect here — it used to arrive via that handler.
      this.options.onDisconnected();
    }

    this.state = 'disconnected';
  }

  isConnected(): boolean {
    return this.state === 'connected';
  }
}

/**
 * Create a new transcription socket instance
 */
export function createTranscriptionSocket(
  options: TranscriptionSocketOptions,
): TranscriptionSocket {
  return new TranscriptionSocket(options);
}
