import { describe, it, expect } from 'vitest'
import {
  STABLE_CONNECTION_MS,
  connectionWasStable,
  MAX_RECONNECT_ATTEMPTS,
  reconnectDelayMs,
  reconnectDelayJitteredMs,
  isRetryableDropError,
  isRateLimitedDropError,
  toSyncSegments,
  segmentsToTranscript,
  createSegmentRetainer
} from './liveRescue'
import {
  LISTEN_HANDSHAKE_TIMEOUT_MS,
  LISTEN_RECONNECT_MAX_BYTES,
  type BackendSegment
} from '../../../shared/types'

describe('connectionWasStable', () => {
  it('is false for a socket that never opened', () => {
    expect(connectionWasStable(null, 10_000_000)).toBe(false)
  })
  it('is false for a drop shortly after open (the 25-50s no-text loop)', () => {
    expect(connectionWasStable(1_000, 1_000 + 50_000)).toBe(false)
  })
  it('is true once the socket stayed open for STABLE_CONNECTION_MS', () => {
    expect(connectionWasStable(1_000, 1_000 + STABLE_CONNECTION_MS)).toBe(true)
  })
})

describe('reconnectDelayMs', () => {
  it('backs off exponentially and caps at 32s (matches the macOS reference)', () => {
    expect(reconnectDelayMs(1)).toBe(2000)
    expect(reconnectDelayMs(2)).toBe(4000)
    expect(reconnectDelayMs(3)).toBe(8000)
    expect(reconnectDelayMs(4)).toBe(16000)
    expect(reconnectDelayMs(5)).toBe(32000)
    expect(reconnectDelayMs(6)).toBe(32000)
    expect(reconnectDelayMs(MAX_RECONNECT_ATTEMPTS)).toBe(32000)
  })

  it('treats attempt 0/negative as the first delay (never zero)', () => {
    expect(reconnectDelayMs(0)).toBe(2000)
    expect(reconnectDelayMs(-3)).toBe(2000)
  })
})

describe('reconnectDelayJitteredMs', () => {
  it('adds up to +1s jitter onto the exponential base (rand injected)', () => {
    expect(reconnectDelayJitteredMs(1, { rand: () => 0 })).toBe(2000) // base, zero jitter
    expect(reconnectDelayJitteredMs(1, { rand: () => 0.5 })).toBe(2500) // +500ms
    expect(reconnectDelayJitteredMs(1, { rand: () => 0.999 })).toBe(2999) // ~+1s
  })

  it('a 429 drop backs off from at least a 5s floor (do not hammer)', () => {
    // Attempt 1 base is 2s, but a rate-limited drop floors at 5s.
    expect(reconnectDelayJitteredMs(1, { rateLimited: true, rand: () => 0 })).toBe(5000)
    // Once the exponential base exceeds the floor, the base wins.
    expect(reconnectDelayJitteredMs(4, { rateLimited: true, rand: () => 0 })).toBe(16000)
  })

  it('stays capped at 32s(+jitter) even for a rate-limited drop', () => {
    expect(reconnectDelayJitteredMs(9, { rateLimited: true, rand: () => 0 })).toBe(32000)
  })
})

describe('reconnect audio buffer', () => {
  it('holds 11.52 MB, enough for the slowest possible reconnect schedule', () => {
    let worstMs = 0
    for (let n = 1; n <= MAX_RECONNECT_ATTEMPTS; n++) {
      worstMs += reconnectDelayJitteredMs(n, { rateLimited: true, rand: () => 1 })
      worstMs += LISTEN_HANDSHAKE_TIMEOUT_MS
    }
    expect(worstMs).toBe(336_000)
    expect(LISTEN_RECONNECT_MAX_BYTES).toBe(11_520_000)
    expect(LISTEN_RECONNECT_MAX_BYTES / 32_000).toBeGreaterThan(worstMs / 1000)
  })
})

describe('isRateLimitedDropError', () => {
  it('detects a 429 handshake rejection', () => {
    expect(isRateLimitedDropError('Unexpected server response: 429')).toBe(true)
  })
  it('does not match unrelated numbers or other statuses', () => {
    expect(isRateLimitedDropError('Omi /v4/listen closed (1006)')).toBe(false)
    expect(isRateLimitedDropError('Unexpected server response: 503')).toBe(false)
    expect(isRateLimitedDropError('error 4290')).toBe(false)
  })
})

