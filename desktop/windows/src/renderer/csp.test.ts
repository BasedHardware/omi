import { readFileSync, readdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

// The renderer CSPs are static allowlists of Omi's hosts; a self-hosted build
// extends connect-src through the %VITE_CONNECT_SRC_EXTRA% substitution hook.
// Every window that inits Firebase Auth needs it: when the hook was added, only
// index.html got it, and the capture window's accounts:lookup reload was
// CSP-blocked on private builds. A new slim aux window is born by copying an
// old one, so this guards the hook in every renderer html, not just today's four.
const rendererDir = dirname(fileURLToPath(import.meta.url))

const CSP_META = /http-equiv="Content-Security-Policy"\s+content="([^"]*)"/

describe('renderer CSP self-hosted hook', () => {
  it('every html with a connect-src directive carries %VITE_CONNECT_SRC_EXTRA% in it', () => {
    const htmlFiles = readdirSync(rendererDir)
      .filter((f) => f.endsWith('.html'))
      .sort()
    expect(htmlFiles, 'renderer html entries moved?').toContain('index.html')

    for (const file of htmlFiles) {
      const csp = readFileSync(join(rendererDir, file), 'utf8').match(CSP_META)?.[1]
      if (!csp?.includes('connect-src')) continue
      const connectSrc = csp.match(/connect-src[^;]*;/)?.[0] ?? ''
      expect(
        connectSrc,
        `${file}: connect-src is missing the %VITE_CONNECT_SRC_EXTRA% hook`
      ).toContain('%VITE_CONNECT_SRC_EXTRA%')
    }
  })
})
