// Pure PKCE helpers for the loopback sign-in flows.
// No Electron/IO imports here so it's unit-testable under node Vitest.
import { createHash, randomBytes } from 'crypto'

export function base64url(buf: Buffer): string {
  return buf.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

/** 43-char (256-bit) high-entropy code verifier. */
export function generateVerifier(): string {
  return base64url(randomBytes(32))
}

export function challengeFromVerifier(verifier: string): string {
  return base64url(createHash('sha256').update(verifier).digest())
}