describe('isRetryableDropError', () => {
  it('retries transient network/server drops', () => {
    expect(isRetryableDropError('socket dropped')).toBe(true)
    expect(isRetryableDropError('Omi /v4/listen closed (1006)')).toBe(true)
    expect(isRetryableDropError('Omi transcription stopped: connection reset')).toBe(true)
  })

  it('does NOT retry quota/entitlement/sign-in errors (reconnecting re-hits the same wall)', () => {
    expect(
      isRetryableDropError(
        'Omi transcription stopped: free Omi transcription quota is used up (1008)'
      )
    ).toBe(false)
    expect(isRetryableDropError('trial_expired')).toBe(false)
    expect(isRetryableDropError('Omi transcription unavailable (not signed in)')).toBe(false)
    expect(isRetryableDropError('Omi v4/listen requires sign-in.')).toBe(false)
  })

  it('does NOT retry a permanent mic/loopback source failure (no device, denied, unreadable)', () => {
    // Live bug: enumerateDevices() found zero audio inputs on a real machine, so
    // getUserMedia threw NotFoundError — the message alone ("Requested device not
    // found") doesn't match any existing pattern, so only checking `name` catches
    // it. Without this, a dead mic retried silently for the whole backoff budget.
    expect(isRetryableDropError('Requested device not found', 'NotFoundError')).toBe(false)
    expect(isRetryableDropError('Permission denied', 'NotAllowedError')).toBe(false)
    expect(isRetryableDropError('Could not start source', 'NotReadableError')).toBe(false)
    expect(isRetryableDropError('Overconstrained', 'OverconstrainedError')).toBe(false)
  })

  it('still retries an ordinary drop when a name is present but not a permanent one', () => {
    expect(isRetryableDropError('socket dropped', 'AbortError')).toBe(true)
    expect(isRetryableDropError('socket dropped', undefined)).toBe(true)
  })
})

describe('toSyncSegments', () => {
  it('maps /v4/listen raw segments to the from-segments wire shape verbatim', () => {
    const segs: BackendSegment[] = [
      {
        id: 'a',
        text: 'hi',
        speaker: 'You',
        speaker_id: 0,
        is_user: true,
        person_id: 'p1',
        start: 0,
        end: 1.5
      }
    ]
    expect(toSyncSegments(segs)).toEqual([
      {
        text: 'hi',
        speaker: 'You',
        speaker_id: 0,
        is_user: true,
        person_id: 'p1',
        start: 0,
        end: 1.5
      }
    ])
  })

  it('nulls absent optional fields (never undefined — better-sqlite3 / the API reject it)', () => {
    const segs: BackendSegment[] = [{ text: 'x', is_user: false, start: 2, end: 3 }]
    expect(toSyncSegments(segs)).toEqual([
      {
        text: 'x',
        speaker: null,
        speaker_id: null,
        is_user: false,
        person_id: null,
        start: 2,
        end: 3
      }
    ])
  })
})

describe('segmentsToTranscript', () => {
  it('prefixes speakers and drops empties', () => {
    expect(
      segmentsToTranscript([
        { text: 'hello', speaker: 'You', is_user: true, start: 0, end: 1 },
        { text: 'there', is_user: false, start: 1, end: 2 }
      ])
    ).toBe('You: hello\nthere')
  })
})

describe('createSegmentRetainer', () => {
  it('appends new segments and upserts refinements by id (no duplication)', () => {
    const r = createSegmentRetainer()
    r.add([{ id: 'a', text: 'hel', is_user: true, start: 0, end: 1 }])
    r.add([{ id: 'b', text: 'world', is_user: false, start: 1, end: 2 }])
    // 'a' re-emitted refined — must replace in place, not append a second copy.
    r.add([{ id: 'a', text: 'hello', is_user: true, start: 0, end: 1.2 }])
    const out = r.list()
    expect(out).toHaveLength(2)
    expect(out[0]).toMatchObject({ id: 'a', text: 'hello', end: 1.2 })
    expect(out[1]).toMatchObject({ id: 'b', text: 'world' })
  })

  it('keeps id-less segments as distinct appends', () => {
    const r = createSegmentRetainer()
    r.add([{ text: 'one', is_user: true, start: 0, end: 1 }])
    r.add([{ text: 'two', is_user: true, start: 1, end: 2 }])
    expect(r.list().map((s) => s.text)).toEqual(['one', 'two'])
  })
})
