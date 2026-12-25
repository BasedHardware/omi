import { describe, it, expect } from 'vitest'
import { base64url, challengeFromVerifier, generateVerifier } from './oauthPkce'

describe('oauthPkce', () => {
  it('base64url has no +, /, or = padding', () => {
    const s = base64url(Buffer.from([0xfb, 0xff, 0xfe, 0x00]))
    expect(s).not.toMatch(/[+/=]/)
  })

  it('challengeFromVerifier matches the RFC 7636 test vector', () => {
    // RFC 7636 Appendix B
    const verifier = 'dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk'
    expect(challengeFromVerifier(verifier)).toBe('E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM')
  })

  it('generateVerifier is 43+ chars, url-safe', () => {
    const v = generateVerifier()
    expect(v.length).toBeGreaterThanOrEqual(43)
    expect(v).not.toMatch(/[+/=]/)
  })
})
